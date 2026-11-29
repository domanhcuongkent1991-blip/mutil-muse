"""Dot 4-7 (28/11): canh bao ket, do brief, ap goi, so danh thuc."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "muse-side"))
import apply_update
import center_brief_measure
import center_dispatcher
import center_stuck_check
import center_wake_log


class TestDot47(unittest.TestCase):
    def test_stuck_check_bo_cuc_runtime_that(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "center_outbox.jsonl").write_text(
                "".join(json.dumps({"msg_id": str(i)}) + "\n"
                        for i in range(7)), encoding="utf-8")
            cursor_dir = root / "center_outbox_cursors"
            cursor_dir.mkdir()
            (cursor_dir / "a.json").write_text(
                json.dumps({"line": 2}), encoding="utf-8")
            (root / "center_outbox_dead.jsonl").write_text(
                json.dumps({"account_id": "a", "msg_id": "x"}) + "\n"
                + json.dumps({"account_id": "b", "msg_id": "y"}) + "\n",
                encoding="utf-8")
            result = center_stuck_check.check(root, "a")
            self.assertEqual(result["outbox_pending"], 5)
            self.assertEqual(result["dead_letter_count"], 1)
            self.assertEqual(result["alerts"][0]["pending"], 5)
            self.assertEqual(result["alerts"][1]["count"], 1)
            self.assertEqual(result["dead_letter_new"], 1)
            center_stuck_check.write_alerts(root, "a")
            again = center_stuck_check.check(root, "a")
            self.assertEqual(again["dead_letter_new"], 0)
            self.assertEqual([a["kind"] for a in again["alerts"]],
                             ["outbox_pending"])

    def test_dispatcher_khong_nuot_loi_stuck_check(self):
        import types
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = types.ModuleType("center_stuck_check")

            def boom(_root, _account):
                raise RuntimeError("boom")

            fake.write_alerts = boom
            old = sys.modules.get("center_stuck_check")
            sys.modules["center_stuck_check"] = fake
            logs = []
            try:
                result = center_dispatcher._write_stuck_alerts(
                    root, "a", log_fn=logs.append)
            finally:
                if old is None:
                    sys.modules.pop("center_stuck_check", None)
                else:
                    sys.modules["center_stuck_check"] = old
            self.assertEqual(result["alerts"][0]["kind"],
                             "stuck_check_error")
            self.assertTrue(logs)
            saved = json.loads(
                (root / "center_stuck_alerts.json").read_text())
            self.assertEqual(saved["alerts"][0]["kind"],
                             "stuck_check_error")

    def test_measure_va_wake_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            row = center_brief_measure.record(
                tmp, "chat", "abcdef", components={"rules": 4, "snapshot": 2})
            self.assertEqual(row["chars"], 6)
            self.assertEqual(row["components"]["rules"], 4)
            self.assertEqual(row["component_chars"], 6)
            self.assertEqual(row["other_chars"], 0)
            center_wake_log.record(tmp, "a", "chung", "mention")
            line = (Path(tmp) / "center_wake_log.jsonl").read_text()
            self.assertEqual(json.loads(line)["reason"], "mention")

    def test_apply_update_chan_lech_ma_bam(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "x.py"
            src.write_text("x = 1\n")
            good = hashlib.sha256(src.read_bytes()).hexdigest()
            dst = root / "sub" / "x.py"
            result = apply_update.apply([(src, dst, good)], root / "bk")
            self.assertTrue(result["ok"])
            bad = apply_update.apply([(src, dst, "0" * 64)], root / "bk")
            self.assertFalse(bad["ok"])


if __name__ == "__main__":
    unittest.main()
