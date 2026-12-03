#!/usr/bin/env python3
"""Test GĐ5+GĐ6 giao diện toàn bộ 03/12/2026 — Kho file, chi tiết
bot, đăng nhập + rà soát cuối toàn hệ.

Phạm vi: Kho file desktop giữ bảng đủ cột (kể cả Vị trí lưu) và
xóa từng/hàng loạt, mobile chuyển từng hàng thành thẻ qua
data-label; chi tiết bot theo hệ thẻ MuseHub giữ mọi form/route;
đăng nhập theo hệ mới giữ form POST /login + login_csrf; CSP
nghiêm (style="/handler inline = 0 trong HTML render), tương phản
mọi preset màu nhấn x 2 theme + kính trên nền preset có scrim,
cấu trúc mobile 390px không tràn, hợp đồng chat GĐ0 nguyên vẹn.

unittest, stdlib-only. Mật khẩu/token trong test là mẫu giả rõ ràng.
"""

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS, APP_JS  # noqa: E402


def _luminance(hex_color):
    value = hex_color.lstrip("#")
    parts = [int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]

    def channel(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    l1, l2 = _luminance(fg), _luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _blend(fg_hex, alpha, bg_hex):
    """Pha màu fg (alpha) trên nền bg đặc, trả hex kết quả."""
    def parts(h):
        v = h.lstrip("#")
        return [int(v[i:i + 2], 16) for i in (0, 2, 4)]

    fg, bg = parts(fg_hex), parts(bg_hex)
    out = [round(f * alpha + b * (1 - alpha)) for f, b in zip(fg, bg)]
    return "#%02x%02x%02x" % tuple(out)


def _files():
    return [
        {"file_id": "f-aaaaaaaaaaaa", "file_name": "bao-cao.pdf",
         "file_size": 2048, "uploaded_by": "muse-chinh",
         "uploaded_at": "2026-12-03T10:00:00+07:00", "room": "chung",
         "store_dir": "/data/kho-rieng", "store_is_default": False,
         "deleted": False, "open_task_id": None},
        {"file_id": "f-bbbbbbbbbbbb", "file_name": "anh.png",
         "file_size": 512, "uploaded_by": "owner",
         "uploaded_at": "2026-12-02T09:00:00+07:00",
         "room": "dm:muse-chinh", "store_dir": "center/files",
         "store_is_default": True, "deleted": False,
         "open_task_id": "t-123"},
        {"file_id": "f-cccccccccccc", "file_name": "cu.txt",
         "file_size": 10, "uploaded_by": "muse-chinh",
         "uploaded_at": "2026-12-01T08:00:00+07:00", "room": "chung",
         "store_dir": "", "store_is_default": True,
         "deleted": True, "open_task_id": None},
    ]


def _summary(**overrides):
    summary = {
        "bot_id": "bot-a", "display_name": "Bot A",
        "platform": "zalo", "enabled": True, "paused": False,
        "unit_state": "active", "last_poll_ok": True,
        "last_poll_at": None, "state_age_seconds": 60,
        "stale": False, "token_state": "ok", "flag_401": False,
        "flag_429": False, "consec_err": 0, "last_error_class": None,
        "latest_seq": 2, "fetched_seq": 2, "backlog_estimate": 0,
        "last_message": {"preview": "xin chào", "ts": 0,
                         "chat_title": "Nhóm 1"},
        "sync": {"mode": "g3b", "line": "Đồng bộ tốt"},
        "has_allowlist": True, "awaiting_muse_sync": False,
        "allowed_chat_count": 3, "today_in": 5, "week_in": 20,
        "week_sent": 15, "week_dead": 1,
        "quota": {"used": 1240, "limit": 3000, "pct": 41,
                  "warn": False},
        "alerts": [], "owner_account": "muse-chinh",
        "owner_display_name": "Muse chính",
    }
    summary.update(overrides)
    return summary


def _detail_html(**kwargs):
    summary = _summary()
    params = {
        "daily": [{"label": "03/12", "incoming": 2, "sent": 1,
                   "dead": 0}],
        "alert_events": [],
        "poll_samples": [{"ts": 1793000000, "status": "ok",
                          "age_seconds": 30}],
        "chats": [{"chat_id": "chat-secret-1", "title": "Nhóm 1",
                   "key": "abcdef0123456789"}],
        "dead_letters": ([], 0, 1, 1),
    }
    params.update(kwargs)
    return ui_pages.bot_detail_page_html(
        summary, "<div>LICH-SU</div>", 1, 1, 1, summary["sync"],
        {"platform": "zalo", "display_name": "Bot A"},
        {"allowed_chats": ["chat1"], "owner_sender_ids": ["o1"]},
        "<pre>LOG</pre>", "tok", chat_filter="", status_filter="",
        **params)


class TestFilesPageGd5(unittest.TestCase):
    def _html(self):
        return ui_pages.center_files_page_html(
            _files(), "tok", {"muse-chinh": "Muse chính"},
            current_store_dir="/data/kho-rieng")

    def test_desktop_table_keeps_all_columns_and_store(self):
        html = self._html()
        self.assertIn('class="gd5-page gd5-files-page"', html)
        for column in ("Tên file", "Dung lượng", "Người gửi",
                       "Ngày gửi", "Phòng", "Vị trí lưu",
                       "Trạng thái"):
            self.assertIn(column, html)
        # Duong dan chen diem ngat sau dau gach (sua 22:42).
        self.assertIn("Tùy chọn — /<wbr>data/<wbr>kho-rieng", html)
        self.assertIn(
            "Thư mục lưu hiện tại: /<wbr>data/<wbr>kho-rieng", html)
        for cls in ("file-sender", "file-size", "file-date",
                    "file-room", "file-store", "file-state"):
            self.assertIn('class="%s"' % cls, html, cls)
        self.assertIn("Đang gắn việc đang mở", html)
        self.assertIn("Đã xóa", html)

    def test_delete_single_and_bulk_preserved(self):
        html = self._html()
        self.assertIn('action="/center/files/delete"', html)
        self.assertIn('name="csrf_token"', html)
        self.assertIn('name="delete_one" value="f-aaaaaaaaaaaa"',
                      html)
        self.assertIn('name="file_ids" value="f-aaaaaaaaaaaa"', html)
        self.assertIn('name="confirm" value="1"', html)
        self.assertIn("Xóa các file đã chọn", html)
        # File đã xóa: không checkbox, không nút xóa, không link tải.
        self.assertNotIn('value="f-cccccccccccc"', html)
        self.assertNotIn('href="/center/files/f-cccccccccccc"', html)
        self.assertIn('href="/center/files/f-aaaaaaaaaaaa"', html)

    def test_mobile_card_labels_and_filter_kept(self):
        html = self._html()
        for label in ("Tên file", "Dung lượng", "Người gửi",
                      "Ngày gửi", "Phòng", "Vị trí lưu", "Trạng thái"):
            self.assertIn('data-label="%s"' % label, html)
        self.assertIn('id="files-q"', html)
        self.assertIn('id="files-uploader"', html)
        self.assertIn('aria-label="Chọn file bao-cao.pdf"', html)
        self.assertNotIn('style="', html)


class TestBotDetailGd5(unittest.TestCase):
    def test_hero_card_and_scope(self):
        html = _detail_html()
        self.assertIn('class="gd5-page gd5-bot-detail"', html)
        self.assertIn('class="bot-detail-hero"', html)
        self.assertIn("Bot A", html)
        self.assertIn("ĐANG NGHE", html)
        self.assertIn("bot-a", html)
        self.assertNotIn('style="', html)

    def test_all_forms_and_routes_preserved(self):
        html = _detail_html()
        self.assertIn('action="/bots/bot-a/control"', html)
        self.assertIn('name="action" value="disable"', html)
        self.assertIn('name="action" value="pause"', html)
        self.assertIn('name="action" value="restart"', html)
        self.assertIn('href="/bots/bot-a/edit"', html)
        self.assertIn('href="/bots/bot-a/replace-token"', html)
        self.assertIn('href="/bots/bot-a/transfer"', html)
        self.assertIn('href="/accounts#muse-chinh"', html)
        self.assertIn("/fragments/history?bot=bot-a", html)
        self.assertIn("/fragments/log?bot=bot-a", html)
        self.assertIn("Thư chết", html)
        self.assertIn("Đồng bộ trả lời", html)
        self.assertIn('name="csrf_token"', html)


class TestLoginGd6(unittest.TestCase):
    def test_login_card_keeps_form_and_csrf(self):
        html = ui_pages.login_page_html(
            error="Mật khẩu chưa đúng.", login_csrf="tok-abc")
        self.assertIn('class="gd6-login"', html)
        self.assertIn('class="login-card"', html)
        self.assertIn('<form method="post" action="/login">', html)
        self.assertIn('name="login_csrf" value="tok-abc"', html)
        self.assertIn('id="password" name="password"', html)
        self.assertIn('autocomplete="current-password"', html)
        self.assertIn("Mật khẩu chưa đúng.", html)
        self.assertIn("Quá 5 lần sai trong 15 phút", html)
        self.assertNotIn('style="', html)
        # Không topbar/thanh bên trên trang đăng nhập.
        self.assertNotIn('class="topbar"', html)


class TestFinalSweepGd6(unittest.TestCase):
    def test_csp_no_inline_style_or_handlers_in_renders(self):
        pages = [
            ui_pages.center_files_page_html(
                _files(), "tok", {"muse-chinh": "Muse chính"}),
            _detail_html(),
            ui_pages.login_page_html(login_csrf="tok"),
        ]
        for html in pages:
            self.assertNotIn('style="', html)
            for handler in ("onclick=", "onchange=", "onsubmit=",
                            "oninput=", "onload="):
                self.assertNotIn(handler, html)

    def test_csp_source_scan(self):
        for name in ("ui_pages.py", "ui_app.py"):
            source = (REPO_ROOT / "pc" / "ui" / name).read_text(
                encoding="utf-8")
            self.assertNotIn('style="', source, name)
        static = (REPO_ROOT / "pc" / "ui" / "ui_static.py").read_text(
            encoding="utf-8")
        self.assertNotIn('style="', static)
        # 1 hit onclick= duy nhất nằm trong docstring, không phải
        # handler thật (mốc nền GĐ0).
        self.assertEqual(static.count("onclick="), 1)

    def test_contrast_all_accent_presets_both_themes(self):
        light_bgs = ["#ffffff", "#faf9f6", "#f2f0eb", "#ede7f6",
                     "#e3e3e2"]
        dark_bgs = ["#0d1530", "#111a38", "#04060f", "#2a2140",
                    "#1b2740"]
        light_accents = ["#714cb6", "#1d4ed8", "#115e59", "#be185d"]
        dark_accents = ["#38bdf8", "#60a5fa", "#2dd4bf", "#f472b6"]
        for accent in light_accents:
            for bg in light_bgs:
                self.assertGreaterEqual(
                    _contrast(accent, bg), 4.5, (accent, bg))
            self.assertGreaterEqual(
                _contrast("#ffffff", accent), 4.5, accent)
        for accent in dark_accents:
            for bg in dark_bgs:
                self.assertGreaterEqual(
                    _contrast(accent, bg), 4.5, (accent, bg))
            self.assertGreaterEqual(
                _contrast("#0b1220", accent), 4.5, accent)

    def test_contrast_glass_over_bg_presets_with_scrim(self):
        # Nền ảnh cực trị + scrim 60% + kính từng nấc: chữ phụ và
        # chữ chính phải đạt >= 4,5:1 ở cả 2 theme (mục 3.2 nghiên
        # cứu bổ sung).
        for alpha in (1.0, 0.94, 0.88):
            light_eff = _blend("#ffffff", alpha,
                               _blend("#ffffff", 0.6, "#000000"))
            dark_eff = _blend("#0d1530", alpha,
                              _blend("#000000", 0.6, "#ffffff"))
            self.assertGreaterEqual(
                _contrast("#5f6368", light_eff), 4.5, alpha)
            self.assertGreaterEqual(
                _contrast("#292827", light_eff), 4.5, alpha)
            self.assertGreaterEqual(
                _contrast("#7f93c4", dark_eff), 4.5, alpha)
            self.assertGreaterEqual(
                _contrast("#dbe7ff", dark_eff), 4.5, alpha)

    def test_mobile_390_structure(self):
        # Cấu trúc CSS: bảng -> thẻ ở <=720px, không bề rộng cố định
        # vượt 390px trong khối GĐ5/GĐ6, vùng bấm >= 44px.
        block = APP_CSS.split("GD5+GD6")[1].split(
            "Dải sức khỏe")[0]
        self.assertIn("@media (max-width: 720px)", block)
        self.assertIn("attr(data-label)", block)
        self.assertIn("min-width: 0", block)
        self.assertIn("overflow-wrap: anywhere", block)
        self.assertIn("min-height: 44px", block)
        self.assertIn("max-width: 440px", block)
        for match in re.finditer(r"(?<!max-)(?<!min-)width:\s*(\d+)px",
                                 block):
            self.assertLessEqual(int(match.group(1)), 390, match.group(0))

    def test_chat_contract_gd0_intact(self):
        pages_source = (REPO_ROOT / "pc" / "ui" /
                        "ui_pages.py").read_text(encoding="utf-8")
        for chat_id in ("center-chat-box", "center-hoi-body",
                        "center-hoi-file", "center-new-pill",
                        "center-scroll-bottom", "center-sender-filter",
                        "center-typing-line"):
            self.assertIn(chat_id, pages_source)
            self.assertIn(chat_id, APP_JS)
        for attr in ("data-fragment-url", "data-from-account",
                     "data-room", "data-seq", "data-color"):
            self.assertIn(attr, pages_source)


if __name__ == "__main__":
    unittest.main()
