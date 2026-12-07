#!/usr/bin/env python3
"""Test GĐ3 giao diện toàn bộ 03/12/2026 — trang Trung tâm + chi
tiết việc + diện mạo Chat theo hệ thẻ MuseHub.

Phạm vi: thẻ sức khỏe, danh sách việc dạng thẻ, form tạo việc
(giữ ô trưởng nhóm), trang chi tiết việc mẹ gom việc con; avatar
tròn chữ cái theo màu tài khoản, bong bóng tin ngắn tối đa 62%
desktop, tin dài thành thẻ báo cáo tối đa 860px + khối mono mã
băm + nút Sao chép + đọc toàn màn hình; đóng băng hợp đồng
DOM/JS chat GĐ0 (21 id + data-* + selector — 23 id tru 2 id
center-due-change/center-due-set da nghi huu theo P2-3), CSP nghiêm, token
GĐ1 áp được, vùng bấm >= 40px, tương phản bề mặt đặc >= 4,5:1.

unittest, stdlib-only.
"""

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS, APP_JS  # noqa: E402

NAMES = {"owner": "Chủ nhân", "muse-chinh": "Muse chính",
         "muse-phu": "Muse phụ"}
COLORS = {"owner": "#57534e", "muse-chinh": "#7c3aed",
          "muse-phu": "#16a34a"}
HASH = "a" * 64
NOW = 2000000000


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


def _task(**overrides):
    task = {"task_id": "t-1", "title": "Việc mẫu", "body": "Nội dung",
            "status": "dang-lam", "kind": "khac",
            "assigned_to": ["muse-chinh", "muse-phu"],
            "reported_by": ["muse-chinh"], "due_at": None,
            "seen_at": None, "history": []}
    task.update(overrides)
    return task


def _account_entry(**overrides):
    entry = {"account_id": "muse-chinh", "display_name": "Muse chính",
             "participating": True, "last_fetch_epoch": None,
             "open_count": 2, "overdue_count": 1, "secret_has": False,
             "secret_issued_epoch": None, "view_password_set": False,
             "viewed_at": None, "view_overdue": False,
             "center_removed": False}
    entry.update(overrides)
    return entry


def _long_body():
    return ("Báo cáo dài.\n\n- Mục một\n- Mục hai\n\n"
            "1. Bước một\n2. Bước hai\n\nMã: %s\n\n%s\n\n%s"
            % (HASH, HASH, "Nội dung chi tiết. " * 40))


class TestCenterCardsGd3(unittest.TestCase):
    def test_health_cards(self):
        html = ui_pages.center_overview_html(
            {"accounts": 4, "open_tasks": 3, "overdue_tasks": 1,
             "last_write_at": None})
        self.assertIn('class="stats center-health"', html)
        for key in ("accounts", "open", "overdue", "latest"):
            self.assertIn('data-stat="%s"' % key, html)
        self.assertIn("Tài khoản tham gia", html)
        self.assertIn("Việc quá hạn", html)
        self.assertNotIn('style="', html)

    def test_task_card_preserves_chips_and_avatars(self):
        html = ui_pages.center_task_row_html(_task(), NAMES, NOW)
        self.assertIn('class="msg task-card"', html)
        self.assertIn("1/2 đã báo xong", html)
        self.assertIn("chưa có hạn", html)
        self.assertIn(">Khác</span>", html)
        self.assertIn('href="/center/tasks/t-1"', html)
        self.assertIn("task-avatars", html)
        self.assertEqual(html.count("avatar avatar--small"), 2)
        self.assertIn("Chưa báo: Muse phụ", html)

    def test_task_card_overdue(self):
        html = ui_pages.center_task_row_html(
            _task(due_at="2026-01-01T00:00:00+07:00"), NAMES, NOW)
        self.assertIn("task-card--overdue", html)
        self.assertIn("Quá hạn", html)

    def test_fragment_wrapper_order_and_ids(self):
        html = ui_pages.center_fragment_html(
            [_task()], [_account_entry()],
            {"accounts": 1, "open_tasks": 1, "overdue_tasks": 0,
             "last_write_at": None},
            {"status": "", "account": "", "kind": "",
             "overdue": False, "q": ""},
            NAMES, NOW, chat_unread_total=3, chat_has_mention=True)
        self.assertIn('class="gd3-page"', html)
        self.assertIn('class="filters center-filters"', html)
        for element_id in ("center-status", "center-account",
                           "center-kind", "center-q"):
            self.assertIn('id="%s"' % element_id, html)
        self.assertIn("account-card", html)
        self.assertIn("Mở khung chat →", html)
        order = ["<h2>Việc", "<h2>Tài khoản", "Mở khung chat →"]
        positions = [html.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn('style="', html)


class TestCreateAndDetailGd3(unittest.TestCase):
    def test_create_form_leader_preserved(self):
        html = ui_pages.center_create_form_html(
            [("muse-chinh", "Muse chính"), ("muse-phu", "Muse phụ")],
            "tok", values={"leader_account": "muse-phu"})
        self.assertIn('class="gd3-form-card"', html)
        self.assertIn('class="center-create-form"', html)
        self.assertIn('action="/center/tasks"', html)
        for element_id in ("center-title", "center-body",
                           "center-kind", "center-due"):
            self.assertIn('id="%s"' % element_id, html)
        self.assertIn('name="leader_account" value=""', html)
        self.assertIn("Không chọn trưởng nhóm", html)
        self.assertIn('name="leader_account" value="muse-phu" checked',
                      html)
        self.assertIn('name="assigned_to" value="muse-chinh"', html)
        self.assertNotIn('style="', html)

    def test_detail_groups_children_and_people(self):
        child = _task(task_id="t-2", title="Việc con một",
                      assigned_to=["muse-phu"], reported_by=[])
        html = ui_pages.center_task_detail_html(
            _task(leader_account="muse-chinh",
                  due_at="2026-12-10T10:00:00+07:00",
                  history=[{"at": "2026-12-03T10:00:00+07:00",
                            "from_status": "moi",
                            "to_status": "dang-lam", "by": "owner"}]),
            [{"kind": "bao-cao", "from_account": "muse-chinh",
              "body": _long_body(),
              "created_at": "2026-12-03T10:00:00+07:00", "seq": 9}],
            NAMES, "tok",
            [("muse-chinh", "Muse chính"), ("muse-phu", "Muse phụ")],
            NOW, account_colors=COLORS, children=[child])
        self.assertIn('class="gd3-page gd3-task-detail"', html)
        self.assertIn("task-head-card", html)
        self.assertIn("Trưởng nhóm: Muse chính", html)
        self.assertIn("<h2>Việc con</h2>", html)
        self.assertIn('href="/center/tasks/t-2"', html)
        self.assertIn("Việc con một", html)
        self.assertIn("person-card", html)
        self.assertIn("history-card", html)
        # (P2-3, 07/12/2026) Form doi han duy nhat la "Sua viec":
        # o "Han xong" (center-edit-due), khong con form /due rieng.
        self.assertIn('id="center-edit-due"', html)
        self.assertNotIn("/center/tasks/t-1/due", html)
        self.assertNotIn("center-due-change", html)
        self.assertIn("center-chat-box--static", html)
        self.assertIn("msg--report", html)
        self.assertNotIn('style="', html)

    def test_detail_parent_link_and_no_due_form_at_da_bao_xong(self):
        # (P2-3, 07/12/2026) Viec da-bao-xong khong co form doi han
        # nao (ca /due lan "Sua viec"): doi han o trang thai nay
        # luon loi 409 task_closed nen khong hien form chet.
        html = ui_pages.center_task_detail_html(
            _task(parent_task_id="t-0", status="da-bao-xong"), [],
            NAMES, "tok", [], NOW)
        self.assertIn("Việc con của", html)
        self.assertIn('href="/center/tasks/t-0"', html)
        self.assertNotIn('id="center-due-set"', html)
        self.assertNotIn("/center/tasks/t-1/due", html)
        self.assertNotIn("Đổi hạn", html)
        self.assertNotIn("Sửa việc", html)
        self.assertIn('id="center-note-return"', html)


class TestChatBubblesGd3(unittest.TestCase):
    def test_short_bubble_avatar_and_contract(self):
        html = ui_pages.center_message_bubble_html(
            {"kind": "hoi", "from_account": "muse-phu",
             "body": "xin chào @muse-chinh",
             "created_at": "2026-12-03T10:00:00+07:00", "seq": 1,
             "mentions": ["muse-chinh"]},
            NAMES, None, COLORS)
        self.assertIn('class="msg msg--account"', html)
        self.assertIn('data-seq="1"', html)
        self.assertIn('data-from-account="muse-phu"', html)
        self.assertIn("msg-color-dot", html)
        self.assertIn('data-color="#16a34a"', html)
        self.assertIn("avatar--ink-dark", html)
        self.assertIn('<span class="msg-mention">@muse-chinh</span>',
                      html)
        self.assertIn('data-delete-message="1"', html)
        self.assertNotIn("msg--report", html)

    def test_owner_short_bubble_exact_class(self):
        html = ui_pages.center_message_bubble_html(
            {"kind": "hoi", "from_account": "owner", "body": "hỏi",
             "created_at": "2026-12-03T10:00:00+07:00", "seq": 2},
            NAMES, None, COLORS)
        self.assertIn('class="msg msg--owner"', html)
        self.assertIn('data-color="#57534e"', html)
        self.assertIn("avatar--ink-light", html)

    def test_long_detection(self):
        self.assertFalse(ui_pages._is_long_message("ngắn"))
        self.assertTrue(ui_pages._is_long_message("x" * 601))
        self.assertTrue(ui_pages._is_long_message("a\n\nb\n\nc"))
        self.assertTrue(ui_pages._is_long_message(HASH))
        self.assertTrue(ui_pages._is_long_message("- a\n- b"))
        self.assertFalse(ui_pages._is_long_message("- a"))

    def test_report_card_hash_and_reading(self):
        html = ui_pages.center_message_bubble_html(
            {"kind": "bao-cao", "from_account": "muse-chinh",
             "body": _long_body(),
             "created_at": "2026-12-03T10:00:00+07:00", "seq": 3},
            NAMES, None, COLORS)
        self.assertIn("msg--report", html)
        self.assertIn('class="msg-body msg-body--report"', html)
        self.assertIn('<p class="report-p">Báo cáo dài.</p>', html)
        self.assertIn('<ul class="report-list">', html)
        self.assertIn("<li>Mục một</li>", html)
        self.assertIn('<ol class="report-list">', html)
        self.assertIn('class="hash-block"', html)
        self.assertIn('<code class="hash-value">%s</code>' % HASH, html)
        self.assertIn('data-copy="%s"' % HASH, html)
        self.assertIn("aaaaaaaa…aaaa", html)
        self.assertIn('title="%s"' % HASH, html)
        self.assertIn("report-read-btn", html)
        self.assertIn("Đọc toàn màn hình", html)
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=", html))

    def test_file_chip_preserved(self):
        html = ui_pages.center_message_bubble_html(
            {"kind": "bao-cao", "from_account": "muse-chinh",
             "body": "xong",
             "created_at": "2026-12-03T10:00:00+07:00", "seq": 4,
             "file": {"file_id": "f-1", "file_name": "a.pdf",
                      "file_size": 123}},
            NAMES, None, COLORS)
        self.assertIn("/center/files/f-1", html)
        self.assertIn("a.pdf", html)


class TestChatTabGd3(unittest.TestCase):
    def _tab_html(self):
        rooms = [
            {"room": "chung", "display_name": "Khung chung",
             "account_id": None},
            {"room": "dm:muse-chinh", "display_name": "Muse chính",
             "account_id": "muse-chinh"},
        ]
        messages = [{"kind": "hoi", "from_account": "owner",
                     "body": "hỏi",
                     "created_at": "2026-12-03T10:00:00+07:00",
                     "seq": 1}]
        return ui_pages.center_chat_tab_html(
            rooms, "chung", "Phòng đang mở: Khung chung", messages,
            NAMES, {}, 50, False, 1, 1, {"chung": 2}, {"chung"},
            set(), [], "tok", draft="nháp dở", archived=False,
            client_key="ck", recipients=[("muse-chinh", "Muse chính")],
            filter_senders=[("muse-chinh", "Muse chính"),
                            ("owner", "Chủ nhân")],
            account_colors=COLORS)

    def test_tab_contract_and_form(self):
        html = self._tab_html()
        self.assertIn("center-chat-section gd3-chat", html)
        for element_id in ("center-chat", "center-chat-box",
                           "center-hoi-body", "center-hoi-file",
                           "center-new-pill", "center-scroll-bottom",
                           "center-sender-filter",
                           "center-typing-line"):
            self.assertIn('id="%s"' % element_id, html, element_id)
        self.assertIn('data-room-badge="chung"', html)
        self.assertIn('data-room-mention="chung"', html)
        self.assertIn('class="center-chat-form"', html)
        self.assertIn("Gửi cho:", html)
        self.assertIn('name="to_account" value="muse-chinh"', html)
        self.assertNotIn("Enter gửi · Shift+Enter xuống dòng.", html)
        self.assertIn("nháp dở", html)
        self.assertNotIn("Đổi phòng sẽ mất file đã chọn", html)
        self.assertNotIn('style="', html)

    def test_all_21_contract_ids_in_source(self):
        # (P2-3, 07/12/2026) 23 id GĐ0 tru 2 id da nghi huu
        # (center-due-change/center-due-set theo form /due rieng)
        # = 21 id; o han duy nhat nay la center-edit-due (khong
        # nam trong hop dong GĐ0, kiem o test P2-3).
        source = (REPO_ROOT / "pc" / "ui" / "ui_pages.py").read_text(
            encoding="utf-8")
        for element_id in (
                "center-account", "center-body", "center-chat",
                "center-chat-box", "center-due",
                "center-hoi-body", "center-hoi-file",
                "center-kind", "center-new-pill", "center-note-reject",
                "center-note-return", "center-q",
                "center-scroll-bottom", "center-sender-filter",
                "center-status", "center-title", "center-typing-line",
                "chat-filter", "data-freshness", "stale-reload",
                "stale-warning"):
            self.assertIn(element_id, source, element_id)
        for selector in ('".msg-color-dot[data-color]"', '".msg[data-seq]"',
                         '"center-chat-box"', '"center-hoi-body"',
                         '"center-new-pill"', '"center-scroll-bottom"'):
            self.assertIn(selector, APP_JS, selector)


class TestGd3CssJs(unittest.TestCase):
    def test_bubble_and_report_widths(self):
        self.assertIn(".msg--owner, .msg--account { max-width: 85%;",
                      APP_CSS)
        self.assertIn(".msg--owner, .msg--account { max-width: 62%; }",
                      APP_CSS)
        self.assertIn(".msg--report {\n  max-width: 860px;", APP_CSS)
        # (Bo sung 03/12/2026) Gian dong qua token --lh-base
        # (mac dinh 1.55) de khoa line-height ap ca the bao cao.
        self.assertIn(
            "font-size: var(--fs-base); line-height: var(--lh-base);",
            APP_CSS)
        self.assertIn("--lh-base: 1.55", APP_CSS)
        self.assertIn("background: var(--msg-owner-bg)", APP_CSS)
        self.assertIn("background: var(--msg-account-bg)", APP_CSS)

    def test_tokens_and_solid_surfaces(self):
        self.assertIn(".task-card {", APP_CSS)
        self.assertIn("background: var(--surface2);", APP_CSS)
        self.assertIn("border-radius: var(--radius-lg)", APP_CSS)
        self.assertIn("padding: var(--pad-card)", APP_CSS)
        self.assertIn("box-shadow: var(--shadow-soft)", APP_CSS)
        self.assertIn("border-left: 4px solid var(--accent)", APP_CSS)
        self.assertIn("border-left: 8px solid var(--red)", APP_CSS)
        self.assertIn("background: var(--glass-bg)", APP_CSS)
        self.assertIn("backdrop-filter: blur(var(--glass-blur))", APP_CSS)
        self.assertIn(".msg--report {", APP_CSS)
        self.assertIn("background: var(--surface);", APP_CSS)

    def test_tap_targets_and_mobile(self):
        self.assertIn("min-height: 44px; min-width: 0;", APP_CSS)
        self.assertIn(".hash-copy { min-height: 44px;", APP_CSS)
        self.assertIn(".report-read-btn { min-height: 44px;", APP_CSS)
        self.assertIn(".task-title-link {", APP_CSS)
        self.assertIn("min-height: 44px;", APP_CSS)
        self.assertIn(".msg--report { max-width: 100%; }", APP_CSS)
        self.assertIn("min-width: 0; flex: 1 1 140px;", APP_CSS)

    def test_avatar_palette_contrast(self):
        for color in ("#57534e", "#7c3aed", "#16a34a", "#c2410c",
                      "#be185d", "#475569"):
            ink = "#0b1220" if ui_pages._avatar_ink_class(color) \
                == "avatar--ink-dark" else "#ffffff"
            self.assertGreaterEqual(_contrast(ink, color), 4.5, color)
        # Be mat dac cua the bao cao: chu chinh/phu ca 2 theme.
        self.assertGreaterEqual(_contrast("#292827", "#ffffff"), 4.5)
        self.assertGreaterEqual(_contrast("#5f6368", "#ffffff"), 4.5)
        self.assertGreaterEqual(_contrast("#dbe7ff", "#0d1530"), 4.5)
        self.assertGreaterEqual(_contrast("#7f93c4", "#0d1530"), 4.5)

    def test_js_copy_and_reading_in_app_js(self):
        self.assertIn('closest(".hash-copy")', APP_JS)
        self.assertIn('getAttribute("data-copy")', APP_JS)
        self.assertIn('closest(".report-read-btn")', APP_JS)
        self.assertIn("msg--reading", APP_JS)
        self.assertIn("paintColorDots", APP_JS)
        self.assertNotIn("onclick=", APP_JS)


if __name__ == "__main__":
    unittest.main()
