#!/usr/bin/env python3
"""Test xem truoc anh inline — phuong an A (21/11/2026).

- Phuong an A: anh thu nho 160x120 (dien thoai 120x90) trong bong
  bóng + dong chip ben duoi, bam anh mo anh day du o tab moi.
- Chi 5 duoi anh (.jpg/.jpeg/.png/.webp/.gif) hien preview, quyet
  bang duoi ten file (ban ghi tin khong co MIME); file khong phai
  anh giu chip nhu cu.
- Route xem inline: GET /center/files/<file_id>?xem=1 tra image/*
  + inline (giu kiem tra quyen + 404 chung); duoi khac / thieu
  ?xem=1 thi rot ve tai ve (octet-stream + attachment) nhu cu.
- Anh tai loi (404) thi JS (APP_JS) an khung preview, chi con chip.

unittest, stdlib-only. Moi gia tri secret trong test deu la mau
gia dang ro rang ("TEST-FAKE-..."), khong secret that, khong noi
dung tin that.
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS, APP_JS  # noqa: E402
from tests.unit.test_center_t3b import T3bUiFixture  # noqa: E402

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def _meta(file_name, size=478 * 1024):
    return {"file_id": "f-0123456789ab", "file_name": file_name,
            "file_size": size}


class TestImageDetection(unittest.TestCase):
    def test_known_extensions_case_insensitive(self):
        cases = {
            "anh.jpg": "image/jpeg", "ANH.JPG": "image/jpeg",
            "anh.jpeg": "image/jpeg", "anh.JPEG": "image/jpeg",
            "anh.png": "image/png", "anh.PNG": "image/png",
            "anh.webp": "image/webp", "anh.WEBP": "image/webp",
            "anh.gif": "image/gif", "anh.GIF": "image/gif",
        }
        for name, mime in cases.items():
            with self.subTest(name=name):
                self.assertTrue(ui_pages.is_image_file_name(name))
                self.assertEqual(
                    ui_pages.image_content_type(name), mime)

    def test_non_images(self):
        for name in ("tai-lieu.pdf", "nen.zip", "hop-dong.docx",
                     "video.mp4", "ghi-chu.txt", "khong-duoi",
                     "anh.png.exe", "anh.jpg ", "anh.png.zip"):
            with self.subTest(name=name):
                self.assertFalse(ui_pages.is_image_file_name(name))
                self.assertIsNone(ui_pages.image_content_type(name))

    def test_empty_or_missing_name(self):
        self.assertFalse(ui_pages.is_image_file_name(""))
        self.assertFalse(ui_pages.is_image_file_name(None))
        self.assertIsNone(ui_pages.image_content_type(""))


class TestChipHtml(unittest.TestCase):
    def test_image_file_has_preview_above_chip(self):
        html = ui_pages.center_file_chip_html(_meta("ho-3d.png"))
        # Preview: khung link + anh thu nho, mo tab moi.
        self.assertIn('<a class="center-file-preview"', html)
        self.assertIn('href="/center/files/f-0123456789ab?xem=1"', html)
        self.assertIn('target="_blank"', html)
        self.assertIn('rel="noopener"', html)
        self.assertIn('aria-label="Xem ảnh ho-3d.png cỡ lớn"', html)
        self.assertIn('<img class="center-file-preview-img"', html)
        self.assertIn('src="/center/files/f-0123456789ab?xem=1"', html)
        self.assertIn('alt="ho-3d.png"', html)
        self.assertIn('loading="lazy"', html)
        self.assertIn('decoding="async"', html)
        self.assertIn("Đang tải ảnh…", html)
        self.assertEqual(html.count("?xem=1"), 2)  # link + img
        # Chip ben duoi GIU NGUYEN: ten + dung luong + link tai ve.
        self.assertIn("Tệp đính kèm:", html)
        self.assertIn('href="/center/files/f-0123456789ab"', html)
        self.assertIn("ho-3d.png", html)
        self.assertIn("478 KB", html)
        # Preview dung TRUOC chip.
        self.assertLess(html.index("center-file-preview"),
                        html.index("center-file-chip"))
        # Khong handler inline (CSP cam).
        self.assertNotIn("onerror=", html)
        self.assertNotIn("onclick=", html)

    def test_non_image_file_chip_only(self):
        for name in ("tai-lieu.pdf", "nen.zip", "video.mp4"):
            with self.subTest(name=name):
                html = ui_pages.center_file_chip_html(_meta(name))
                self.assertNotIn("<img", html)
                self.assertNotIn("?xem=1", html)
                self.assertNotIn("center-file-preview", html)
                self.assertIn("Tệp đính kèm:", html)
                self.assertIn(name, html)

    def test_xss_name_escaped_everywhere(self):
        evil = '<script>alert(1)</script>.png'
        html = ui_pages.center_file_chip_html(_meta(evil))
        # The "<script>" phải được escape (không còn thẻ thật); chữ
        # "alert(1)" còn lại chỉ là text vô hại trong alt/chip.
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_long_name_truncated_in_chip_only(self):
        name = "a" * 50 + ".png"
        html = ui_pages.center_file_chip_html(_meta(name))
        # Chip cat 40 ky tu nhu cu; alt/aria-label giu ten day du.
        self.assertIn("a" * 37 + "…", html)
        self.assertIn('alt="%s"' % name, html)

    def test_non_dict_returns_empty(self):
        self.assertEqual(ui_pages.center_file_chip_html(None), "")
        self.assertEqual(ui_pages.center_file_chip_html("x"), "")

    def test_bubble_renders_preview_for_image(self):
        message = {"from_account": "muse-chinh", "kind": "bao-cao",
                   "body": "xem anh ho", "created_at": None,
                   "file": _meta("ho-3d.png")}
        html = ui_pages.center_message_bubble_html(
            message, {"muse-chinh": "Muse chính"})
        self.assertIn("center-file-preview-img", html)
        self.assertIn("?xem=1", html)
        self.assertIn("xem anh ho", html)

    def test_bubble_no_preview_for_pdf(self):
        message = {"from_account": "muse-chinh", "kind": "bao-cao",
                   "body": "xem file", "created_at": None,
                   "file": _meta("tai-lieu.pdf")}
        html = ui_pages.center_message_bubble_html(
            message, {"muse-chinh": "Muse chính"})
        self.assertNotIn("center-file-preview", html)
        self.assertIn("tai-lieu.pdf", html)


class TestInlineRoute(T3bUiFixture):
    def _upload(self, name, data):
        return self.center.save_file("owner", name, data)

    def test_inline_png_headers_and_bytes(self):
        meta = self._upload("anh.png", PNG_BYTES)
        session_cookie, _ = self.login()
        resp = self.get("/center/files/%s" % meta["file_id"],
                        session_cookie, query={"xem": ["1"]})
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.body, PNG_BYTES)
        self.assertEqual(resp.headers.get("Content-Type"), "image/png")
        self.assertTrue(resp.headers.get(
            "Content-Disposition", "").startswith("inline"))
        self.assertEqual(resp.headers.get("X-Content-Type-Options"),
                         "nosniff")
        self.assertEqual(resp.headers.get("Content-Length"),
                         str(len(PNG_BYTES)))

    def test_inline_each_image_extension(self):
        cases = (("a.jpg", JPG_BYTES, "image/jpeg"),
                 ("a.jpeg", JPG_BYTES, "image/jpeg"),
                 ("a.PNG", PNG_BYTES, "image/png"),
                 ("a.webp", PNG_BYTES, "image/webp"),
                 ("a.gif", PNG_BYTES, "image/gif"))
        session_cookie, _ = self.login()
        for name, data, mime in cases:
            with self.subTest(name=name):
                meta = self._upload(name, data)
                resp = self.get(
                    "/center/files/%s" % meta["file_id"],
                    session_cookie, query={"xem": ["1"]})
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), mime)
                self.assertTrue(resp.headers.get(
                    "Content-Disposition", "").startswith("inline"))

    def test_inline_non_image_falls_back_to_download(self):
        meta = self._upload("tai-lieu.pdf", b"du lieu pdf")
        session_cookie, _ = self.login()
        resp = self.get("/center/files/%s" % meta["file_id"],
                        session_cookie, query={"xem": ["1"]})
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.body, b"du lieu pdf")
        self.assertEqual(resp.headers.get("Content-Type"),
                         "application/octet-stream")
        self.assertIn("attachment",
                      resp.headers.get("Content-Disposition", ""))

    def test_download_unchanged_without_xem(self):
        meta = self._upload("anh.png", PNG_BYTES)
        session_cookie, _ = self.login()
        resp = self.get("/center/files/%s" % meta["file_id"],
                        session_cookie)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers.get("Content-Type"),
                         "application/octet-stream")
        self.assertIn("attachment",
                      resp.headers.get("Content-Disposition", ""))

    def test_xem_other_values_download(self):
        meta = self._upload("anh.png", PNG_BYTES)
        session_cookie, _ = self.login()
        for query in ({"xem": ["0"]}, {"xem": [""]}, {"xem": ["2"]}):
            with self.subTest(query=query):
                resp = self.get(
                    "/center/files/%s" % meta["file_id"],
                    session_cookie, query=query)
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"),
                                 "application/octet-stream")
                self.assertIn(
                    "attachment",
                    resp.headers.get("Content-Disposition", ""))

    def test_inline_missing_file_404(self):
        session_cookie, _ = self.login()
        resp = self.get("/center/files/f-000000000000",
                        session_cookie, query={"xem": ["1"]})
        self.assertEqual(resp.status, 404)

    def test_inline_deleted_file_404(self):
        meta = self._upload("anh.png", PNG_BYTES)
        self.assertTrue(self.center.delete_file(meta["file_id"]))
        session_cookie, _ = self.login()
        resp = self.get("/center/files/%s" % meta["file_id"],
                        session_cookie, query={"xem": ["1"]})
        self.assertEqual(resp.status, 404)

    def test_inline_requires_login(self):
        meta = self._upload("anh.png", PNG_BYTES)
        resp = self.app.handle(self.request(
            "GET", "/center/files/%s" % meta["file_id"],
            query={"xem": ["1"]}))
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.headers.get("Location"), "/login")

    def test_inline_post_rejected(self):
        meta = self._upload("anh.png", PNG_BYTES)
        session_cookie, csrf = self.login()
        resp = self.post("/center/files/%s" % meta["file_id"],
                         session_cookie, csrf, form={})
        self.assertEqual(resp.status, 405)

    def test_render_chat_tab_dm_room_shows_preview(self):
        png = self._upload("ho-3d.png", PNG_BYTES)
        self.center.append_message(
            "owner", "hoi", None, None, "gui anh rieng",
            "m-000000000099", file_id=png["file_id"],
            room="dm:muse-chinh")
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie, query={
            "tab": ["chat"], "room": ["dm:muse-chinh"]}).body.decode()
        self.assertEqual(html.count("center-file-preview-img"), 1)
        self.assertEqual(html.count("?xem=1"), 2)  # link + img
        self.assertIn("ho-3d.png", html)
        self.assertIn("gui anh rieng", html)

    def test_render_chat_tab_shows_preview_once(self):
        png = self._upload("ho-3d.png", PNG_BYTES)
        pdf = self._upload("tai-lieu.pdf", b"du lieu pdf")
        self.seed_message("owner", "hoi", "gui anh ho",
                          file_id=png["file_id"])
        self.seed_message("owner", "hoi", "gui file pdf",
                          file_id=pdf["file_id"])
        session_cookie, _ = self.login()
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        # Chi tin anh co preview (1 anh = 1 the img); tin pdf chi chip.
        self.assertEqual(html.count("center-file-preview-img"), 1)
        self.assertEqual(html.count("?xem=1"), 2)  # link + img
        self.assertIn("ho-3d.png", html)
        self.assertIn("tai-lieu.pdf", html)


class TestPreviewCssJs(unittest.TestCase):
    def test_css_preview_rules(self):
        self.assertIn(".center-file-preview {", APP_CSS)
        self.assertIn("width: 160px", APP_CSS)
        self.assertIn("height: 120px", APP_CSS)
        self.assertIn("object-fit: cover", APP_CSS)
        self.assertIn(".center-file-preview-img", APP_CSS)
        self.assertIn(".center-file-preview-loading", APP_CSS)
        # Mobile <=720px: thu nho 120x90 (cung selector, lan 2).
        self.assertEqual(APP_CSS.count(".center-file-preview {"), 2)
        self.assertIn("width: 120px; height: 90px;", APP_CSS)
        # (GD3 03/12/2026) Bong mem theo token --shadow-soft da
        # duyet o GD1/GD2/GD3: moi dong box-shadow phai dung token
        # (hoac bong thanh tab mobile cu), khong bong ghi cung moi.
        # (07/12/2026: them --shadow-top — bong huong len cua form
        # dinh day mobile; van la token, khong phai gia tri cung.)
        for line in APP_CSS.splitlines():
            if "box-shadow:" in line:
                self.assertTrue("var(--shadow-soft)" in line
                                or "var(--shadow-top)" in line
                                or "0 4px 16px" in line
                                or "box-shadow: none" in line, line)
        # NS-A1: khoi CSS cua anh <img> KHONG duoc dat background -
        # neu khong, nen duc che kin chu "Dang tai anh..." phia sau
        # va chu khong bao gio hien duoc luc tai.
        self.assertEqual(APP_CSS.count(".center-file-preview-img {"), 1)
        _img_start = APP_CSS.index(".center-file-preview-img {")
        _img_end = APP_CSS.index("}", _img_start)
        self.assertNotIn("background", APP_CSS[_img_start:_img_end])

    def test_js_error_fallback_hides_preview(self):
        self.assertIn("center-file-preview-img", APP_JS)
        self.assertIn("hideBrokenPreview", APP_JS)
        self.assertIn("naturalWidth", APP_JS)
        self.assertIn('closest(".center-file-preview")', APP_JS)
        self.assertIn("wrap.hidden = true", APP_JS)

    def test_no_inline_style_in_changed_files(self):
        for rel in ("pc/ui/ui_pages.py", "pc/ui/ui_static.py",
                    "pc/ui/ui_app.py"):
            with self.subTest(path=rel):
                text = (REPO_ROOT / rel).read_text(encoding="utf-8")
                self.assertNotIn('style="', text)


if __name__ == "__main__":
    unittest.main()
