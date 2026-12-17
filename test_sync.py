"""sync_notion.py 의 핵심 동작과 안전장치를 검증하는 자동 테스트."""
import json
import os
import tempfile
import unittest

import sync_notion as s


def make_row(name="테스트 원두", date="2026-12-17", roaster="유정1995",
             flavors=None, score=4.0, acidity=3.5, fav=True):
    return {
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

    def test_main_skips_write_when_unchanged_and_blocks_empty_overwrite(self):
        orig_cwd = os.getcwd()
        orig_token = s.TOKEN
        orig_fetch = s.fetch_all
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.chdir(tmp)
                s.TOKEN = "test-token"
                s.fetch_all = lambda: [make_row()]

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


if __name__ == "__main__":
    unittest.main()
