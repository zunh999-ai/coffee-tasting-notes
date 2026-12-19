"""Notion '커피 테스팅 노트' DB의 '사진' 칼럼 이미지를 일괄 압축해 교체하는 스크립트.

기능:
1. 기존 프로젝트(sync_notion.py)의 Notion 토큰 및 데이터베이스 ID 설정을 재사용한다.
2. 이미 목표 용량(기본 1MB) 이하이면서 JPEG/WebP 형식인 사진은 건너뛴다.
3. 압축 대상(목표 용량 초과 또는 PNG/HEIC 등 비-JPEG/WebP 형식)은:
   - 압축 전 원본을 로컬 백업 폴더(backup_original_photos/)에 먼저 저장한다.
   - EXIF 회전 보정 후 긴 변 최대 픽셀(기본 1600px)로 리사이징하고,
     JPEG 품질을 단계적으로 조절(85 → 75 → 65 → 55 → 45)해 1MB 이하(최대 1.5MB 이하)로 압축한다.
   - Notion 공식 File Uploads API 3단계로 업로드한 뒤,
     한 페이지의 모든 사진이 성공적으로 업로드된 경우에만 기존 순서를 유지해 PATCH로 교체한다.
4. --dry-run 옵션으로 실제 노션을 수정하기 전에 페이지별 요약 표를 먼저 확인할 수 있다.
"""

import argparse
import io
import os
import re
import sys
import time
import urllib.parse

from PIL import Image, ImageOps
import requests

# HEIC/HEIF 이미지 지원을 위해 pillow-heif 등록 (설치된 경우)
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIF_SUPPORTED = True
except ImportError:
    HEIF_SUPPORTED = False

# 기존 프로젝트 설정 재사용 (DB ID), API 버전은 File Uploads API 및 databases/query 호환 버전 명시
try:
    import sync_notion
    DEFAULT_DB_ID = sync_notion.DEFAULT_DB_ID
except ImportError:
    DEFAULT_DB_ID = "438357285452806aa3fedeb3841e127d"

NOTION_VERSION = "2022-06-28"  # /v1/databases/{id}/query 및 /v1/file_uploads 호환 버전

NOTION_API_BASE = "https://api.notion.com/v1"
DEFAULT_PROP_NAME = "사진"
DEFAULT_BACKUP_DIR = "backup_original_photos"
HARD_LIMIT_MB = 1.5  # 압축 후 절대 넘지 않아야 할 상한 용량(MB)
QUALITY_STEPS = [85, 75, 65, 55, 45]

# 건너뛸 수 있는 이미지 포맷 (이미 용량이 작고 웹 친화적인 포맷)
SKIP_FORMATS = {"JPEG", "WEBP"}
SKIP_EXTS = {".jpg", ".jpeg", ".webp"}
SKIP_CONTENT_TYPES = {"image/jpeg", "image/jpg", "image/webp"}


def load_dotenv_if_exists(env_path=".env"):
    """프로젝트 루트에 .env 파일이 있으면 환경변수로 불러온다 (외부 패키지 불필요)."""
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


def get_config():
    """Notion 토큰과 데이터베이스 ID를 환경변수 또는 기존 프로젝트 설정에서 가져온다."""
    load_dotenv_if_exists()
    token = os.environ.get("NOTION_TOKEN", "").strip()
    db_id = (os.environ.get("NOTION_DATABASE_ID") or DEFAULT_DB_ID).strip().replace("-", "")
    return token, db_id


def format_mb(size_bytes):
    """바이트 크기를 읽기 좋은 MB 문자열로 변환한다."""
    if size_bytes is None:
        return "-"
    return f"{size_bytes / (1024 * 1024):.2f}MB"


def sanitize_filename(name, fallback="photo"):
    """파일명에서 폴더 경로 깨짐을 유발할 수 있는 문자를 안전하게 치환한다."""
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip())
    return cleaned or fallback


def to_jpg_filename(original_name):
    """원본 파일명의 확장자를 .jpg로 바꾼 새 파일명을 만든다."""
    base, _ = os.path.splitext(sanitize_filename(original_name, "photo"))
    return f"{base}.jpg"


def get_page_title(page):
    """페이지 속성에서 제목(원두명 등 title 타입)을 추출한다."""
    props = page.get("properties", {})
    for prop in props.values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            title = "".join(t.get("plain_text", "") for t in prop.get("title", [])).strip()
            if title:
                return title
    return "(제목 없음)"


def notion_api_request(session, method, path, token, json_body=None, files=None, retries=4):
    """Notion API 호출 공통 함수 (429/5xx 일시적 오류 자동 재시도)."""
    url = path if path.startswith("http") else f"{NOTION_API_BASE}/{path.lstrip('/')}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
    }
    for attempt in range(1, retries + 1):
        try:
            resp = session.request(
                method=method,
                url=url,
                headers=headers,
                json=json_body,
                files=files,
                timeout=60,
            )
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                wait = int(resp.headers.get("Retry-After") or (2 ** attempt))
                time.sleep(wait)
                continue
            if not resp.ok:
                raise RuntimeError(f"Notion API 오류 ({resp.status_code}): {resp.text[:300]}")
            return resp.json()
        except requests.RequestException as exc:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"네트워크 요청 실패: {exc}") from exc


def fetch_all_pages(session, token, db_id):
    """데이터베이스의 모든 페이지를 페이지네이션을 따라 끝까지 조회한다."""
    pages = []
    cursor = None
    while True:
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        data = notion_api_request(
            session, "POST", f"databases/{db_id}/query", token, json_body=body
        )
        pages.extend(data.get("results", []))
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return pages


def probe_file_head(session, url):
    """HEAD 요청으로 다운로드 없이 파일 크기와 Content-Type을 먼저 확인한다."""
    try:
        resp = session.head(url, allow_redirects=True, timeout=20)
        if resp.ok:
            cl = resp.headers.get("Content-Length")
            size_bytes = int(cl) if cl and cl.isdigit() else None
            ct = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return size_bytes, ct
    except requests.RequestException:
        pass
    return None, ""


def download_file(session, url, retries=3):
    """이미지 URL에서 원본 바이트와 Content-Type을 다운로드한다."""
    for attempt in range(1, retries + 1):
        try:
            resp = session.get(url, timeout=60)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** attempt)
                continue
            resp.raise_for_status()
            ct = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return resp.content, ct
        except requests.RequestException as exc:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"이미지 다운로드 실패: {exc}") from exc


def detect_image_format(raw_bytes, filename="", content_type=""):
    """이미지 바이트(또는 파일명/헤더)로 실제 이미지 포맷을 판별한다."""
    if raw_bytes is not None:
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                return (img.format or "").upper()
        except Exception:
            pass
    if content_type in SKIP_CONTENT_TYPES:
        return "WEBP" if "webp" in content_type else "JPEG"
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in (".jpg", ".jpeg"):
        return "JPEG"
    if ext == ".webp":
        return "WEBP"
    if ext == ".png":
        return "PNG"
    if ext in (".heic", ".heif"):
        return "HEIC"
    return "UNKNOWN"


def should_skip_image(size_bytes, img_format, max_bytes):
    """이미 목표 용량 이하이면서 JPEG/WebP 형식이면 건너뛸지 결정한다."""
    if size_bytes is None:
        return False
    return size_bytes <= max_bytes and img_format in SKIP_FORMATS


def compress_image(raw_bytes, max_px=1600, target_mb=1.0, hard_limit_mb=HARD_LIMIT_MB):
    """EXIF 회전 보정 후 긴 변을 제한하고 JPEG 품질을 단계적으로 낮춰 목표 용량 이하로 압축한다."""
    target_bytes = int(target_mb * 1024 * 1024)
    hard_limit_bytes = int(hard_limit_mb * 1024 * 1024)

    with Image.open(io.BytesIO(raw_bytes)) as src_img:
        # 1. EXIF 회전 보정 (세로 사진이 눕는 현상 방지)
        img = ImageOps.exif_transpose(src_img)

        # 2. JPEG 저장을 위해 RGB 모드로 변환 (투명 배경이 있으면 흰색으로 합성)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[3])
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")

        # 3. 긴 변이 max_px를 넘으면 비율을 유지해 축소
        w, h = img.size
        long_side = max(w, h)
        if long_side > max_px:
            scale = max_px / float(long_side)
            new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
            img = img.resize(new_size, Image.Resampling.LANCZOS)

        # 4. 품질을 단계적으로 낮추며 목표 용량(target_bytes) 이하 찾기
        best_bytes = None
        best_quality = QUALITY_STEPS[-1]
        current_img = img

        for scale_attempt in range(4):
            for q in QUALITY_STEPS:
                buf = io.BytesIO()
                current_img.save(
                    buf,
                    format="JPEG",
                    quality=q,
                    optimize=True,
                    progressive=True,
                )
                data = buf.getvalue()
                best_bytes = data
                best_quality = q
                if len(data) <= target_bytes:
                    return data, best_quality, current_img.size

            # 가장 낮은 품질에서도 hard_limit_bytes(1.5MB)를 넘으면 해상도를 85%씩 추가 축소
            if len(best_bytes) <= hard_limit_bytes:
                return best_bytes, best_quality, current_img.size

            cw, ch = current_img.size
            if max(cw, ch) <= 600:
                break
            current_img = current_img.resize(
                (max(1, int(cw * 0.85)), max(1, int(ch * 0.85))),
                Image.Resampling.LANCZOS,
            )

        if len(best_bytes) > hard_limit_bytes:
            raise RuntimeError(
                f"압축 후에도 상한({hard_limit_mb}MB)을 초과합니다: {format_mb(len(best_bytes))}"
            )
        return best_bytes, best_quality, current_img.size


def upload_file_to_notion(session, token, filename, jpeg_bytes):
    """Notion 공식 File Uploads API 3단계 중 1~2단계(생성 및 전송)를 수행하고 file_upload ID를 반환한다."""
    # 1단계: 파일 업로드 객체 생성 (POST /v1/file_uploads)
    create_resp = notion_api_request(
        session,
        "POST",
        "file_uploads",
        token,
        json_body={
            "mode": "single_part",
            "filename": filename,
            "content_type": "image/jpeg",
        },
    )
    upload_id = create_resp.get("id")
    upload_url = create_resp.get("upload_url") or f"{NOTION_API_BASE}/file_uploads/{upload_id}/send"
    if not upload_id:
        raise RuntimeError(f"file_uploads 생성 응답에 id가 없습니다: {create_resp}")

    # 2단계: 실제 파일 바이너리 전송 (POST /v1/file_uploads/{id}/send)
    send_resp = notion_api_request(
        session,
        "POST",
        upload_url,
        token,
        files={"file": (filename, jpeg_bytes, "image/jpeg")},
    )
    if send_resp.get("status") != "uploaded":
        raise RuntimeError(f"파일 업로드 완료 상태가 아닙니다: {send_resp}")

    return upload_id


def update_page_files_property(session, token, page_id, prop_name, new_files):
    """3단계: 페이지의 '사진' 속성 전체 배열을 순서 그대로 교체한다 (PATCH /v1/pages/{page_id})."""
    notion_api_request(
        session,
        "PATCH",
        f"pages/{page_id}",
        token,
        json_body={
            "properties": {
                prop_name: {
                    "files": new_files,
                }
            }
        },
    )


def save_backup(backup_dir, page_id, page_title, idx, orig_name, raw_bytes):
    """압축 전 원본 이미지를 로컬 백업 폴더에 저장한다."""
    safe_title = sanitize_filename(page_title, "untitled")[:40]
    page_dir = os.path.join(backup_dir, f"{safe_title}_{page_id[:8]}")
    os.makedirs(page_dir, exist_ok=True)
    safe_name = sanitize_filename(orig_name, f"photo_{idx + 1}")
    dest_path = os.path.join(page_dir, f"{idx + 1:02d}_{safe_name}")
    if not os.path.exists(dest_path):
        with open(dest_path, "wb") as f:
            f.write(raw_bytes)
    return dest_path


def build_preserved_file_entry(fobj):
    """건너뛴 기존 파일 객체를 PATCH 요청에 안전하게 유지할 수 있는 형태로 정리한다."""
    ftype = fobj.get("type")
    name = fobj.get("name") or "photo"
    if ftype == "file":
        return {
            "name": name,
            "type": "file",
            "file": fobj.get("file", {}),
        }
    if ftype == "external":
        return {
            "name": name,
            "type": "external",
            "external": fobj.get("external", {}),
        }
    return fobj


def process_database(args):
    token, db_id = get_config()
    if not token:
        print("[오류] NOTION_TOKEN 환경변수가 설정되어 있지 않습니다.", file=sys.stderr)
        print("예시: export NOTION_TOKEN='ntn_...' 또는 .env 파일에 NOTION_TOKEN=... 을 추가하세요.", file=sys.stderr)
        return 1

    if not HEIF_SUPPORTED:
        print("[안내] pillow-heif가 설치되어 있지 않아 HEIC 파일 변환이 제한될 수 있습니다.")

    max_bytes = int(args.max_mb * 1024 * 1024)
    session = requests.Session()

    print(f"Notion DB({db_id})에서 페이지 목록을 조회하는 중...")
    pages = fetch_all_pages(session, token, db_id)
    print(f"총 {len(pages)}개 페이지를 조회했습니다.\n")

    mode_label = "DRY-RUN (실제 변경 없음)" if args.dry_run else "실제 압축 및 Notion 교체"
    print(f"실행 모드: {mode_label} | 목표: {args.max_mb}MB 이하 (상한 {HARD_LIMIT_MB}MB) | 최대 해상도: {args.max_px}px\n")

    # 요약 표 헤더 출력
    header = f"{'페이지 제목':<24} | {'사진수':>4} | {'대상':>4} | {'현재 용량':>10} | {'압축 후(예상)':>12} | {'절감 용량':>10} | {'상태'}"
    print(header)
    print("-" * len(header.encode("utf-8", "ignore")))

    total_photos = 0
    total_targets = 0
    total_orig_bytes = 0
    total_after_bytes = 0
    updated_pages = 0
    failed_pages = 0

    for page in pages:
        page_id = page.get("id", "")
        title = get_page_title(page)
        short_title = (title[:21] + "...") if len(title) > 22 else title

        props = page.get("properties", {})
        photo_prop = props.get(args.prop)
        if not photo_prop or photo_prop.get("type") != "files":
            continue

        file_objs = photo_prop.get("files", [])
        if not file_objs:
            continue

        page_orig_bytes = 0
        page_after_bytes = 0
        page_target_count = 0
        page_failed = False
        new_files_payload = []

        for idx, fobj in enumerate(file_objs):
            total_photos += 1
            ftype = fobj.get("type")
            fname = fobj.get("name") or f"photo_{idx + 1}"

            # external(외부 링크) 파일은 Notion 내부 파일이 아니므로 그대로 보존
            if ftype != "file":
                new_files_payload.append(build_preserved_file_entry(fobj))
                continue

            url = (fobj.get("file") or {}).get("url") or ""
            if not url:
                new_files_payload.append(build_preserved_file_entry(fobj))
                continue

            try:
                # dry-run에서는 HEAD로 먼저 크기/포맷을 확인해 이미 작은 JPEG/WebP는 다운로드를 생략
                head_size, head_ct = probe_file_head(session, url)
                head_fmt = detect_image_format(None, fname, head_ct)

                if should_skip_image(head_size, head_fmt, max_bytes):
                    page_orig_bytes += head_size
                    page_after_bytes += head_size
                    new_files_payload.append(build_preserved_file_entry(fobj))
                    continue

                # 압축 대상이거나 HEAD로 판별이 안 된 경우 실제 다운로드
                raw_bytes, ct = download_file(session, url)
                orig_size = len(raw_bytes)
                img_fmt = detect_image_format(raw_bytes, fname, ct)

                if should_skip_image(orig_size, img_fmt, max_bytes):
                    page_orig_bytes += orig_size
                    page_after_bytes += orig_size
                    new_files_payload.append(build_preserved_file_entry(fobj))
                    continue

                # 압축 대상 확정
                page_target_count += 1
                total_targets += 1
                page_orig_bytes += orig_size

                compressed_bytes, used_q, new_dim = compress_image(
                    raw_bytes,
                    max_px=args.max_px,
                    target_mb=args.max_mb,
                    hard_limit_mb=HARD_LIMIT_MB,
                )
                page_after_bytes += len(compressed_bytes)

                if not args.dry_run:
                    # 1) --no-backup 이 아니면 원본 로컬 백업 먼저 저장
                    if not args.no_backup:
                        save_backup(args.backup_dir, page_id, title, idx, fname, raw_bytes)
                    # 2) Notion File Uploads API로 업로드
                    new_fname = to_jpg_filename(fname)
                    upload_id = upload_file_to_notion(session, token, new_fname, compressed_bytes)
                    new_files_payload.append({
                        "name": new_fname,
                        "type": "file_upload",
                        "file_upload": {"id": upload_id},
                    })

            except Exception as exc:
                page_failed = True
                print(f"\n  [실패] '{title}'의 {idx + 1}번째 사진({fname}) 처리 중 오류: {exc}")
                break

        if page_failed:
            failed_pages += 1
            status_text = "오류(기존 유지)"
        elif page_target_count == 0:
            status_text = "건너뜀"
        elif args.dry_run:
            status_text = "압축 예정"
        else:
            try:
                update_page_files_property(session, token, page_id, args.prop, new_files_payload)
                updated_pages += 1
                status_text = "교체 완료"
            except Exception as exc:
                failed_pages += 1
                status_text = f"PATCH 실패({exc})"

        total_orig_bytes += page_orig_bytes
        total_after_bytes += page_after_bytes
        saved_bytes = max(0, page_orig_bytes - page_after_bytes)

        print(
            f"{short_title:<24} | {len(file_objs):>4} | {page_target_count:>4} | "
            f"{format_mb(page_orig_bytes):>10} | {format_mb(page_after_bytes):>12} | "
            f"{format_mb(saved_bytes):>10} | {status_text}"
        )

    total_saved = max(0, total_orig_bytes - total_after_bytes)
    print("-" * 92)
    print(
        f"합계: 전체 사진 {total_photos}장 중 압축 대상 {total_targets}장 | "
        f"현재 {format_mb(total_orig_bytes)} → 후 {format_mb(total_after_bytes)} "
        f"(절감 {format_mb(total_saved)})"
    )
    if not args.dry_run:
        print(f"Notion 페이지 갱신 완료: {updated_pages}건 | 실패(기존 유지): {failed_pages}건")
        if args.no_backup:
            print("원본 백업: 건너뜀 (--no-backup)")
        else:
            print(f"원본 백업 위치: {os.path.abspath(args.backup_dir)}")

    return 1 if failed_pages > 0 else 0


def parse_args():
    parser = argparse.ArgumentParser(
        description="Notion '커피 테스팅 노트' DB의 '사진' 칼럼 이미지를 일괄 압축해 교체합니다."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="실제 노션을 수정하지 않고 현재 용량, 압축 대상, 예상 절감 용량만 표로 출력합니다.",
    )
    parser.add_argument(
        "--max-mb",
        type=float,
        default=1.0,
        help="목표 최대 파일 용량(MB). 기본값: 1.0",
    )
    parser.add_argument(
        "--max-px",
        type=int,
        default=1600,
        help="리사이징 시 이미지 긴 변의 최대 픽셀(px). 기본값: 1600",
    )
    parser.add_argument(
        "--prop",
        type=str,
        default=DEFAULT_PROP_NAME,
        help="노션 DB에서 사진이 들어 있는 속성 이름. 기본값: 사진",
    )
    parser.add_argument(
        "--backup-dir",
        type=str,
        default=DEFAULT_BACKUP_DIR,
        help="압축 전 원본 이미지를 저장할 로컬 폴더 경로. 기본값: backup_original_photos",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="압축 전 원본 이미지를 로컬에 백업하지 않습니다 (GitHub Actions 등 자동 실행용).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    sys.exit(process_database(parse_args()))
