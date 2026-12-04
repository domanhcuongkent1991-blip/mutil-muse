"""Test bac 0 mo rong he thong (04/12/2026, ban 1.2.0).

Bao phu 3 muc P0:
1. Gian nhip hang doi gui trung tam 2,1 giay/dong + cho dung
   Retry-After khi 429 + dong typing qua tuoi khong chan tin that.
2. Quota Zalo: du phong cuoi thang, han hieu luc theo bot, canh
   bao 1 lan/thang noi vao duong gui that (sender).
3. Ngan sach token/luot thuc: theo bot + toan he + theo tai
   khoan trung tam, canh bao 1 lan/ngay, khong chan cung.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "muse-side"))
sys.path.insert(0, str(ROOT / "pc" / "ui"))

import accounting  # noqa: E402
import center_dispatcher  # noqa: E402
import center_outbox  # noqa: E402
import sender as sender_mod  # noqa: E402
import ui_store  # noqa: E402
import zalo_send  # noqa: E402
from muse_common import SAIGON_TZ  # noqa: E402

ACC = "muse-chinh"
CONFIG = {
    "account_id": ACC,
    "receiver_endpoint": "http://receiver.test",
    "push_secret": "TEST_SECRET_DUMMY",
}


class FakeClock:
    def __init__(self, start=1793000000.0):
        self.now = start
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class OutboxPacingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bac0-outbox-")
        self.root = Path(self.tmp.name)
        self.clock = FakeClock()
        self.calls = []
        self.rate_limited = 0
        self.last_call_at = None

    def tearDown(self):
        self.tmp.cleanup()

    def _receiver(self, url, secret, payload, timeout, account_id=None):
        """Receiver gia: 1 request/2 giay/tai khoan, tra 429 kem
        Retry-After 2 khi bi don."""
        now = self.clock.now
        self.calls.append(now)
        if self.last_call_at is not None and now - self.last_call_at < 2.0:
            self.rate_limited += 1
            return 429, {"error": "rate_limited"}, None, 2.0
        self.last_call_at = now
        return 200, {"ok": True}, None, None

    def _patched(self):
        return mock.patch.multiple(
            center_outbox,
            now_epoch=self.clock.time,
            _pace_sleep=self.clock.sleep,
        )

    def test_pacing_drains_without_self_429(self):
        for i in range(5):
            center_outbox.enqueue_message(
                self.root, ACC, "hoi", "tin %d" % i)
        with self._patched():
            total = center_outbox.flush_many(
                self.root, account_id=ACC, max_lines=5, config=CONFIG,
                log_fn=lambda *a: None, http_post_fn=self._receiver)
        self.assertEqual(total["sent"], 5)
        self.assertEqual(self.rate_limited, 0)
        gaps = [b - a for a, b in zip(self.calls, self.calls[1:])]
        self.assertTrue(all(gap >= 2.09 for gap in gaps), gaps)
        cursor = center_outbox.load_cursor(
            center_outbox._cursor_path(self.root, ACC))
        self.assertEqual(cursor["line"], 5)

    def test_429_waits_retry_after_not_exponential(self):
        center_outbox.enqueue_message(self.root, ACC, "hoi", "tin")
        state = {"n": 0}

        def flaky(url, secret, payload, timeout, account_id=None):
            state["n"] += 1
            if state["n"] == 1:
                return 429, {"error": "rate_limited"}, None, 2.0
            return 200, {"ok": True}, None, None

        with self._patched():
            stats = center_outbox.flush(
                self.root, account_id=ACC, config=CONFIG,
                log_fn=lambda *a: None, http_post_fn=flaky)
            self.assertEqual(stats["error"], "http_429")
            self.assertEqual(stats["sent"], 0)
            failure = center_outbox._load_failure_state(self.root, ACC)
            self.assertAlmostEqual(
                failure["backoff_until"], self.clock.now + 2.0, places=3)
            self.assertFalse(failure.get("backoff_consecutive"))
            cursor = center_outbox.load_cursor(
                center_outbox._cursor_path(self.root, ACC))
            self.assertEqual(cursor["line"], 0)
            self.clock.now += 2.1
            stats = center_outbox.flush(
                self.root, account_id=ACC, config=CONFIG,
                log_fn=lambda *a: None, http_post_fn=flaky)
            self.assertEqual(stats["sent"], 1)

    def test_stale_typing_does_not_block_message(self):
        center_outbox.enqueue_typing(
            self.root, ACC, "chung",
            started_at=self.clock.now - 60)
        center_outbox.enqueue_message(self.root, ACC, "hoi", "tin that")
        with self._patched():
            total = center_outbox.flush_many(
                self.root, account_id=ACC, max_lines=3, config=CONFIG,
                log_fn=lambda *a: None, http_post_fn=self._receiver)
        self.assertEqual(total["dropped"], 1)
        self.assertEqual(total["sent"], 1)
        cursor = center_outbox.load_cursor(
            center_outbox._cursor_path(self.root, ACC))
        self.assertEqual(cursor["line"], 2)

    def test_fresh_typing_still_sent(self):
        center_outbox.enqueue_typing(
            self.root, ACC, "chung",
            started_at=self.clock.now - 5)
        with self._patched():
            stats = center_outbox.flush(
                self.root, account_id=ACC, config=CONFIG,
                log_fn=lambda *a: None, http_post_fn=self._receiver)
        self.assertEqual(stats["sent"], 1)


class QuotaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bac0-quota-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _moment(self, day, hour=10):
        return datetime(2026, 11, day, hour, tzinfo=SAIGON_TZ)

    def test_projection_warns_before_threshold(self):
        moment = self._moment(10)
        accounting.increment_zalo_counter(
            self.root, "bot-a", "sent", amount=1000, moment=moment)
        detail = accounting.claim_quota_warning_detail(
            self.root, "bot-a", moment=moment)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["reason"], "projected")
        self.assertFalse(detail["warn"])
        self.assertTrue(detail["warn_projected"])
        self.assertGreaterEqual(detail["projected"], 2400)
        self.assertIsNone(accounting.claim_quota_warning_detail(
            self.root, "bot-a", moment=moment))

    def test_effective_limit_from_limits_file(self):
        moment = self._moment(28)
        limits_dir = self.root / "limits"
        limits_dir.mkdir(parents=True)
        (limits_dir / "bot-a.json").write_text(
            json.dumps({"zalo_monthly_quota": 1000}), encoding="utf-8")
        accounting.increment_zalo_counter(
            self.root, "bot-a", "received", amount=800, moment=moment)
        detail = accounting.claim_quota_warning_detail(
            self.root, "bot-a", moment=moment)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["limit"], 1000)
        self.assertEqual(detail["reason"], "used")

    def test_sender_wires_quota_warning(self):
        moment = datetime.now(tz=SAIGON_TZ)
        accounting.increment_zalo_counter(
            self.root, "bot-a", "received", amount=2399, moment=moment)
        alerts = []

        class StubAdapter:
            def send_message(self, chat_id, text, **kwargs):
                return zalo_send.SendResult(ok=True, message_id="m-1")

        sender = sender_mod.Sender(
            self.root,
            token_provider=lambda bot_id: "TEST_TOKEN_DUMMY",
            adapter_factory=lambda bot_id, token: StubAdapter(),
            platform_resolver=lambda bot_id: "zalo",
            now_fn=lambda: 1793000000.0,
            sleep_fn=lambda seconds: None,
            log_fn=lambda *a: None,
            alert_fn=lambda kind, bot_id, detail: alerts.append(
                (kind, bot_id, detail)),
        )
        outcome = sender.send(
            {"bot_id": "bot-a", "chat_id": "chat-1", "kind": "text",
             "text": "chao"})
        self.assertEqual(outcome["status"], "sent")
        quota_alerts = [a for a in alerts if a[0] == "zalo_quota_warning"]
        self.assertEqual(len(quota_alerts), 1)
        self.assertEqual(quota_alerts[0][2]["used"], 2400)


class TokenBudgetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bac0-budget-")
        self.root = Path(self.tmp.name)
        self.moment = datetime(2026, 12, 4, 10, tzinfo=SAIGON_TZ)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_limits(self, name, data):
        limits_dir = self.root / "limits"
        limits_dir.mkdir(parents=True, exist_ok=True)
        (limits_dir / name).write_text(
            json.dumps(data), encoding="utf-8")

    def test_system_and_bot_budget_over(self):
        self._write_limits("token_budget.json",
                           {"daily_tokens_total": 3000,
                            "daily_wakes_total": 10})
        self._write_limits("bot-a.json",
                           {"soft_limit_tokens_per_day": 2000})
        accounting.record_wake(
            self.root, "bot-a", "w1", "lane", "new",
            est_tokens=1000, moment=self.moment)
        result = accounting.check_token_budget(
            self.root, ["bot-a", "bot-b"], moment=self.moment)
        self.assertIn("bot:bot-a:tokens", result["over"])
        self.assertIn("system:tokens", result["over"])
        self.assertNotIn("system:wakes", result["over"])
        self.assertEqual(result["wakes_total"], 1)

    def test_no_budget_measures_only(self):
        accounting.record_wake(
            self.root, "bot-a", "w1", "lane", "new",
            est_tokens=1000, moment=self.moment)
        result = accounting.check_token_budget(
            self.root, ["bot-a"], moment=self.moment)
        self.assertEqual(result["over"], [])

    def test_claim_budget_warning_once_per_day(self):
        self.assertTrue(accounting.claim_budget_warning(
            self.root, "system:tokens", moment=self.moment))
        self.assertFalse(accounting.claim_budget_warning(
            self.root, "system:tokens", moment=self.moment))
        next_day = datetime(2026, 12, 5, 10, tzinfo=SAIGON_TZ)
        self.assertTrue(accounting.claim_budget_warning(
            self.root, "system:tokens", moment=next_day))

    def test_account_wake_dedupe_and_budget(self):
        self._write_limits("center-%s.json" % ACC,
                           {"daily_wakes": 2,
                            "daily_est_tokens": 20000})
        first = accounting.record_account_wake(
            self.root, ACC, "w-chat-1", "chat", moment=self.moment)
        self.assertIsNotNone(first)
        self.assertEqual(
            first["est_tokens"],
            accounting.ACCOUNT_CHAT_BRIEF_EST_TOKENS)
        duplicate = accounting.record_account_wake(
            self.root, ACC, "w-chat-1", "chat", moment=self.moment)
        self.assertIsNone(duplicate)
        accounting.record_account_wake(
            self.root, ACC, "w-task-1", "task", moment=self.moment)
        result = accounting.check_account_budget(
            self.root, ACC, moment=self.moment)
        self.assertEqual(result["wakes"], 2)
        self.assertTrue(result["over_wakes"])
        self.assertFalse(result["over_tokens"])

    def test_center_dispatcher_budget_alert_written(self):
        self._write_limits("center-%s.json" % ACC, {"daily_wakes": 1})
        now = self.moment.timestamp()
        center_dispatcher._record_account_wake_budget(
            self.root, ACC, "w-chat-9", "chat", now, lambda *a: None)
        alerts_path = self.root / "center" / "cap_alerts.jsonl"
        lines = alerts_path.read_text(encoding="utf-8").strip().splitlines()
        alerts = [json.loads(line) for line in lines]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["alert"], "token_budget")
        # Lan 2 cung ngay: khong ghi them canh bao.
        center_dispatcher._record_account_wake_budget(
            self.root, ACC, "w-chat-10", "chat", now, lambda *a: None)
        lines = alerts_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)


class UiQuotaProjectionTest(unittest.TestCase):
    def test_projection_fields(self):
        counters = {"month_received": 500, "month_sent": 500}
        moment = datetime(2026, 11, 10, 10, tzinfo=SAIGON_TZ)
        quota = ui_store.quota_estimate_from_counters(
            counters, "zalo", now=moment.timestamp())
        self.assertEqual(quota["used"], 1000)
        self.assertFalse(quota["warn"])
        self.assertGreaterEqual(quota["projected"], 2400)
        self.assertTrue(quota["warn_projected"])

    def test_no_now_no_projection(self):
        counters = {"month_received": 1, "month_sent": 1}
        quota = ui_store.quota_estimate_from_counters(counters, "zalo")
        self.assertIsNone(quota["projected"])
        self.assertFalse(quota["warn_projected"])


if __name__ == "__main__":
    unittest.main()
