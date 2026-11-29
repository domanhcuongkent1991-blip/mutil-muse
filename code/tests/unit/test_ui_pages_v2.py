#!/usr/bin/env python3
"""Test V2 cho tầng hiển thị UI: tab, thẻ 2 tầng, dải số, thanh lọc,
tab cảnh báo, trang chi tiết giàu hơn. unittest, stdlib-only."""

import time
import unittest
from datetime import datetime, timezone

from pc.ui import ui_pages


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _transfer(current_step, from_id="muse-chinh", to_id="muse-phu",
              step8_done=False):
    """Bản ghi luồng tối thiểu đủ cho predicate tạm ẩn (B6)."""
    now = time.time()
    steps = {str(n): {"status": "done", "at": _iso(now - 60), "note": ""}
             for n in range(current_step)}
    steps[str(current_step)] = {"status": "current", "at": None, "note": ""}
    if step8_done:
        steps["8"] = {"status": "done", "at": _iso(now - 30), "note": ""}
    return {"transfer_id": "tr-bot-a-%d-x7k2" % int(now),
            "bot_id": "bot-a", "from_account_id": from_id,
            "from_label_at_start": from_id, "to_account_id": to_id,
            "status": "active", "revision": 3,
            "current_step": current_step,
            "created_at": _iso(now - 3600),
            "last_progress_at": _iso(now - 60),
            "expires_at": _iso(now + 3600), "steps": steps}


def _summary(**overrides):
    summary = {
        "bot_id": "bot-a",
        "display_name": "Bot A <b>",
        "platform": "zalo",
        "enabled": True,
        "paused": False,
        "unit_state": "active",
        "last_poll_ok": True,
        "last_poll_at": None,
        "state_age_seconds": 60,
        "stale": False,
        "token_state": "ok",
        "flag_401": False,
        "flag_429": False,
        "consec_err": 0,
        "last_error_class": None,
        "latest_seq": 2,
        "fetched_seq": 2,
        "backlog_estimate": 0,
        "last_message": {"preview": "xin chào", "ts": 0,
                         "chat_title": "Nhóm 1"},
        "sync": {"mode": "g3b", "line": "Đồng bộ tốt"},
        "has_allowlist": True,
        "awaiting_muse_sync": False,
        "allowed_chat_count": 3,
        "today_in": 5,
        "week_in": 20,
        "week_sent": 15,
        "week_dead": 1,
        "quota": {"used": 1240, "limit": 3000, "pct": 41, "warn": False},
        "alerts": [],
    }
    summary.update(overrides)
    return summary


class TestTabsNav(unittest.TestCase):
    def test_four_tabs_and_active(self):
        html = ui_pages.tabs_nav_html("telegram", 0)
        self.assertIn('href="/?tab=all"', html)
        self.assertIn('href="/?tab=zalo"', html)
        self.assertIn('href="/?tab=telegram"', html)
        self.assertIn('href="/?tab=alerts"', html)
        self.assertIn('class="tab active" data-tab="telegram"', html)
        self.assertNotIn("badge", html)

    def test_alert_badge_only_when_open_alerts(self):
        html = ui_pages.tabs_nav_html("all", 2)
        self.assertIn('<span class="badge">2</span>', html)
        self.assertIn('class="tab active" data-tab="all"', html)


class TestStatsStrip(unittest.TestCase):
    def test_five_boxes_and_thousands_separator(self):
        html = ui_pages.stats_strip_html(
            {"today_in": 1240, "week_in": 7, "sent": 3, "backlog": 0,
             "dead": 1})
        self.assertIn("1.240", html)
        self.assertIn("Tin đến hôm nay", html)
        self.assertIn("Trả lời đã gửi", html)
        self.assertIn("Thư chết", html)

    def test_platform_class(self):
        html = ui_pages.stats_strip_html(
            {"today_in": 0, "week_in": 0, "sent": 0, "backlog": 0,
             "dead": 0}, platform="telegram")
        self.assertIn('class="stats telegram"', html)


class TestBotCard(unittest.TestCase):
    def test_full_card_shows_all_three_groups(self):
        html = ui_pages.bot_card_html(_summary(), "tok")
        self.assertIn('data-platform="zalo"', html)
        self.assertIn('<span class="plat zalo">ZALO</span>', html)
        self.assertIn("Bot A &lt;b&gt;", html)
        self.assertIn("Hôm nay: 5 tin đến · 3 chat được phép", html)
        self.assertIn("Quota ước tính: 1.240 / 3.000 (41%)", html)
        self.assertIn("Tin gần nhất: xin chào", html)
        self.assertIn("Lấy tin lần cuối: 1 phút trước", html)
        self.assertIn("Tồn ước lượng: 0", html)
        self.assertIn("<details>", html)
        self.assertIn("7 ngày: 20 tin đến", html)
        self.assertNotIn("Xem trong tab", html)

    def test_quota_warn_chip(self):
        summary = _summary(quota={"used": 2480, "limit": 3000, "pct": 82,
                                  "warn": True})
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertIn("Sắp hết", html)

    def test_no_quota_line_for_telegram(self):
        summary = _summary(platform="telegram", quota=None)
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertNotIn("Quota ước tính", html)
        self.assertIn('<span class="plat telegram">TELEGRAM</span>', html)

    def test_compact_card_has_link_and_no_details(self):
        html = ui_pages.bot_card_html(_summary(), "tok", compact=True)
        self.assertNotIn("<details>", html)
        self.assertIn('href="/?tab=zalo"', html)
        self.assertIn("Xem trong tab Zalo", html)

    def test_g3a_card_hides_reply_counts(self):
        summary = _summary(sync={"mode": "g3a", "line": "Chưa đồng bộ"})
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertIn("7 ngày: 20 tin đến", html)
        self.assertNotIn("trả lời đã gửi", html)

    def test_enable_lock_note_kept(self):
        summary = _summary(enabled=False, has_allowlist=False)
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertIn("Chưa bật được", html)
        self.assertIn("disabled", html)

    def test_dual_fetch_chip_hidden_during_transfer_step4(self):
        # N1 (§13 #8, R4): luồng ở mốc ≥4, chỉ 2 nhãn from/to hoạt
        # động -> chip dual-fetch không hiện trên thẻ; chip khác vẫn
        # hiện; tóm tắt vẫn giữ cảnh báo (chỉ ẩn hiển thị).
        summary = _summary(
            alerts=[{"key": "dual-fetch", "level": "red",
                     "text": "Có thể 2 tài khoản đang cùng lấy tin"},
                    {"key": "stale", "level": "yellow",
                     "text": "Tin tồn ước lượng cao"}],
            transfer=_transfer(4),
            dual_fetch_labels=["muse-chinh", "muse-phu"])
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertNotIn("Có thể 2 tài khoản đang cùng lấy tin", html)
        self.assertIn("Tin tồn ước lượng cao", html)
        self.assertEqual(len(summary["alerts"]), 2)

    def test_dual_fetch_chip_shown_before_step4(self):
        summary = _summary(
            alerts=[{"key": "dual-fetch", "level": "red",
                     "text": "Có thể 2 tài khoản đang cùng lấy tin"}],
            transfer=_transfer(3),
            dual_fetch_labels=["muse-chinh", "muse-phu"])
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertIn("Có thể 2 tài khoản đang cùng lấy tin", html)

    def test_dual_fetch_chip_shown_with_third_label(self):
        # Nhãn thứ 3 hoạt động trong lúc chuyển -> cảnh báo vẫn nổ.
        summary = _summary(
            alerts=[{"key": "dual-fetch", "level": "red",
                     "text": "Có thể 2 tài khoản đang cùng lấy tin"}],
            transfer=_transfer(5),
            dual_fetch_labels=["muse-chinh", "muse-phu", "nhan-la"])
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertIn("Có thể 2 tài khoản đang cùng lấy tin", html)

    def test_dual_fetch_chip_shown_after_step8_done(self):
        summary = _summary(
            alerts=[{"key": "dual-fetch", "level": "red",
                     "text": "Có thể 2 tài khoản đang cùng lấy tin"}],
            transfer=_transfer(9, step8_done=True),
            dual_fetch_labels=["muse-chinh", "muse-phu"])
        html = ui_pages.bot_card_html(summary, "tok")
        self.assertIn("Có thể 2 tài khoản đang cùng lấy tin", html)


class TestActivityFilterBar(unittest.TestCase):
    def test_chips_filters_and_hint(self):
        html = ui_pages.activity_filter_bar_html(
            "all", [("bot-a", "Bot A")], "bot-a", "attention", "tìm gì")
        self.assertIn("Cần chú ý", html)
        self.assertIn('class="chipbtn active"', html)
        self.assertIn('<option value="bot-a" selected>Bot A</option>', html)
        self.assertIn('value="tìm gì"', html)
        self.assertIn("chỉ lọc trong danh sách đang hiện", html)
        self.assertIn('name="tab" value="all"', html)


class TestAlertsFragment(unittest.TestCase):
    def _filters(self, **overrides):
        filters = {"view": "open", "bot": "", "platform": ""}
        filters.update(overrides)
        return filters

    def test_open_view_has_ack_form_and_severity(self):
        alerts = [{"bot_id": "bot-a", "display_name": "Bot A",
                   "platform": "zalo", "key": "dead", "level": "red",
                   "text": "Bot chết", "since": 1793000000}]
        html = ui_pages.alerts_fragment_html(
            alerts, [], {"bot-a": "Bot A"}, {"bot-a": "zalo"}, "tok",
            self._filters())
        self.assertIn("Nghiêm trọng", html)
        self.assertIn("Bot chết", html)
        self.assertIn('action="/alerts/ack"', html)
        self.assertIn('name="bot_id" value="bot-a"', html)
        self.assertIn('name="key" value="dead"', html)
        self.assertIn("Đã xem / Xác nhận", html)

    def test_open_view_empty_state(self):
        html = ui_pages.alerts_fragment_html(
            [], [], {"bot-a": "Bot A"}, {"bot-a": "zalo"}, "tok",
            self._filters())
        self.assertIn("Không có cảnh báo nào đang mở", html)

    def test_history_view_chips(self):
        events = [
            {"ts": 1793000100, "kind": "raised", "bot_id": "bot-a",
             "key": "stale", "text": "Chậm", "level": "yellow"},
            {"ts": 1793000060, "kind": "cleared", "bot_id": "bot-a",
             "key": "stale", "text": "Chậm", "level": ""},
            {"ts": 1793000030, "kind": "acked", "bot_id": "bot-a",
             "key": "dead", "text": "Chết", "level": ""},
        ]
        html = ui_pages.alerts_fragment_html(
            [], events, {"bot-a": "Bot A"}, {"bot-a": "zalo"}, "tok",
            self._filters(view="history"))
        self.assertIn("Cảnh báo", html)
        self.assertIn("Thông tin", html)
        self.assertIn("Đã hết cảnh báo: Chậm", html)
        self.assertIn("Đã xác nhận: Chết", html)
        self.assertNotIn("/alerts/ack", html)

    def test_history_view_empty_state(self):
        html = ui_pages.alerts_fragment_html(
            [], [], {"bot-a": "Bot A"}, {"bot-a": "zalo"}, "tok",
            self._filters(view="history"))
        self.assertIn("Chưa có sự kiện cảnh báo nào trong 30 ngày", html)


class TestDetailPage(unittest.TestCase):
    def _render(self, sync_mode="g3b", **kwargs):
        summary = _summary(sync={"mode": sync_mode, "line": "Đồng bộ tốt"})
        params = {
            "daily": [{"label": "15/11", "incoming": 2, "sent": 1,
                       "dead": 0}],
            "alert_events": [],
            "poll_samples": [{"ts": 1793000000, "status": "ok",
                              "age_seconds": 30}],
            "chats": [{"chat_id": "chat-secret-1", "title": "Nhóm 1",
                       "key": "abcdef0123456789"}],
        }
        params.update(kwargs)
        return ui_pages.bot_detail_page_html(
            summary, "<div>LICH-SU</div>", 1, 1, 1,
            summary["sync"], {"platform": "zalo", "display_name": "Bot A"},
            {"allowed_chats": ["chat1"], "owner_sender_ids": ["o1"]},
            "<pre>LOG</pre>", "tok", chat_filter="", status_filter="",
            **params)

    def test_new_sections_present(self):
        html = self._render()
        self.assertIn("Thống kê theo ngày", html)
        self.assertIn("Trả lời đã gửi", html)
        self.assertIn("Lịch sử cảnh báo", html)
        self.assertIn('class="dot ok"', html)
        self.assertIn("giao diện đang mở", html)
        self.assertIn("Đồng bộ trả lời", html)

    def test_g3a_daily_table_has_no_reply_columns(self):
        html = self._render(sync_mode="g3a")
        self.assertIn("Thống kê theo ngày", html)
        self.assertNotIn("Trả lời đã gửi", html)
        self.assertNotIn("Thư chết", html)

    def test_chat_filter_uses_opaque_key_not_raw_id(self):
        html = self._render()
        self.assertIn('value="abcdef0123456789"', html)
        self.assertNotIn("chat-secret-1", html)

    def test_g3a_status_filter_has_no_reply_options(self):
        html = self._render(sync_mode="g3a")
        self.assertIn("Mới nhận", html)
        self.assertNotIn('value="sent"', html)
        self.assertNotIn('value="dead"', html)

    def test_pager_and_fragment_preserve_filters(self):
        summary = _summary()
        html = ui_pages.bot_detail_page_html(
            summary, "", 120, 2, 3, summary["sync"], {}, {},
            "", "tok", chat_filter="abcdef0123456789",
            status_filter="sent", daily=[], alert_events=[],
            poll_samples=[], chats=[])
        self.assertIn("page=1&amp;chat=abcdef0123456789", html)
        self.assertIn("status=sent", html)
        self.assertIn("/fragments/history?bot=bot-a&amp;page=2", html)
        self.assertIn("chat=abcdef0123456789", html)


class TestDashboardPage(unittest.TestCase):
    def test_fragment_url_and_tabs_body_class(self):
        html = ui_pages.dashboard_page_html(
            "<div>FRAG</div>", "tok",
            fragment_url="/fragments/dashboard?tab=zalo")
        self.assertIn('data-fragment-url="/fragments/dashboard?tab=zalo"',
                      html)
        self.assertIn('<body class="has-tabs">', html)


if __name__ == "__main__":
    unittest.main()
