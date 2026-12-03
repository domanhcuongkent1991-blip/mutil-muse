"""Test co che tat bao loi 03/12: cooldown/bucket, blocked leo
thang, tran DM 6 gio, muc center_alert_level, re-arm theo seq.
Code that tren thu muc tam, khong mang that.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "muse-side"))
sys.path.insert(0, str(ROOT))

import center_claims  # noqa: E402
import center_dispatcher  # noqa: E402
import center_outbox  # noqa: E402
from pc.center import center_store  # noqa: E402

ACC = "muse-chinh"


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(
        encoding="utf-8").splitlines() if line.strip()]


class AlertLevelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _health(self, level=None, include_key=True):
        data = {"discussion_enabled": True}
        if include_key:
            data["center_alert_level"] = level
        _write_json(self.root / "center_health" / ("%s.json" % ACC), data)

    def _alert_lines(self, filename="cap_alerts.jsonl"):
        return _read_jsonl(self.root / "center" / filename)

    def _alert_dms(self, alert=None):
        rows, _total, _skipped = center_outbox.read_outbox(self.root)
        dms = [row for _n, row in rows if row.get("alert")]
        if alert is not None:
            dms = [row for row in dms if row.get("alert") == alert]
        return dms

    def _write_message(self, seq, room="chung"):
        record = {
            "kind": "hoi", "room": room, "from_account": "owner",
            "body": "xin chao", "created_at": "2026-12-03T18:00:00+07:00",
            "msg_id": "m-%d" % seq, "task_id": None,
        }
        with open(self.root / "center_messages.jsonl", "a",
                  encoding="utf-8") as handle:
            handle.write(json.dumps(
                {"seq": seq, "at": record["created_at"],
                 "msg_id": record["msg_id"], "record": record}) + "\n")

    def _blocked_once(self, seq, wake_id, ack_at):
        key = center_claims.chat_room_key("chung")
        self.assertTrue(center_claims.claim_room(
            self.root, ACC, "chung", "center_dispatcher:1",
            now=ack_at, wake_id=wake_id, seqs=[seq]))
        self.assertTrue(center_claims.ack_start(
            self.root, ACC, key, wake_id=wake_id, now=ack_at))
        return center_dispatcher._sweep_blocked_chats(
            self.root, ACC, ack_at + 200, lambda msg: None)

    def test_wake_id_change_does_not_break_cooldown(self):
        self._health("all")
        dedup = "blocked|%s|chung|digest-a" % ACC
        ok1 = center_outbox.record_alert(
            self.root, ACC, "cap_stuck", dedup, "blocked lan 1",
            detail={"blocked_count": 1, "blocked_age_seconds": 0},
            now=1000.0, fingerprint="blocked|%s|chung|wake-1" % ACC)
        ok2 = center_outbox.record_alert(
            self.root, ACC, "cap_stuck", dedup, "blocked wake moi",
            detail={"blocked_count": 2, "blocked_age_seconds": 100},
            now=1100.0, fingerprint="blocked|%s|chung|wake-2" % ACC)
        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertEqual(len(self._alert_lines()), 1)
        self.assertEqual(self._alert_dms(), [])

    def test_blocked_three_times_one_summary_dm(self):
        self._health("all")
        self._write_message(30)
        self.assertEqual(self._blocked_once(30, "w-1", 1000.0), 1)
        self.assertEqual(len(self._alert_lines()), 1)
        self.assertEqual(self._alert_dms("cap_stuck"), [])

        self.assertEqual(self._blocked_once(30, "w-2", 1300.0), 1)
        self.assertEqual(len(self._alert_lines()), 1)
        self.assertEqual(self._alert_dms("cap_stuck"), [])
        blocked = center_dispatcher._blocked_state(self.root)
        self.assertEqual(list(blocked.values())[0]["count"], 2)

        self.assertEqual(self._blocked_once(30, "w-3", 1600.0), 1)
        self.assertEqual(len(self._alert_lines()), 2)
        dms = self._alert_dms("cap_stuck")
        self.assertEqual(len(dms), 1)
        self.assertEqual(dms[0]["room"], "dm:%s" % ACC)
        self.assertIn("3 lần", dms[0]["body"])
        self.assertIn("chung", dms[0]["body"])
        rows, _total, _skipped = center_outbox.read_outbox(self.root)
        receipts = [row for _n, row in rows
                    if str(row.get("dedupe_key") or "").startswith("receipt:")]
        self.assertEqual(len(receipts), 1)

    def test_blocked_over_60_minutes_dms_on_second_repeat(self):
        self._health("all")
        self._write_message(40)
        self._blocked_once(40, "w-1", 1000.0)
        self.assertEqual(self._alert_dms("cap_stuck"), [])
        self._blocked_once(40, "w-2", 4900.0)
        dms = self._alert_dms("cap_stuck")
        self.assertEqual(len(dms), 1)
        self.assertIn("2 lần", dms[0]["body"])

    def test_dm_cap_six_hours_per_type_account(self):
        self._health("all")
        dedup = "blocked|%s|chung|digest-cap" % ACC
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck", dedup, "blocked 3 lan",
            detail={"blocked_count": 3, "blocked_age_seconds": 100},
            now=1000.0,
            fingerprint="blocked|%s|chung|digest-cap|b3" % ACC))
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck", dedup, "blocked 5 lan",
            detail={"blocked_count": 5, "blocked_age_seconds": 200},
            now=2000.0,
            fingerprint="blocked|%s|chung|digest-cap|b5" % ACC))
        self.assertEqual(len(self._alert_lines()), 2)
        self.assertEqual(len(self._alert_dms("cap_stuck")), 1)

        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck", dedup, "blocked 10 lan",
            detail={"blocked_count": 10, "blocked_age_seconds": 300},
            now=1000.0 + 21601,
            fingerprint="blocked|%s|chung|digest-cap|b10" % ACC))
        self.assertEqual(len(self._alert_dms("cap_stuck")), 2)

    def test_off_writes_file_without_dm(self):
        self._health("off")
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "auth", "auth|%s" % ACC, "loi ma",
            now=1000.0))
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck",
            "blocked|%s|chung|digest-off" % ACC, "blocked 3 lan",
            detail={"blocked_count": 3, "blocked_age_seconds": 100},
            now=1000.0,
            fingerprint="blocked|%s|chung|digest-off|b3" % ACC))
        self.assertEqual(len(self._alert_lines("auth_alerts.jsonl")), 1)
        self.assertEqual(len(self._alert_lines()), 1)
        self.assertEqual(self._alert_dms(), [])

    def test_missing_key_defaults_serious(self):
        self._health(include_key=False)
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "auth", "auth|%s" % ACC, "loi ma",
            now=1000.0))
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "wake_no_ack",
            "wake_no_ack|%s|t-0123456789ab" % ACC, "worker chet",
            detail={"task_id": "t-0123456789ab"},
            now=1000.0, fingerprint="wake_no_ack|t-0123456789ab|3"))
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck", "slow|t-0123456789ab|%s" % ACC,
            "cham", detail={"wait_seconds": 400}, now=1000.0,
            fingerprint="slow|t-0123456789ab|%s|b1" % ACC))
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck",
            "blocked|%s|chung|digest-serious" % ACC, "blocked 3 lan",
            detail={"blocked_count": 3, "blocked_age_seconds": 100},
            now=1000.0,
            fingerprint="blocked|%s|chung|digest-serious|b3" % ACC))
        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck", "cap_stuck|%s" % ACC,
            "cap ngan", detail={"wait_seconds": 60}, now=1000.0,
            fingerprint="cap|%s|t2|c0|b1" % ACC))
        self.assertEqual(len(self._alert_dms("auth")), 1)
        self.assertEqual(len(self._alert_dms("wake_no_ack")), 1)
        self.assertEqual(self._alert_dms("cap_stuck"), [])

        self.assertTrue(center_outbox.record_alert(
            self.root, ACC, "cap_stuck", "cap_stuck|%s" % ACC,
            "cap dai", detail={"wait_seconds": 3700}, now=1100.0,
            fingerprint="cap|%s|t2|c0|b3" % ACC))
        cap_dms = self._alert_dms("cap_stuck")
        self.assertEqual(len(cap_dms), 1)
        self.assertEqual(cap_dms[0]["body"], "cap dai")

    def test_rearm_when_seq_replied(self):
        self._health("all")
        self._write_message(30)
        self._blocked_once(30, "w-1", 1000.0)
        self.assertEqual(len(self._alert_lines()), 1)
        digest = center_dispatcher._blocked_digest([30])
        dedup = center_dispatcher._blocked_dedup_key(ACC, "chung", digest)
        reported = json.loads((self.root / "center"
                               / "cap_alerts_reported.json").read_text(
                                   encoding="utf-8"))
        self.assertIn(dedup, reported)

        _write_json(self.root / "center_chat_state" / ("%s.json" % ACC), {
            "rooms": {"chung": {"replied_up_to_seq": 30}},
            "discussion_rounds": {},
        })
        center_dispatcher._sweep_blocked_chats(
            self.root, ACC, 1500.0, lambda msg: None)
        self.assertEqual(center_dispatcher._blocked_state(self.root), {})
        reported = json.loads((self.root / "center"
                               / "cap_alerts_reported.json").read_text(
                                   encoding="utf-8"))
        self.assertNotIn(dedup, reported)

        self._write_message(31)
        self._blocked_once(31, "w-2", 1600.0)
        self.assertEqual(len(self._alert_lines()), 2)
        blocked = center_dispatcher._blocked_state(self.root)
        self.assertEqual(list(blocked.values())[0]["count"], 1)
        self.assertEqual(self._alert_dms("cap_stuck"), [])

    def test_center_store_alert_level_normalization(self):
        _write_json(self.root / "ui-config" / "accounts.json", {
            "accounts": {
                "muse-chinh": {"display_name": "Muse chinh"},
                "muse-1996": {"display_name": "Muse 1996",
                              "center_alert_level": "all"},
                "muse-1992-a": {"display_name": "Muse 1992",
                                "center_alert_level": "off"},
                "muse-buikhatnhu": {"display_name": "Muse Bui",
                                    "center_alert_level": "la"},
            },
        })
        accounts = center_store.read_accounts(self.root)
        self.assertEqual(accounts["muse-chinh"]["center_alert_level"],
                         "serious")
        self.assertEqual(accounts["muse-1996"]["center_alert_level"], "all")
        self.assertEqual(accounts["muse-1992-a"]["center_alert_level"], "off")
        self.assertEqual(accounts["muse-buikhatnhu"]["center_alert_level"],
                         "serious")


if __name__ == "__main__":
    unittest.main()
