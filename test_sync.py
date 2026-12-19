"""sync_notion.py 의 핵심 동작과 안전장치를 검증하는 자동 테스트."""
import json
import os
import tempfile
import unittest

import sync_notion as s


def make_row(name="테스트 원두", date="2026-12-17", roaster="유정1995",
             flavors=None, score=4.0, acidity=3.5, fav=True, row_id="page-1"):
    return {
        "id": row_id,
        "properties": {
            "원두명": {"type": "title", "title": [{"plain_text": name}] if name else []},
            "시음일": {"type": "date", "date": {"start": date} if date else None},
            "로스터리": {"type": "select", "select": {"name": roaster} if roaster else None},
            "원산지": {"type": "select", "select": {"name": "에티오피아"}},
            "가공방식": {"type": "select", "select": {"name": "내추럴"}},
            "배전도": {"type": "select", "select": {"name": "약배전"}},
            "추출 방식": {"type": "select", "select": {"name": "드립백"}},
            "향미 노트": {
                "type": "multi_select",
                "multi_select": [{"name": f} for f in (flavors or ["자몽, 레몬", "꿀"])],
            },
            "산미": {"type": "number", "number": acidity},
            "단맛": {"type": "number", "number": None},
            "바디감": {"type": "number", "number": None},
            "총점": {"type": "number", "number": score},
            "메모": {"type": "rich_text", "rich_text": [{"plain_text": "메모 내용"}]},
            "인생커피": {"type": "checkbox", "checkbox": fav},
        }
    }


class TestSyncNotion(unittest.TestCase):
    def test_to_item_converts_types_and_preserves_comma_tags(self):
        item = s.to_item(make_row())
        self.assertEqual(item["n"], "테스트 원두")
        self.assertEqual(item["r"], "유정 1995")  # 로스터리 표기 통일
        self.assertEqual(item["f"], ["자몽, 레몬", "꿀"])  # 쉼표 포함 태그 유지
        self.assertEqual(item["sc"], 4)  # 정수형 변환
        self.assertEqual(item["ac"], 3.5)  # 소수형 유지
        self.assertIsNone(item["sw"])  # 빈 숫자는 None
        self.assertTrue(item["fav"])

    def test_build_items_skips_empty_and_sorts_consistently(self):
        rows = [
            make_row(name="", date="2026-12-17"),
            make_row(name="나 원두", date="2026-12-16"),
            make_row(name="가 원두", date="2026-12-16"),
            make_row(name="최신 원두", date="2026-12-17"),
        ]
        items = s.build_items(rows)
        self.assertEqual([x["n"] for x in items], ["최신 원두", "가 원두", "나 원두"])

    def test_check_schema_fails_when_required_prop_missing(self):
        bad_rows = [{"properties": {"다른이름": {"type": "title", "title": []}}}]
        with self.assertRaises(SystemExit):
            s.check_schema(bad_rows)

    def test_build_items_includes_comments_and_handles_forbidden(self):
        # 댓글 수집 함수가 넘겨준 댓글이 결과에 포함되는지 확인
        rows = [make_row(name="댓글 원두", row_id="p-1")]
        items = s.build_items(rows, fetch_comments_fn=lambda pid: [{"t": f"{pid} 첫 댓글", "d": "2026-12-17T01:00:00Z"}])
        self.assertEqual(items[0]["cm"], [{"t": "p-1 첫 댓글", "d": "2026-12-17T01:00:00Z"}])

        # 댓글 읽기 권한이 없어 403(None)이 돌아와도 오류가 나지 않고 빈 목록을 반환하는지 확인
        orig_req = s.notion_request
        orig_flag = s._comments_forbidden
        try:
            s._comments_forbidden = False
            s.notion_request = lambda *a, **kw: None
            self.assertEqual(s.fetch_comments("p-1"), [])
            self.assertTrue(s._comments_forbidden)
        finally:
            s.notion_request = orig_req
            s._comments_forbidden = orig_flag

    def test_collect_images_from_props_cover_and_blocks(self):
        # 1) DB 속성(file + external) + cover(중복) + 본문 image 블록
        row = make_row(name="사진 원두", row_id="43835728-5452-8000-aaaa-111111111111")
        row["properties"]["사진"] = {
            "type": "files",
            "files": [
                {"type": "file", "file": {"url": "https://notion.so/temp1.png"}},
                {"type": "external", "external": {"url": "https://example.com/bean.jpg"}},
            ],
        }
        row["cover"] = {"type": "external", "external": {"url": "https://example.com/bean.jpg"}}  # 중복 URL
        items = s.build_items(
            [row],
            fetch_blocks_fn=lambda pid: [("https://notion.so/block.webp", True)],
            save_img_fn=lambda url, pid, idx: f"images/{s.safe_page_key(pid)}_{idx}.jpg",
        )
        imgs = items[0]["img"]
        self.assertEqual(
            imgs,
            [
                "images/4383572854528000aaaa111111111111_0.jpg",
                "https://example.com/bean.jpg",
                "images/4383572854528000aaaa111111111111_3.jpg",
            ],
        )
        # 모든 경로가 '/' 로 시작하지 않는 상대 경로(또는 https:// 외부 URL)여야 함
        for p in imgs:
            self.assertFalse(p.startswith("/"))

    def test_collect_images_from_cover_and_nested_blocks_without_prop(self):
        # DB 속성에 사진이 없어도 cover + 중첩 본문 블록(column 등)에서 수집되는지 확인
        row1 = make_row(name="본문 사진 1", row_id="43835728-5452-8000-aaaa-111111111111")
        row2 = make_row(name="본문 사진 2", row_id="43835728-5452-8000-bbbb-222222222222")
        row1["cover"] = {"type": "file", "file": {"url": "https://notion.so/cover1.jpg"}}

        orig_req = s.notion_request
        orig_flag = s._blocks_forbidden
        try:
            s._blocks_forbidden = False
            def fake_req(path, **kw):
                if path.startswith("blocks/43835728-5452-8000-aaaa-111111111111/children"):
                    return {"results": [{"id": "col-1", "type": "column", "has_children": True}], "has_more": False}
                if path.startswith("blocks/col-1/children"):
                    return {"results": [
                        {"type": "image", "image": {"type": "file", "file": {"url": "https://notion.so/nested.png"}}},
                        {"type": "file", "file": {"type": "file", "file": {"url": "https://notion.so/photo.heic"}}},
                        {"type": "file", "file": {"type": "file", "file": {"url": "https://notion.so/doc.pdf"}}},
                    ], "has_more": False}
                return {"results": [{"type": "image", "image": {"type": "external", "external": {"url": "https://example.com/ext.png"}}}], "has_more": False}
            s.notion_request = fake_req

            items = s.build_items(
                [row1, row2],
                fetch_blocks_fn=s.fetch_block_images,
                save_img_fn=lambda url, pid, idx: f"images/{s.safe_page_key(pid)}_{idx}.jpg",
            )
            # 앞 12자리가 같아도 서로 다른 파일명으로 저장되어야 함
            self.assertNotEqual(items[0]["img"][0], items[1]["img"][0])
            by_name = {x["n"]: x["img"] for x in items}
            self.assertEqual(
                by_name["본문 사진 1"],
                [
                    "images/4383572854528000aaaa111111111111_0.jpg",
                    "images/4383572854528000aaaa111111111111_1.jpg",
                    "images/4383572854528000aaaa111111111111_2.jpg",
                ],
            )
            self.assertEqual(by_name["본문 사진 2"], ["https://example.com/ext.png"])
        finally:
            s.notion_request = orig_req
            s._blocks_forbidden = orig_flag

    def test_save_image_replaces_zero_byte_file(self):
        orig_cwd = os.getcwd()
        orig_urlopen = s.urllib.request.urlopen
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.chdir(tmp)
                os.makedirs(s.IMAGES_DIR, exist_ok=True)
                pid = "43835728-5452-8000-cccc-333333333333"
                broken = os.path.join(s.IMAGES_DIR, f"{s.safe_page_key(pid)}_0.jpg")
                open(broken, "wb").close()  # 0바이트 깨진 파일

                class FakeRes:
                    headers = {"Content-Type": "image/jpeg"}
                    def read(self): return b"\xff\xd8\xff\xe0valid-jpg"
                    def __enter__(self): return self
                    def __exit__(self, *a): pass

                s.urllib.request.urlopen = lambda req, timeout=30: FakeRes()
                rel = s.save_image("https://notion.so/x.jpg", pid, 0)
                self.assertEqual(rel, f"images/{s.safe_page_key(pid)}_0.jpg")
                self.assertGreater(os.path.getsize(rel), 0)
        finally:
            os.chdir(orig_cwd)
            s.urllib.request.urlopen = orig_urlopen

    def test_collect_blend_ratios_and_labels(self):
        row = make_row(name="블렌드 테스트")
        row["properties"]["원산지 2"] = {"type": "select", "select": {"name": "에티오피아"}}
        row["properties"]["비율 2"] = {"type": "number", "number": 0.4}
        row["properties"]["원산지 3"] = {"type": "select", "select": {"name": "콜롬비아"}}
        row["properties"]["비율 3"] = {"type": "number", "number": 0.35}
        row["properties"]["비율 4"] = {"type": "number", "number": 0.25}
        row["properties"]["블렌드 비율"] = {"type": "formula", "formula": {"type": "string", "string": "100%"}}
        item = s.to_item(row)
        self.assertEqual(
            item["bl"],
            [
                {"l": "에티오피아", "v": 40},
                {"l": "콜롬비아", "v": 35},
                {"l": "구성 4", "v": 25},
            ],
        )
        self.assertEqual(item["blt"], "100%")

    def test_main_skips_write_when_unchanged_and_blocks_empty_overwrite(self):
        orig_cwd = os.getcwd()
        orig_token = s.TOKEN
        orig_fetch = s.fetch_all
        orig_comments = s.fetch_comments
        orig_blocks = s.fetch_block_images
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.chdir(tmp)
                s.TOKEN = "test-token"
                s.fetch_all = lambda: [make_row()]
                s.fetch_comments = lambda pid: []
                s.fetch_block_images = lambda pid: []

                # 1회차: 새 파일 저장
                s.main()
                with open(s.OUTPUT_FILE, encoding="utf-8") as f:
                    first_text = f.read()
                first_data = json.loads(first_text)
                self.assertEqual(len(first_data["notes"]), 1)

                # 2회차: 데이터 변동 없으면 파일 내용(updated_at 포함) 그대로 유지
                s.main()
                with open(s.OUTPUT_FILE, encoding="utf-8") as f:
                    second_text = f.read()
                self.assertEqual(first_text, second_text)

                # 3회차: 갑자기 0건이 오면 기존 파일을 덮어쓰지 않고 중단
                s.fetch_all = lambda: []
                with self.assertRaises(SystemExit):
                    s.main()
                with open(s.OUTPUT_FILE, encoding="utf-8") as f:
                    self.assertEqual(f.read(), first_text)
        finally:
            os.chdir(orig_cwd)
            s.TOKEN = orig_token
            s.fetch_all = orig_fetch
            s.fetch_comments = orig_comments
            s.fetch_block_images = orig_blocks

    def test_collect_origin_from_split_columns(self):
        # 1) 싱글오리진 + 원산지 2 → 국가명만 깔끔하게 표시
        single_row = make_row(name="싱글 테스트")
        del single_row["properties"]["원산지"]
        single_row["properties"]["원산지 1"] = {"type": "select", "select": {"name": "싱글오리진"}}
        single_row["properties"]["원산지 2"] = {"type": "select", "select": {"name": "에티오피아"}}
        self.assertEqual(s.to_item(single_row)["o"], "에티오피아")

        # 2) 블렌딩 + 원산지 2~4 → "블렌딩 (국가1·국가2·국가3)"
        blend_row = make_row(name="블렌딩 테스트")
        del blend_row["properties"]["원산지"]
        blend_row["properties"]["원산지 1"] = {"type": "select", "select": {"name": "블렌딩"}}
        blend_row["properties"]["원산지 2"] = {"type": "select", "select": {"name": "코스타리카"}}
        blend_row["properties"]["원산지 3"] = {"type": "select", "select": {"name": "에티오피아"}}
        blend_row["properties"]["원산지 4"] = {"type": "select", "select": {"name": "니카라과"}}
        self.assertEqual(s.to_item(blend_row)["o"], "블렌딩 (코스타리카·에티오피아·니카라과)")

        # 3) 원산지 2~4 없이 원산지 1만 있는 경우
        only_kind_row = make_row(name="구분만")
        del only_kind_row["properties"]["원산지"]
        only_kind_row["properties"]["원산지 1"] = {"type": "select", "select": {"name": "블렌딩"}}
        self.assertEqual(s.to_item(only_kind_row)["o"], "블렌딩")

        # 4) 원산지 1 없이 원산지 2만 있는 경우
        only_country_row = make_row(name="국가만")
        del only_country_row["properties"]["원산지"]
        only_country_row["properties"]["원산지 2"] = {"type": "select", "select": {"name": "케냐"}}
        self.assertEqual(s.to_item(only_country_row)["o"], "케냐")


if __name__ == "__main__":
    unittest.main()
