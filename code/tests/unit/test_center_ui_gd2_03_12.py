#!/usr/bin/env python3
"""Test GĐ2 giao diện toàn bộ 03/12/2026 — hệ thẻ MuseHub cho
trang Tất cả/Zalo/Telegram/Cảnh báo.

Phạm vi: thẻ bot + avatar chữ cái + chấm trạng thái, dải thống kê,
hoạt động gần đây, thẻ cảnh báo theo mức độ; giữ nguyên dữ liệu/
route/form POST, tín hiệu mức độ không làm mềm, CSP nghiêm, token
GĐ1 (accent/radius/density/glass) áp được, vùng bấm >= 40px.

unittest, stdlib-only.
"""

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui.ui_static import APP_CSS  # noqa: E402


def _summary(**overrides):
    summary = {
        "bot_id": "bot-a",
        "display_name": "Bot A",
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
        "owner_account": "muse-chinh",
        "owner_display_name": "Muse chính",
    }
    summary.update(overrides)
    return summary


def _stats():
    return {"today_in": 5, "week_in": 20, "sent": 15, "backlog": 2,
            "dead": 1}


def _feed_item(**overrides):
    item = {"ts": 1793000000, "bot_id": "bot-a", "platform": "zalo",
            "chat_id": "chat-1", "chat_title": "Nhóm 1", "kind": "in",
            "status": "Mới nhận", "text": "xin chào", "age_label": "",
            "attention": False}
    item.update(overrides)
    return item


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


class TestBotCardGd2(unittest.TestCase):
    def test_avatar_initial_and_status_dot_ok(self):
        html = ui_pages.bot_card_html(_summary(), "tok")
        self.assertIn('class="card-head"', html)
        self.assertIn('class="avatar avatar--zalo"', html)
        self.assertIn('aria-hidden="true">B', html)
        self.assertIn("avatar-dot--ok", html)
        self.assertIn('<span class="plat zalo">ZALO</span>', html)
        self.assertIn("ĐANG NGHE", html)
        self.assertIn("chip-dot", html)

    def test_account_avatar_small(self):
        html = ui_pages.bot_card_html(_summary(), "tok")
        self.assertIn("avatar avatar--small avatar--plain", html)
        self.assertIn("Tài khoản: Muse chính", html)

    def test_no_account_no_avatar_line(self):
        html = ui_pages.bot_card_html(
            _summary(owner_account=None, owner_display_name=None), "tok")
        self.assertIn("Chưa gắn tài khoản", html)
        self.assertNotIn("account-line", html)

    def test_status_dot_mapping(self):
        cases = [
            ({"paused": True}, "avatar-dot--stale"),
            ({"enabled": False}, "avatar-dot--off"),
            ({"flag_401": True}, "avatar-dot--dead"),
            ({"stale": True}, "avatar-dot--dead"),
            ({"flag_429": True}, "avatar-dot--stale"),
        ]
        for overrides, expected in cases:
            html = ui_pages.bot_card_html(_summary(**overrides), "tok")
            self.assertIn(expected, html, overrides)

    def test_initial_fallback(self):
        self.assertEqual(ui_pages._initial("  bot"), "B")
        self.assertEqual(ui_pages._initial("<b>"), "B")
        self.assertEqual(ui_pages._initial(""), "?")
        self.assertEqual(ui_pages._initial(None), "?")

    def test_control_form_preserved(self):
        html = ui_pages.bot_card_html(_summary(), "tok")
        self.assertIn('action="/bots/bot-a/control"', html)
        self.assertIn('name="csrf_token" value="tok"', html)
        self.assertIn('href="/bots/bot-a"', html)
        self.assertNotIn('style="', html)
        self.assertIsNone(re.search(r"\son(click|submit|change)=", html))


class TestOverviewAndPlatformGd2(unittest.TestCase):
    def test_overview_structure(self):
        html = ui_pages.overview_fragment_html(
            [_summary()], [_feed_item(attention=True)], 0,
            {"up": True, "ip": "100.64.0.5"}, "tok", _stats(),
            {"bot-a": "Bot A"}, {"bot": "", "dir": "all", "q": ""})
        self.assertIn('class="gd2-page"', html)
        for key in ("today", "week", "sent", "backlog", "dead"):
            self.assertIn('data-stat="%s"' % key, html)
        self.assertIn('class="msg feed-row ', html)
        self.assertIn("Cần chú ý", html)
        self.assertIn('href="/?tab=zalo"', html)
        self.assertNotIn('style="', html)

    def test_platform_fragment_telegram_avatar(self):
        html = ui_pages.platform_fragment_html(
            "telegram",
            [_summary(platform="telegram", quota=None,
                      display_name="Tele Bot")],
            [], "tok", _stats(), {"bot-a": "Tele Bot"},
            {"bot": "", "dir": "all", "q": ""})
        self.assertIn('class="gd2-page"', html)
        self.assertIn('class="stats telegram"', html)
        self.assertIn("avatar--telegram", html)
        self.assertIn('aria-hidden="true">T', html)
        self.assertNotIn("Quota ước tính:", html)

    def test_stats_platform_class_kept(self):
        html = ui_pages.stats_strip_html(_stats(), platform="zalo")
        self.assertIn('class="stats zalo"', html)
        self.assertIn("Tin đến hôm nay", html)


class TestAlertsGd2(unittest.TestCase):
    def _filters(self, **overrides):
        filters = {"view": "open", "bot": "", "platform": ""}
        filters.update(overrides)
        return filters

    def test_open_alert_card_level_and_ack_preserved(self):
        alerts = [{"bot_id": "bot-a", "display_name": "Bot A",
                   "platform": "zalo", "key": "dead", "level": "red",
                   "text": "Bot chết", "since": 1793000000}]
        html = ui_pages.alerts_fragment_html(
            alerts, [], {"bot-a": "Bot A"}, {"bot-a": "zalo"}, "tok",
            self._filters())
        self.assertIn('class="gd2-page"', html)
        self.assertIn('data-level="red"', html)
        self.assertIn('class="alert-head"', html)
        self.assertIn("avatar--zalo", html)
        self.assertIn("Nghiêm trọng", html)
        self.assertIn('action="/alerts/ack"', html)
        self.assertIn('name="bot_id" value="bot-a"', html)
        self.assertIn('name="key" value="dead"', html)
        self.assertIn("Đã xem / Xác nhận", html)
        self.assertNotIn('style="', html)

    def test_history_alert_levels(self):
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
        self.assertIn('data-level="yellow"', html)
        self.assertIn('data-level="blue"', html)
        self.assertIn('data-level="gray"', html)
        self.assertNotIn("/alerts/ack", html)

    def test_center_stuck_alert_level(self):
        html = ui_pages.alerts_fragment_html(
            [], [], {}, {}, "tok", self._filters(),
            center_stuck=[{"room": "chung", "label": "Phòng chung",
                           "waiting_count": 2,
                           "oldest_wait_seconds": 600,
                           "level": "cần xem"}])
        self.assertIn("alert--center", html)
        self.assertIn('data-level="yellow"', html)
        self.assertIn("Chat tắc: phòng", html)

    def test_level_key_mapping(self):
        self.assertEqual(ui_pages._level_key("red"), "red")
        self.assertEqual(ui_pages._level_key("nghiêm trọng"), "red")
        self.assertEqual(ui_pages._level_key("thông tin"), "blue")
        self.assertEqual(ui_pages._level_key("la"), "yellow")
        self.assertEqual(ui_pages._level_key(None), "yellow")


class TestGd2Css(unittest.TestCase):
    def test_tokens_applied(self):
        self.assertIn(".gd2-page .node {", APP_CSS)
        self.assertIn("border-radius: var(--radius-lg)", APP_CSS)
        self.assertIn("padding: var(--pad-card)", APP_CSS)
        self.assertIn("box-shadow: var(--shadow-soft)", APP_CSS)
        self.assertIn("background: var(--glass-bg)", APP_CSS)
        self.assertIn("backdrop-filter: blur(var(--glass-blur))", APP_CSS)
        self.assertIn("background: var(--accent); border-color: "
                      "var(--accent);", APP_CSS)
        self.assertIn("color: var(--accent-ink)", APP_CSS)
        self.assertIn("font-size: var(--fs-meta)", APP_CSS)

    def test_severity_signal_not_softened(self):
        self.assertIn('.gd2-page .alert[data-level="red"] '
                      '{ border-left: 8px solid var(--red); }', APP_CSS)
        self.assertIn('.gd2-page .alert[data-level="yellow"] '
                      '{ border-left: 8px solid var(--yellow); }', APP_CSS)
        self.assertIn(".gd2-page .chip.red { border: 1px solid "
                      "var(--red); }", APP_CSS)
        # Vien loi 2px cua form giu nguyen (tin hieu muc do).
        self.assertIn("border: 2px solid var(--red)", APP_CSS)

    def test_avatar_contrast(self):
        self.assertGreaterEqual(_contrast("#ffffff", "#0068ff"), 4.5)
        self.assertGreaterEqual(_contrast("#0b1220", "#0097a7"), 4.5)
        # Avatar plain: chu phu tren nen phu ca 2 theme.
        self.assertGreaterEqual(_contrast("#714cb6", "#ede7f6"), 4.5)
        self.assertGreaterEqual(_contrast("#a5d8ff", "#12204a"), 4.5)
        self.assertIn(".avatar--zalo { background: var(--zalo); "
                      "color: #fff; }", APP_CSS)
        self.assertIn(".avatar--telegram { background: var(--telegram); "
                      "color: #0b1220; }", APP_CSS)

    def test_tap_targets_and_mobile_no_overflow(self):
        self.assertIn("min-height: 48px", APP_CSS)
        self.assertIn(".gd2-page .cardlink {\n  display: inline-flex; "
                      "align-items: center; min-height: 44px;", APP_CSS)
        self.assertIn(".gd2-page .filters select, .gd2-page .filters "
                      'input[type="search"] {\n    min-width: 0; '
                      "flex: 1 1 140px;", APP_CSS)
        self.assertIn("min-width: 0", APP_CSS)

    def test_solid_text_surfaces(self):
        self.assertIn(".gd2-page .card {\n  background: var(--surface2);",
                      APP_CSS)
        self.assertIn(".gd2-page .alert {\n  background: var(--surface2);",
                      APP_CSS)
        self.assertIn(".gd2-page .feed-row {", APP_CSS)
        self.assertIn("background: var(--surface2);", APP_CSS)


if __name__ == "__main__":
    unittest.main()
