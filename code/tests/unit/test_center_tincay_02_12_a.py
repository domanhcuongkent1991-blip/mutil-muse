"""Tin cay 02/12 (a): diem 1 + diem 4.

Diem 1: append_jsonl khong noi dong moi vao manh rach duoi file
(lan ghi truoc bi giet giua chung) lam mat ca hai dong.
Diem 4: dong hong outbox vao dead-letter dang tho + canh bao
truoc khi con tro nhay qua; flush_many day tiep sau dong da bo,
chi dung khi loi tam thoi.
"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "muse-side"))

import center_outbox  # noqa: E402
import muse_common  # noqa: E402

ACC = "muse-chinh"
CFG = {"account_id": ACC, "receiver_endpoint": "http://x",
       "push_secret": "s"}


def _msg_row(msg_id, body="xin chao"):
    return {
        "kind": "hoi",
        "account_id": ACC,
        "msg_id": msg_id,
        "to_account": None,
        "task_id": None,
        "body": body,
        "file_id": None,
        "room": "chung",
        "created_at": "2026-12-02T08:00:00+07:00",
    }


class _FakePost:
    """http_post_fn gia: tra lan luot cac (status, body) da nap."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, secret, payload, timeout, account_label=None):
        self.calls.append(payload)
        if len(self.responses) > 1:
            status, body = self.responses.pop(0)
        else:
            status, body = self.responses[0]
        return status, body, None


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.logs = []
        self.alerts = []

    def tearDown(self):
        self.tmp.cleanup()

    def _alert(self, kind, account_id, detail):
        self.alerts.append((kind, account_id, detail))

    def _write_outbox(self, raw_lines):
        path = center_outbox.outbox_path(self.root)
        path.write_text("\n".join(raw_lines) + "\n", encoding="utf-8")
        return path

    def _dead_entries(self):
        path = self.root / "center_outbox_dead.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def _cursor(self):
        return center_outbox.load_cursor(
            center_outbox._cursor_path(self.root, ACC))["line"]


class AppendJsonlTornTailTest(_Base):
    def test_torn_tail_does_not_swallow_next_line(self):
        path = self.root / "x.jsonl"
        path.write_bytes(b'{"a": 1')
        muse_common.append_jsonl(path, {"b": 2})
        data = path.read_bytes()
        self.assertTrue(data.endswith(b"\n"))
        lines = data.decode("utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1]), {"b": 2})
        entries, skipped = muse_common.read_jsonl(path)
        self.assertEqual(entries, [{"b": 2}])
        self.assertEqual(skipped, 1)

    def test_normal_append_no_blank_line(self):
        path = self.root / "x.jsonl"
        muse_common.append_jsonl(path, {"a": 1})
        muse_common.append_jsonl(path, {"b": 2})
        entries, skipped = muse_common.read_jsonl(path)
        self.assertEqual(entries, [{"a": 1}, {"b": 2}])
        self.assertEqual(skipped, 0)

    def test_append_missing_and_empty_file(self):
        missing = self.root / "missing.jsonl"
        muse_common.append_jsonl(missing, {"a": 1})
        self.assertTrue(missing.read_bytes().startswith(b"{"))
        empty = self.root / "empty.jsonl"
        empty.write_bytes(b"")
        muse_common.append_jsonl(empty, {"a": 1})
        self.assertTrue(empty.read_bytes().startswith(b"{"))
        entries, skipped = muse_common.read_jsonl(empty)
        self.assertEqual((entries, skipped), ([{"a": 1}], 0))

    def test_append_after_invalid_utf8_tail_keeps_new_line(self):
        path = self.root / "x.jsonl"
        path.write_bytes(b'{"t":"\xc3')
        muse_common.append_jsonl(path, {"t": "tieng Viet"})
        segments = [s for s in path.read_bytes().split(b"\n") if s]
        self.assertEqual(len(segments), 2)
        self.assertEqual(json.loads(segments[1].decode("utf-8")),
                         {"t": "tieng Viet"})

    def test_concurrent_appends_all_lines_intact(self):
        path = self.root / "x.jsonl"
        muse_common.append_jsonl(path, {"seed": 0})
        barrier = threading.Barrier(2)

        def worker(tid):
            barrier.wait()
            for n in range(25):
                muse_common.append_jsonl(path, {"t": tid, "n": n})

        threads = [threading.Thread(target=worker, args=(tid,))
                   for tid in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        entries, skipped = muse_common.read_jsonl(path)
        self.assertEqual(skipped, 0)
        got = {(e["t"], e["n"]) for e in entries if "t" in e}
        self.assertEqual(got, {(t, n) for t in (0, 1)
                               for n in range(25)})


class ReadOutboxCorruptTest(_Base):
    def test_returns_raw_corrupt_with_line_numbers(self):
        self._write_outbox([
            json.dumps(_msg_row("m-000000000001")),
            "khong-phai-json{",
            "123",
            "",
            json.dumps(_msg_row("m-000000000002")),
        ])
        rows, total, corrupt = center_outbox.read_outbox(self.root)
        self.assertEqual([n for n, _r in rows], [1, 5])
        self.assertEqual(total, 5)
        self.assertEqual(len(corrupt), 2)
        self.assertEqual(corrupt[0]["line_no"], 2)
        self.assertEqual(corrupt[0]["raw"], "khong-phai-json{")
        self.assertEqual(corrupt[0]["reason"], "invalid_json")
        self.assertEqual(corrupt[1]["line_no"], 3)
        self.assertEqual(corrupt[1]["raw"], "123")
        self.assertEqual(corrupt[1]["reason"], "not_dict")

    def test_missing_file(self):
        self.assertEqual(center_outbox.read_outbox(self.root),
                         ([], 0, []))


class FlushCorruptDeadLetterTest(_Base):
    def test_dead_letters_corrupt_before_valid_and_sends_valid(self):
        raw = 'RACH-MARKER{"kind":'
        self._write_outbox([
            raw,
            json.dumps(_msg_row("m-000000000001")),
        ])
        post = _FakePost([(200, {"ok": True})])
        stats = center_outbox.flush(
            self.root, config=CFG, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(stats["sent"], 1)
        self.assertEqual(stats["dropped"], 1)
        self.assertEqual(stats["cursor_after"], 2)
        self.assertIsNone(stats["error"])
        self.assertEqual(len(post.calls), 1)
        dead = self._dead_entries()
        self.assertEqual(len(dead), 1)
        self.assertEqual(dead[0]["line_no"], 1)
        self.assertEqual(dead[0]["raw"], raw)
        self.assertEqual(dead[0]["reason"], "invalid_json")
        self.assertEqual(dead[0]["account_id"], ACC)
        joined = "\n".join(self.logs)
        self.assertIn("hong 1", joined)
        self.assertNotIn("RACH-MARKER", joined)
        self.assertEqual(self.alerts[0][0], "center_outbox_corrupt_line")
        self.assertEqual(self.alerts[0][2]["line_no"], 1)

    def test_dead_letters_torn_tail_without_valid(self):
        path = center_outbox.outbox_path(self.root)
        valid = json.dumps(_msg_row("m-000000000001"))
        fragment = '{"kind":"hoi","msg_id":"m-rach'
        path.write_bytes((valid + "\n" + fragment).encode("utf-8"))
        center_outbox.save_cursor(
            center_outbox._cursor_path(self.root, ACC), 1)
        post = _FakePost([(200, {"ok": True})])
        stats = center_outbox.flush(
            self.root, config=CFG, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(post.calls, [])
        self.assertEqual(stats["dropped"], 1)
        self.assertEqual(stats["cursor_after"], 2)
        dead = self._dead_entries()
        self.assertEqual(len(dead), 1)
        self.assertEqual(dead[0]["raw"], fragment)
        self.assertEqual(dead[0]["line_no"], 2)

    def test_corrupt_before_transient_keeps_valid(self):
        self._write_outbox([
            "rach{",
            json.dumps(_msg_row("m-000000000001")),
        ])
        post = _FakePost([(429, None)])
        stats = center_outbox.flush(
            self.root, config=CFG, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(stats["error"], "http_429")
        self.assertTrue(stats["retryable"])
        self.assertEqual(stats["sent"], 0)
        self.assertEqual(stats["dropped"], 1)
        self.assertEqual(stats["cursor_after"], 1)
        self.assertEqual(len(self._dead_entries()), 1)
        self.assertEqual(len(post.calls), 1)

    def test_no_redead_letter_on_second_flush(self):
        self._write_outbox([
            "rach{",
            json.dumps(_msg_row("m-000000000001")),
        ])
        post = _FakePost([(200, {"ok": True})])
        center_outbox.flush(
            self.root, config=CFG, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        stats = center_outbox.flush(
            self.root, config=CFG, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(stats["dropped"], 0)
        self.assertEqual(self._cursor(), 2)
        self.assertEqual(len(self._dead_entries()), 1)

    def test_blank_lines_not_dead_lettered(self):
        self._write_outbox([
            json.dumps(_msg_row("m-000000000001")),
            "",
            json.dumps(_msg_row("m-000000000002")),
        ])
        post = _FakePost([(200, {"ok": True})])
        total = center_outbox.flush_many(
            self.root, config=CFG, max_lines=3, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(total["sent"], 2)
        self.assertEqual(total["dropped"], 0)
        self.assertEqual(self._dead_entries(), [])
        self.assertEqual(self._cursor(), 3)

    def test_invalid_utf8_line_dead_lettered_valid_sent(self):
        path = center_outbox.outbox_path(self.root)
        data = (json.dumps(_msg_row("m-000000000001")).encode("utf-8")
                + b"\n\xff\xfe-rach\n"
                + json.dumps(_msg_row("m-000000000002")).encode("utf-8")
                + b"\n")
        path.write_bytes(data)
        post = _FakePost([(200, {"ok": True})])
        total = center_outbox.flush_many(
            self.root, config=CFG, max_lines=3, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(total["sent"], 2)
        self.assertEqual(total["dropped"], 1)
        self.assertEqual(self._cursor(), 3)
        dead = self._dead_entries()
        self.assertEqual(len(dead), 1)
        self.assertEqual(dead[0]["reason"], "invalid_utf8")
        self.assertIsNone(dead[0]["raw"])
        self.assertEqual(base64.b64decode(dead[0]["raw_b64"]),
                         b"\xff\xfe-rach")


class FlushManyContinueTest(_Base):
    def test_continues_after_dropped_schema_line(self):
        self._write_outbox([
            json.dumps({"kind": "hoi", "body": "x"}),
            json.dumps(_msg_row("m-000000000001")),
            json.dumps(_msg_row("m-000000000002")),
        ])
        post = _FakePost([(200, {"ok": True})])
        total = center_outbox.flush_many(
            self.root, config=CFG, max_lines=3, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(total["sent"], 2)
        self.assertEqual(total["dropped"], 1)
        self.assertEqual(len(post.calls), 2)
        self.assertEqual(self._cursor(), 3)
        dead = self._dead_entries()
        self.assertEqual(dead[0]["reason"], "invalid_schema")

    def test_continues_after_http4xx_drop(self):
        self._write_outbox([
            json.dumps(_msg_row("m-000000000001")),
            json.dumps(_msg_row("m-000000000002")),
        ])
        post = _FakePost([(400, {"error": "bad_request"}),
                          (200, {"ok": True})])
        total = center_outbox.flush_many(
            self.root, config=CFG, max_lines=3, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(total["sent"], 1)
        self.assertEqual(total["dropped"], 1)
        self.assertEqual(len(post.calls), 2)
        self.assertEqual(self._cursor(), 2)

    def test_stops_on_transient_429(self):
        self._write_outbox([
            json.dumps(_msg_row("m-000000000001")),
            json.dumps(_msg_row("m-000000000002")),
        ])
        post = _FakePost([(429, None)])
        total = center_outbox.flush_many(
            self.root, config=CFG, max_lines=3, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(total["sent"], 0)
        self.assertEqual(len(post.calls), 1)
        self.assertEqual(self._cursor(), 0)

    def test_stops_on_transport(self):
        self._write_outbox([
            json.dumps(_msg_row("m-000000000001")),
            json.dumps(_msg_row("m-000000000002")),
        ])
        calls = []

        def post(url, secret, payload, timeout, account_label=None):
            calls.append(payload)
            return 0, None, "boom"

        total = center_outbox.flush_many(
            self.root, config=CFG, max_lines=3, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(total["sent"], 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self._cursor(), 0)

    def test_max_lines_counts_dropped_attempts(self):
        self._write_outbox([
            json.dumps({"kind": "hoi", "body": "x"}),
            json.dumps(_msg_row("m-000000000001")),
            json.dumps(_msg_row("m-000000000002")),
            json.dumps(_msg_row("m-000000000003")),
        ])
        post = _FakePost([(200, {"ok": True})])
        total = center_outbox.flush_many(
            self.root, config=CFG, max_lines=2, http_post_fn=post,
            log_fn=self.logs.append, alert_fn=self._alert)
        self.assertEqual(total["sent"], 1)
        self.assertEqual(total["dropped"], 1)
        self.assertEqual(self._cursor(), 2)


if __name__ == "__main__":
    unittest.main()
