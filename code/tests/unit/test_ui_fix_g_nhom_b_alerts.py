#!/usr/bin/env python3
"""Test sua loi UI nhom B — L7 (gop canh bao "dong bo cham" thanh
1 banner chung) + L8 ("Ton N phut" -> ngay + gio tuyet doi).

unittest, stdlib-only. Moi gia tri secret trong test deu la mau gia
dang ro rang ("TEST-FAKE-..."), khong secret that, khong noi dung
tin that.
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pc.ui import ui_pages  # noqa: E402
from pc.ui import ui_store  # noqa: E402

SYNC_TEXT = "Đồng bộ trả lời chậm hơn 30 phút"


def _summary(bot_id="bot-a", platform="zalo", slow=False, **overrides):
    """Ban toi thieu du cho bot_card_html (theo test_ui_pages_v2)."""
    alerts = []
    if slow:
        alerts.append({
            "key": "sync", "level": "yellow",
            "text": SYNC_TEXT + " — đang hiện giao diện rút gọn",
        })
    summary = {
        "bot_id": bot_id,
        "display_name": "Bot %s" % bot_id,
        "platform": platform,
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
        "sync": {"mode": "g3b", "line": "Đồng bộ tốt",
                 "fallback": slow},
        "has_allowlist": True,
        "awaiting_muse_sync": False,
        "allowed_chat_count": 3,
        "today_in": 5,
        "week_in": 20,
        "week_sent": 15,
        "week_dead": 1,
        "quota": {"used": 1240, "limit": 3000, "pct": 41,
                  "warn": False},
        "alerts": alerts,
    }
    summary.update(overrides)
    return summary


def _five_slow_summaries():
    """5 bot nhu hien trang that (replies.jsonl cu, ca 5 deu cham)."""
    return [
        _summary("bot-%d" % n,
                 "zalo" if n % 2 else "telegram", slow=True)
        for n in range(1, 6)
    ]


class TestL7NoSyncChipOnBotCards(unittest.TestCase):
    def test_card_skips_sync_but_keeps_other_alerts(self):
        summary = _summary(slow=True)
        summary["alerts"].append({
            "key": "stale", "level": "yellow",
            "text": "Chưa lấy được tin mới hơn 5 phút",
        })
        html = ui_pages.bot_card_html(summary, "tok", compact=True)
        self.assertNotIn(SYNC_TEXT, html)
        self.assertIn("Chưa lấy được tin mới hơn 5 phút", html)

    def test_card_without_slow_sync_unchanged(self):
        html = ui_pages.bot_card_html(_summary(), "tok", compact=True)
        self.assertNotIn(SYNC_TEXT, html)
        self.assertIn("Bot bot-a", html)


class TestL7SingleSharedBanner(unittest.TestCase):
    def test_banner_counts_all_slow_bots(self):
        html = ui_pages.sync_slow_banner_html(_five_slow_summaries())
        self.assertIn(SYNC_TEXT, html)
        self.assertIn("5/5 bot", html)
        self.assertIn("chỉ tin đến, không hiện trả lời cũ như mới",
                      html)

    def test_banner_counts_only_slow_bots(self):
        summaries = [_summary("bot-1", slow=True),
                     _summary("bot-2", slow=False),
                     _summary("bot-3", slow=True)]
        html = ui_pages.sync_slow_banner_html(summaries)
        self.assertIn("2/3 bot", html)

    def test_banner_empty_when_none_slow(self):
        self.assertEqual(
            ui_pages.sync_slow_banner_html(
                [_summary("bot-1"), _summary("bot-2")]), "")

    def test_banner_empty_for_empty_list(self):
        self.assertEqual(ui_pages.sync_slow_banner_html([]), "")

    def test_banner_counts_from_alerts_even_without_fallback(self):
        # Phong truong hop summary chi co alerts (khong co sync dict).
        summary = _summary("bot-1", slow=True)
        summary["sync"] = {}
        html = ui_pages.sync_slow_banner_html([summary])
        self.assertIn("1/1 bot", html)

    def test_overview_has_exactly_one_banner_above_bot_cards(self):
        summaries = _five_slow_summaries()
        banner = ui_pages.sync_slow_banner_html(summaries)
        html = ui_pages.overview_fragment_html(
            summaries, [], 0, {"up": True, "ip": "100.64.0.1"},
            "tok", {"today_in": 0, "week_in": 0, "sent": 0,
                    "backlog": 0, "dead": 0},
            {s["bot_id"]: s["display_name"] for s in summaries},
            {"bot": "", "dir": "all", "q": ""},
            sync_banner=banner)
        self.assertEqual(html.count(SYNC_TEXT), 1)
        self.assertIn("5/5 bot", html)
        # Banner dung TRUOC tieu de <h2>Bot</h2> cua node bot-cards
        # (prefs=None nen node khong co <section data-node>), va
        # khong lap tren the bot.
        self.assertLess(html.index("5/5 bot"), html.index("<h2>Bot"))

    def test_platform_tab_has_exactly_one_banner(self):
        summaries = [_summary("bot-1", "zalo", slow=True),
                     _summary("bot-2", "zalo", slow=True)]
        banner = ui_pages.sync_slow_banner_html(summaries)
        html = ui_pages.platform_fragment_html(
            "zalo", summaries, [], "tok",
            {"today_in": 0, "week_in": 0, "sent": 0, "backlog": 0,
             "dead": 0},
            {s["bot_id"]: s["display_name"] for s in summaries},
            {"bot": "", "dir": "all", "q": ""},
            sync_banner=banner)
        self.assertEqual(html.count(SYNC_TEXT), 1)
        self.assertIn("2/2 bot", html)

    def test_no_banner_param_means_no_banner(self):
        # Goi truc tiep khong truyen sync_banner: khong tu sinh
        # banner (du lieu chi di qua _dashboard_fragment).
        summaries = _five_slow_summaries()
        html = ui_pages.overview_fragment_html(
            summaries, [], 0, {"up": True, "ip": "100.64.0.1"},
            "tok", {"today_in": 0, "week_in": 0, "sent": 0,
                    "backlog": 0, "dead": 0},
            {s["bot_id"]: s["display_name"] for s in summaries},
            {"bot": "", "dir": "all", "q": ""})
        self.assertNotIn(SYNC_TEXT, html)


class TestL7AlertsTabKeepsSyncWarning(unittest.TestCase):
    def test_alerts_tab_still_shows_sync_alert(self):
        alert = {
            "bot_id": "bot-1", "display_name": "Bot bot-1",
            "platform": "zalo", "key": "sync", "level": "yellow",
            "text": SYNC_TEXT + " — đang hiện giao diện rút gọn",
            "since": 1700000000,
        }
        html = ui_pages.alerts_fragment_html(
            [alert], [], {"bot-1": "Bot bot-1"}, {"bot-1": "zalo"},
            "tok", {"view": "open", "bot": "", "platform": ""})
        self.assertIn(SYNC_TEXT, html)

    def test_store_still_generates_sync_alert(self):
        # compute_alerts (ui_store) khong doi: fallback -> alert sync.
        summary = _summary("bot-1", slow=True)
        alerts = ui_store.compute_alerts(summary, 1700000000)
        keys = [a["key"] for a in alerts]
        self.assertIn("sync", keys)


class TestL8AgeLabelBoundaries(unittest.TestCase):
    def test_minutes_below_one_hour(self):
        self.assertEqual(ui_store.format_age_label(0), "Tồn 0 phút")
        self.assertEqual(ui_store.format_age_label(1), "Tồn 1 phút")
        self.assertEqual(ui_store.format_age_label(59), "Tồn 59 phút")

    def test_exact_hours_drop_zero_minutes(self):
        self.assertEqual(ui_store.format_age_label(60), "Tồn 1 giờ")
        self.assertEqual(ui_store.format_age_label(120), "Tồn 2 giờ")

    def test_hours_and_minutes(self):
        self.assertEqual(ui_store.format_age_label(90),
                         "Tồn 1 giờ 30 phút")
        self.assertEqual(ui_store.format_age_label(1439),
                         "Tồn 23 giờ 59 phút")

    def test_checklist_example_2236_minutes(self):
        self.assertEqual(ui_store.format_age_label(2236),
                         "Tồn 1 ngày 13 giờ")

    def test_exact_days_drop_zero_hours(self):
        # Lua chon dinh dang (ghi ro): tron ngay thi chi "Tồn N ngày",
        # khong them "0 giờ" — nhat quan voi quy tac bo "0 phút"
        # khi tron gio o muc gio.
        self.assertEqual(ui_store.format_age_label(1440), "Tồn 1 ngày")
        self.assertEqual(ui_store.format_age_label(2880), "Tồn 2 ngày")

    def test_days_and_hours_drop_leftover_minutes(self):
        self.assertEqual(ui_store.format_age_label(1500),
                         "Tồn 1 ngày 1 giờ")
        self.assertEqual(ui_store.format_age_label(3000),
                         "Tồn 2 ngày 2 giờ")

    def test_incoming_status_uses_new_format(self):
        now = 1700000000
        _, age = ui_store.incoming_status(5, 3, now - 2236 * 60, now)
        self.assertEqual(age, "Tồn 1 ngày 13 giờ")
        _, age = ui_store.incoming_status(5, 3, now - 90 * 60, now)
        self.assertEqual(age, "Tồn 1 giờ 30 phút")
        _, age = ui_store.incoming_status(5, 3, now - 45 * 60, now)
        self.assertEqual(age, "Tồn 45 phút")


if __name__ == "__main__":
    unittest.main()
