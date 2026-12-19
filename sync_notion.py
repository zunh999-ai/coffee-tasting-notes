"""Notion 커피 시음 데이터베이스를 읽어 data.json 으로 저장하는 스크립트.

- GitHub Actions 에서 30분마다 실행된다.
- 내용이 실제로 바뀌었을 때만 updated_at 을 갱신해, 불필요한 커밋이 생기지 않게 한다.
"""
from datetime import datetime, timezone
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

OUTPUT_FILE = "data.json"
IMAGES_DIR = "images"
DEFAULT_DB_ID = "438357285452806aa3fedeb3841e127d"
NOTION_VERSION = "2022-06-28"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".heic"}

# 같은 로스터리를 다르게 적은 경우 하나로 합친다 (공백을 뺀 이름 → 표시할 이름)
ROASTER_ALIASES = {
    "유정1995": "유정 1995",
}

# 이 이름의 속성이 Notion 에 꼭 있어야 한다 (없으면 동기화를 멈춤)
REQUIRED_PROPS = ["원두명"]
# 없어도 동작은 하지만, 이름이 바뀌었을 수 있으니 경고를 출력한다
OPTIONAL_PROPS = ["시음일", "로스터리", "원산지 1", "원산지 2", "가공방식", "배전도", "추출 방식",
                  "향미 노트", "산미", "단맛", "바디감", "총점", "메모", "인생커피"]

TOKEN = os.environ.get("NOTION_TOKEN", "").strip()
# GitHub 비밀값이 비어 있으면 빈 문자열이 들어오므로 `or` 로 기본값을 사용한다
DB_ID = (os.environ.get("NOTION_DATABASE_ID") or DEFAULT_DB_ID).strip().replace("-", "")


def prop_text(p):
    """Notion 속성 값을 글자로 변환한다."""
    if not p:
        return ""
    t = p.get("type")
    if t in ("title", "rich_text"):
        return "".join(x.get("plain_text", "") for x in p.get(t, [])).strip()
    if t in ("select", "status"):
        return ((p.get(t) or {}).get("name") or "").strip()
    if t == "multi_select":
        return ", ".join(x.get("name", "") for x in p.get("multi_select", []))
    if t == "date":
        return ((p.get("date") or {}).get("start") or "")[:10]
    if t == "number":
        v = p.get("number")
        return "" if v is None else str(v)
    if t == "formula":
        f = p.get("formula") or {}
        v = f.get(f.get("type"))
        return "" if v is None else str(v)
    return ""


def prop_list(p):
    """다중 선택(태그) 또는 쉼표로 구분된 글자를 목록으로 변환한다."""
    if not p:
        return []
    if p.get("type") == "multi_select":
        # 태그 이름 안에 쉼표가 있어도 깨지지 않도록 그대로 목록으로 사용
        return [x.get("name", "").strip() for x in p.get("multi_select", []) if x.get("name", "").strip()]
    return [s.strip() for s in prop_text(p).split(",") if s.strip()]


def prop_number(p):
    """숫자 속성을 숫자(없으면 null)로 변환한다."""
    raw = prop_text(p)
    try:
        n = float(raw)
    except ValueError:
        return None
    return int(n) if n.is_integer() else n


def prop_bool(p):
    return bool(p and p.get("checkbox"))


def norm_roaster(name):
    name = re.sub(r"\s+", " ", name or "").strip()
    return ROASTER_ALIASES.get(name.replace(" ", ""), name)


_comments_forbidden = False


def notion_request(path, body=None, method="POST", retries=3, allow_forbidden=False):
    """Notion API 호출. 일시적인 오류(429, 5xx)는 잠시 후 다시 시도한다."""
    data_bytes = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Notion-Version": NOTION_VERSION,
    }
    if data_bytes is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        f"https://api.notion.com/v1/{path.lstrip('/')}",
        data=data_bytes,
        headers=headers,
        method=method,
    )
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            if e.code == 403 and allow_forbidden:
                return None
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                wait = int(e.headers.get("Retry-After") or 2 ** attempt)
                print(f"Notion API {e.code} 오류, {wait}초 후 재시도 ({attempt}/{retries})")
                time.sleep(wait)
                continue
            raise SystemExit(f"Notion API 오류 {e.code}: {detail}")
        except urllib.error.URLError as e:
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise SystemExit(f"Notion API 연결 실패: {e.reason}")


def fetch_all():
    rows, cursor = [], None
    while True:
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        data = notion_request(f"databases/{DB_ID}/query", body=body, method="POST")
        rows.extend(data.get("results", []))
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return rows


def fetch_comments(page_id):
    """특정 노션 페이지에 달린 댓글 목록을 가져온다.

    통합(Integration)에 '댓글 읽기(Read comments)' 권한이 없으면
    전체 동기화를 멈추지 않고 경고만 남긴 뒤 빈 목록을 반환한다.
    """
    global _comments_forbidden
    if not page_id or _comments_forbidden:
        return []
    comments, cursor = [], None
    while True:
        params = {"block_id": page_id, "page_size": 100}
        if cursor:
            params["start_cursor"] = cursor
        qs = urllib.parse.urlencode(params)
        data = notion_request(f"comments?{qs}", method="GET", allow_forbidden=True)
        if data is None:
            _comments_forbidden = True
            print("[경고] Notion 통합에 '댓글 읽기(Read comments)' 권한이 없어 댓글을 건너뜁니다.")
            return []
        for c in data.get("results", []):
            text = "".join(x.get("plain_text", "") for x in c.get("rich_text", [])).strip()
            if text:
                comments.append({"t": text, "d": c.get("created_time", "")})
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    comments.sort(key=lambda x: x["d"])
    return comments


def extract_file_url(obj):
    """Notion file / external 객체에서 (URL, 노션 내부 파일 여부)를 꺼낸다."""
    if not isinstance(obj, dict):
        return "", False
    t = obj.get("type")
    if t == "file":
        return (obj.get("file") or {}).get("url", ""), True
    if t == "external":
        return (obj.get("external") or {}).get("url", ""), False
    return "", False


def is_direct_image_url(url):
    """URL 경로가 직접 이미지 파일 확장자로 끝나는지 확인한다."""
    path = urllib.parse.urlparse(url or "").path.lower()
    return any(path.endswith(ext) for ext in IMAGE_EXTS)


def upgrade_google_photo_url(url):
    """Google Photos lh3 이미지 URL의 썸네일 크기 제한을 고해상도(=w1600)로 바꾼다."""
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    if "googleusercontent.com" not in parsed.netloc.lower():
        return url
    base = re.sub(r"=[a-zA-Z0-9_-]+$", "", url)
    return f"{base}=w1600"


def extract_og_image(html_text, base_url=""):
    """공유 페이지 HTML(Google Photos 등)에서 og:image / twitter:image URL을 추출한다."""
    patterns = (
        r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    )
    for pat in patterns:
        m = re.search(pat, html_text, flags=re.IGNORECASE)
        if m:
            found = html.unescape(m.group(1)).strip()
            if found:
                found = urllib.parse.urljoin(base_url, found)
                return upgrade_google_photo_url(found)
    return ""


def rewrite_share_url(url):
    """Google Drive 공유 링크를 직접 다운로드 URL로 변환한다."""
    m = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    parsed = urllib.parse.urlparse(url)
    if "drive.google.com" in parsed.netloc.lower():
        qs = urllib.parse.parse_qs(parsed.query)
        if "id" in qs and qs["id"]:
            return f"https://drive.google.com/uc?export=download&id={qs['id'][0]}"
    return url


def guess_ext(url, content_type="", data=b""):
    path = urllib.parse.urlparse(url).path.lower()
    for ext in IMAGE_EXTS:
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    ct = content_type.lower()
    if "heic" in ct or "heif" in ct or is_heic_bytes(data):
        return ".heic"
    if "png" in ct:
        return ".png"
    if "webp" in ct:
        return ".webp"
    if "gif" in ct:
        return ".gif"
    return ".jpg"


def is_heic_bytes(data):
    """파일 앞부분(ftyp)으로 HEIC/HEIF 포맷인지 확인한다."""
    if len(data) < 12 or data[4:8] != b"ftyp":
        return False
    brand = data[8:12].lower()
    return brand in (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1")


def convert_heic_to_jpeg(raw_bytes):
    """HEIC/HEIF 바이트를 브라우저가 읽을 수 있는 JPEG 바이트로 변환한다."""
    try:
        from PIL import Image, ImageOps
        import pillow_heif
        pillow_heif.register_heif_opener()
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88, optimize=True)
            return buf.getvalue()
    except ImportError:
        pass
    except Exception as e:
        print(f"[경고] pillow-heif 변환 실패: {e}")

    # macOS sips 또는 heif-convert CLI 폴백
    for tool in ("sips", "heif-convert"):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                src = os.path.join(tmp, "in.heic")
                dst = os.path.join(tmp, "out.jpg")
                with open(src, "wb") as f:
                    f.write(raw_bytes)
                cmd = (["sips", "-s", "format", "jpeg", src, "--out", dst]
                       if tool == "sips" else ["heif-convert", src, dst])
                res = subprocess.run(cmd, capture_output=True, check=False)
                if res.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0:
                    with open(dst, "rb") as f:
                        return f.read()
        except FileNotFoundError:
            continue
    return None


def safe_page_key(page_id):
    """한글·공백·하이픈 없는 영문/숫자 32자리 안전 파일명 키를 만든다."""
    cleaned = re.sub(r"[^a-zA-Z0-9]", "", page_id or "")
    return cleaned or "item"


def save_image(url, page_id, idx):
    """Notion 내부 호스팅 이미지는 1시간 뒤 만료되므로 images/ 폴더에 저장해 상대 경로를 쓴다."""
    if not url:
        return ""
    clean_id = safe_page_key(page_id)
    os.makedirs(IMAGES_DIR, exist_ok=True)
    web_exts = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")

    # 이미 받아둔 웹 호환 파일이 정상 크기(>0)로 있으면 재사용한다
    for ext in web_exts:
        existing = os.path.join(IMAGES_DIR, f"{clean_id}_{idx}{ext}")
        if os.path.exists(existing):
            if os.path.getsize(existing) > 0:
                return f"{IMAGES_DIR}/{clean_id}_{idx}{ext}"
            os.remove(existing)  # 0바이트 깨진 파일은 삭제 후 다시 받는다

    # 기존에 .heic/.heif 로 남아 있던 파일이 있으면 JPEG 변환을 시도한다
    for hext in (".heic", ".heif"):
        old_heic = os.path.join(IMAGES_DIR, f"{clean_id}_{idx}{hext}")
        if os.path.exists(old_heic):
            if os.path.getsize(old_heic) > 0:
                with open(old_heic, "rb") as f:
                    jpg = convert_heic_to_jpeg(f.read())
                if jpg:
                    rel = f"{IMAGES_DIR}/{clean_id}_{idx}.jpg"
                    with open(rel, "wb") as f:
                        f.write(jpg)
                    os.remove(old_heic)
                    return rel
            else:
                os.remove(old_heic)

    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; coffee-tasting-notes-sync/1.0)"}
        fetch_url = rewrite_share_url(url)
        req = urllib.request.Request(fetch_url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as res:
            data = res.read()
            ct = res.headers.get("Content-Type", "")
            final_url = res.geturl() if hasattr(res, "geturl") else fetch_url
        if not data:
            print(f"[경고] 0바이트 이미지 응답 ({page_id})")
            return ""
        # Google Photos 공유 링크 등 HTML 페이지가 돌아오면 og:image 에서 실제 이미지 URL을 꺼내 다시 받는다
        if "text/html" in ct.lower() or data[:20].lstrip().lower().startswith((b"<!doctype", b"<html")):
            html_text = data.decode("utf-8", "replace")
            img_url = extract_og_image(html_text, final_url)
            if not img_url:
                print(f"[경고] 공유 링크에서 이미지를 찾을 수 없습니다 ({page_id}): {url}")
                return ""
            req2 = urllib.request.Request(img_url, headers=headers)
            with urllib.request.urlopen(req2, timeout=30) as res2:
                data = res2.read()
                ct = res2.headers.get("Content-Type", "")
                fetch_url = img_url
            if not data or "text/html" in ct.lower() or data[:20].lstrip().lower().startswith((b"<!doctype", b"<html")):
                print(f"[경고] 추출한 이미지 URL 응답이 올바르지 않습니다 ({page_id}): {img_url}")
                return ""
        ext = guess_ext(fetch_url, ct, data)
        if ext in (".heic", ".heif"):
            jpg = convert_heic_to_jpeg(data)
            if jpg:
                data = jpg
                ext = ".jpg"
            else:
                print(f"[경고] HEIC/HEIF 변환 도구가 없어 원본 그대로 저장합니다 ({page_id}): {clean_id}_{idx}{ext}")
        rel = f"{IMAGES_DIR}/{clean_id}_{idx}{ext}"
        tmp = rel + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, rel)
        return rel
    except Exception as e:
        print(f"[경고] 이미지 저장 실패 ({page_id}): {e}")
        return ""


_blocks_forbidden = False


def fetch_block_images(page_id, _depth=0):
    """페이지 본문(단·토글·콜아웃 등 중첩 블록 포함) 안에 있는 image 블록을 모두 가져온다."""
    global _blocks_forbidden
    if not page_id or _blocks_forbidden or _depth > 4:
        return []
    urls, cursor = [], None
    while True:
        params = {"page_size": 100}
        if cursor:
            params["start_cursor"] = cursor
        qs = urllib.parse.urlencode(params)
        data = notion_request(f"blocks/{page_id}/children?{qs}", method="GET", allow_forbidden=True)
        if data is None:
            _blocks_forbidden = True
            print("[경고] Notion 통합에 본문 블록 읽기 권한이 없어 본문 이미지를 건너뜁니다.")
            return []
        for blk in data.get("results", []):
            bt = blk.get("type")
            if bt == "image":
                u, is_notion = extract_file_url(blk.get("image"))
                if u:
                    urls.append((u, is_notion))
            elif bt == "file":
                # Mac 사진 앱 등에서 드래그해 올리면 image 대신 file 블록으로 들어가는 경우가 있다
                u, is_notion = extract_file_url(blk.get("file"))
                if u:
                    path = urllib.parse.urlparse(u).path.lower()
                    if any(path.endswith(e) for e in IMAGE_EXTS) or "." not in os.path.basename(path):
                        urls.append((u, is_notion))
            elif blk.get("has_children") and blk.get("id"):
                urls.extend(fetch_block_images(blk["id"], _depth + 1))
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return urls


def collect_images(row, fetch_blocks_fn=None, save_fn=save_image):
    """DB 사진 속성(Files & media / URL) → 페이지 커버 → 페이지 본문 image 블록 순으로 모은다."""
    raw = []
    pr = row.get("properties", {})
    for prop in pr.values():
        if not isinstance(prop, dict):
            continue
        if prop.get("type") == "files":
            for fobj in prop.get("files", []):
                u, is_notion = extract_file_url(fobj)
                if u:
                    raw.append((u, is_notion))
        elif prop.get("type") == "url":
            u = (prop.get("url") or "").strip()
            if u and any(urllib.parse.urlparse(u).path.lower().endswith(e) for e in IMAGE_EXTS):
                raw.append((u, False))
    cu, c_notion = extract_file_url(row.get("cover"))
    if cu:
        raw.append((cu, c_notion))
    page_id = row.get("id", "")
    if fetch_blocks_fn and page_id:
        raw.extend(fetch_blocks_fn(page_id))

    result, seen = [], set()
    for idx, (u, is_notion) in enumerate(raw):
        if is_notion:
            saved = save_fn(u, page_id, idx)
        elif is_direct_image_url(u):
            saved = u
        else:
            # Google Photos 등 공유 페이지 링크는 실제 이미지를 추출해 로컬 저장, 실패 시 원본 링크 유지
            saved = save_fn(u, page_id, idx) or u
        if saved and saved not in seen:
            seen.add(saved)
            result.append(saved)
    return result


def collect_blend(pr):
    """'비율 1..4' 같은 숫자 속성과 짝꿍 이름(원산지 1..4 등)을 묶어 블렌드 비율 목록을 만든다."""
    numbered = []
    for key, prop in pr.items():
        m = re.fullmatch(r"비율\s*(\d+)", key.strip())
        if not m:
            continue
        val = prop_number(prop)
        if val is None or val <= 0:
            continue
        idx = int(m.group(1))
        label = ""
        for prefix in ("원산지", "원두", "구성", "국가", "나라", "품종"):
            for cand in (f"{prefix} {idx}", f"{prefix}{idx}"):
                if cand in pr:
                    label = prop_text(pr[cand])
                    if label:
                        break
            if label:
                break
        numbered.append((idx, label, val))

    numbered.sort(key=lambda x: x[0])
    blend = []
    if numbered:
        vals = [v for _, _, v in numbered]
        # Notion '백분율(%)' 서식은 0.4 형태로 오므로 100을 곱해 퍼센트 숫자로 맞춘다
        is_fraction = all(0 < v <= 1 for v in vals) and sum(vals) <= 1.01
        for idx, label, val in numbered:
            pct = round(val * 100, 2) if is_fraction else round(val, 2)
            if float(pct).is_integer():
                pct = int(pct)
            blend.append({"l": label or f"구성 {idx}", "v": pct})

    blend_text = ""
    for cand in ("블렌드 비율", "원산지 비율", "블렌드", "비율"):
        if cand in pr:
            txt = prop_text(pr[cand])
            if txt:
                blend_text = txt
                break
    return blend, blend_text


def collect_origin(pr):
    """'원산지'가 비어 있으면 '원산지 1'(싱글오리진/블렌딩)과 '원산지 2~4'(국가명)를 조합한다."""
    legacy = prop_text(pr.get("원산지"))
    if legacy:
        return legacy

    kind = prop_text(pr.get("원산지 1"))
    countries = []
    for idx in (2, 3, 4):
        c = ""
        for cand in (f"원산지 {idx}", f"원산지{idx}"):
            if cand in pr:
                c = prop_text(pr[cand])
                if c:
                    break
        if c and c not in countries:
            countries.append(c)

    if kind == "싱글오리진":
        if countries:
            return countries[0] if len(countries) == 1 else "·".join(countries)
        return kind
    if kind == "블렌딩":
        if countries:
            return f"블렌딩 ({'·'.join(countries)})"
        return kind

    if countries:
        joined = "·".join(countries)
        return f"{kind} ({joined})" if kind else joined
    return kind


def to_item(row, comments=None, images=None):
    pr = row.get("properties", {})
    blend, blend_text = collect_blend(pr)
    return {
        "n": prop_text(pr.get("원두명")),
        "d": prop_text(pr.get("시음일")),
        "r": norm_roaster(prop_text(pr.get("로스터리"))),
        "o": collect_origin(pr),
        "p": prop_text(pr.get("가공방식")),
        "rt": prop_text(pr.get("배전도")),
        "b": prop_text(pr.get("추출 방식")),
        "f": prop_list(pr.get("향미 노트")),
        "ac": prop_number(pr.get("산미")),
        "sw": prop_number(pr.get("단맛")),
        "bd": prop_number(pr.get("바디감")),
        "sc": prop_number(pr.get("총점")),
        "m": prop_text(pr.get("메모")),
        "fav": prop_bool(pr.get("인생커피")),
        "bl": blend,
        "blt": blend_text,
        "cm": comments if comments is not None else [],
        "img": images if images is not None else [],
    }


def load_previous():
    try:
        with open(OUTPUT_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def check_schema(rows):
    """Notion 에서 속성(열) 이름이 바뀌었는지 확인한다.

    필수 속성이 없으면 오류로 멈추고(웹 페이지가 비는 것을 막기 위해),
    선택 속성이 없으면 경고만 출력한다.
    """
    if not rows:
        return
    found = set()
    for row in rows:
        found.update(row.get("properties", {}).keys())
    missing_required = [k for k in REQUIRED_PROPS if k not in found]
    if missing_required:
        raise SystemExit(
            f"Notion 데이터베이스에 필수 속성 {missing_required} 이(가) 없습니다. "
            f"속성 이름이 바뀌었는지 확인하세요. (현재 속성: {sorted(found)})"
        )
    missing_optional = [k for k in OPTIONAL_PROPS if k not in found]
    if missing_optional:
        print(f"[경고] Notion 에서 찾을 수 없는 속성: {missing_optional} (해당 값은 빈 칸으로 저장됨)")


def build_items(rows, fetch_comments_fn=None, fetch_blocks_fn=None, save_img_fn=save_image):
    items = []
    for r in rows:
        item = to_item(r)
        if not item["n"]:  # 이름 없는 빈 행 제외
            continue
        if fetch_comments_fn and r.get("id"):
            item["cm"] = fetch_comments_fn(r["id"])
        item["img"] = collect_images(r, fetch_blocks_fn=fetch_blocks_fn, save_fn=save_img_fn)
        items.append(item)
    # 최신 시음일 순, 같은 날이면 이름 순 (항상 같은 순서가 되도록)
    items.sort(key=lambda x: x["n"])
    items.sort(key=lambda x: x["d"], reverse=True)
    return items


def cleanup_orphan_images(items):
    """더 이상 data.json 에서 쓰지 않는 images/ 내 오래된·고아 파일을 정리한다."""
    if not os.path.isdir(IMAGES_DIR):
        return
    used = {os.path.normpath(p) for item in items for p in item.get("img", []) if not p.startswith("http")}
    for name in os.listdir(IMAGES_DIR):
        rel = os.path.normpath(os.path.join(IMAGES_DIR, name))
        if os.path.isfile(rel) and rel not in used:
            os.remove(rel)


def main():
    if not TOKEN:
        sys.exit("NOTION_TOKEN 환경변수가 설정되지 않았습니다.")

    rows = fetch_all()
    check_schema(rows)
    items = build_items(rows, fetch_comments_fn=fetch_comments, fetch_blocks_fn=fetch_block_images)
    cleanup_orphan_images(items)

    prev = load_previous()
    # 안전장치: 기존 기록이 있는데 갑자기 0건이 되면 실수(권한 해제 등)일 가능성이 높으므로 덮어쓰지 않는다
    if not items and prev.get("notes") and os.environ.get("ALLOW_EMPTY") != "1":
        raise SystemExit(
            f"Notion 에서 가져온 기록이 0건입니다 (기존 {len(prev['notes'])}건). "
            "data.json 을 지키기 위해 중단합니다. 정말 비우려면 ALLOW_EMPTY=1 로 실행하세요."
        )
    if prev.get("notes") == items:
        print(f"변경 없음 ({len(items)}건) - data.json 을 그대로 둡니다.")
        return

    out = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "notes": items}
    tmp = OUTPUT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, OUTPUT_FILE)  # 쓰기 도중 실패해도 기존 파일이 깨지지 않도록
    print(f"Synced {len(items)} notes to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
