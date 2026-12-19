"""compress_notion_photos.py 핵심 로직 단위 테스트."""

import argparse
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import compress_notion_photos as cnp


def make_test_image_bytes(width, height, fmt="PNG", mode="RGBA", exif_orientation=None):
    """테스트용 이미지 바이트를 생성한다."""
    img = Image.new(mode, (width, height), color=(180, 120, 80, 255) if mode == "RGBA" else (180, 120, 80))
    buf = io.BytesIO()
    save_kwargs = {}
    if exif_orientation is not None and fmt == "JPEG":
        exif = img.getexif()
        exif[0x0112] = exif_orientation  # Orientation 태그
        save_kwargs["exif"] = exif.tobytes()
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


class TestCompressNotionPhotos(unittest.TestCase):
    def test_should_skip_image(self):
        one_mb = 1024 * 1024
        self.assertTrue(cnp.should_skip_image(500 * 1024, "JPEG", one_mb))
        self.assertTrue(cnp.should_skip_image(one_mb, "WEBP", one_mb))
        self.assertFalse(cnp.should_skip_image(one_mb + 1, "JPEG", one_mb))
        self.assertFalse(cnp.should_skip_image(300 * 1024, "PNG", one_mb))
        self.assertFalse(cnp.should_skip_image(300 * 1024, "HEIC", one_mb))
        self.assertFalse(cnp.should_skip_image(None, "JPEG", one_mb))

    def test_compress_image_resize_and_size_limit(self):
        raw = make_test_image_bytes(2400, 1800, fmt="PNG", mode="RGBA")
        compressed, quality, new_size = cnp.compress_image(raw, max_px=1600, target_mb=1.0)
        self.assertLessEqual(len(compressed), 1024 * 1024)
        self.assertEqual(new_size, (1600, 1200))
        self.assertIn(quality, cnp.QUALITY_STEPS)
        with Image.open(io.BytesIO(compressed)) as out_img:
            self.assertEqual(out_img.format, "JPEG")
            self.assertEqual(out_img.size, (1600, 1200))

    def test_compress_image_exif_transpose(self):
        # 800x400 가로 이미지에 Orientation=6(90도 회전)을 주면 보정 후 400x800 세로가 되어야 함
        raw = make_test_image_bytes(800, 400, fmt="JPEG", mode="RGB", exif_orientation=6)
        compressed, _, new_size = cnp.compress_image(raw, max_px=1600, target_mb=1.0)
        self.assertEqual(new_size, (400, 800))
        with Image.open(io.BytesIO(compressed)) as out_img:
            self.assertEqual(out_img.size, (400, 800))

    def test_preserve_external_and_mixed_files_order_no_backup(self):
        """external 링크 보존, 건너뛴 file 보존, 압축 file_upload 교체가 기존 순서대로 동작하는지 검증."""
        large_png = make_test_image_bytes(2000, 1500, fmt="PNG", mode="RGBA")
        fake_page = {
            "id": "page-1234-5678",
            "properties": {
                "원두명": {"type": "title", "title": [{"plain_text": "테스트 원두"}]},
                "사진": {
                    "type": "files",
                    "files": [
                        {
                            "name": "google-photo",
                            "type": "external",
                            "external": {"url": "https://lh3.googleusercontent.com/sample"},
                        },
                        {
                            "name": "big_photo.png",
                            "type": "file",
                            "file": {"url": "https://example.com/big.png", "expiry_time": "2026-12-20T00:00:00Z"},
                        },
                        {
                            "name": "small.jpg",
                            "type": "file",
                            "file": {"url": "https://example.com/small.jpg", "expiry_time": "2026-12-20T00:00:00Z"},
                        },
                    ],
                },
            },
        }

        patched_calls = []

        def fake_head(_session, url):
            if "small.jpg" in url:
                return 200 * 1024, "image/jpeg"
            return 3 * 1024 * 1024, "image/png"

        def fake_download(_session, _url):
            return large_png, "image/png"

        def fake_upload(_session, _token, filename, _jpeg_bytes):
            self.assertEqual(filename, "big_photo.jpg")
            return "uploaded-id-999"

        def fake_patch(_session, _token, page_id, prop_name, new_files):
            patched_calls.append((page_id, prop_name, new_files))

        with tempfile.TemporaryDirectory() as tmpdir:
            backup_path = os.path.join(tmpdir, "backup_original_photos")
            args = argparse.Namespace(
                dry_run=False,
                max_mb=1.0,
                max_px=1600,
                prop="사진",
                backup_dir=backup_path,
                no_backup=True,
            )
            with patch.object(cnp, "get_config", return_value=("fake-token", "fake-db")), \
                 patch.object(cnp, "fetch_all_pages", return_value=[fake_page]), \
                 patch.object(cnp, "probe_file_head", side_effect=fake_head), \
                 patch.object(cnp, "download_file", side_effect=fake_download), \
                 patch.object(cnp, "upload_file_to_notion", side_effect=fake_upload), \
                 patch.object(cnp, "update_page_files_property", side_effect=fake_patch):
                exit_code = cnp.process_database(args)

            self.assertEqual(exit_code, 0)
            self.assertFalse(os.path.exists(backup_path))

        self.assertEqual(len(patched_calls), 1)
        page_id, prop_name, files_out = patched_calls[0]
        self.assertEqual(page_id, "page-1234-5678")
        self.assertEqual(prop_name, "사진")
        self.assertEqual([f["type"] for f in files_out], ["external", "file_upload", "file"])
        self.assertEqual(files_out[0]["external"]["url"], "https://lh3.googleusercontent.com/sample")
        self.assertEqual(files_out[1]["file_upload"]["id"], "uploaded-id-999")
        self.assertEqual(files_out[2]["file"]["url"], "https://example.com/small.jpg")


if __name__ == "__main__":
    unittest.main()
