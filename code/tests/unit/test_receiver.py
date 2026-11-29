#!/usr/bin/env python3
"""Test receiver đồng bộ trả lời (cổng 8766) qua HTTP thật trên
localhost: auth riêng từng bot, dedupe, rate-limit, từ chối toàn đợt,
cắt tỉa. unittest, stdlib-only."""

import hashlib
import ipaddress
import json
import stat
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pc.sync_receiver import receiver_main as receiver


def _entry(reply_key, bot_id="bot-a", status="sent", **overrides):
    entry = {
        "reply_key": reply_key,
        "bot_id": bot_id,
        "chat_id": "chat1",
        "chat_title": None,
        "in_reply_to_event_key": "bot-a__ev1",
        "sent_at": "2026-11-15T08:00:00+00:00",
        "status": status,
        "message_id": "m1",
        "kind": "text",
        "text_full": "trả lời đây",
        "caption": None,
        "retry_count": 0,
    }
    entry.update(overrides)
    return entry


def _make_prune_ctx(tmp, bot_ids=("bot-a",)):
    """Root tam + registry + ReceiverContext that cho test prune_all."""
    root = Path(tmp)
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "registry.json").write_text(json.dumps(
        {"version": 1,
         "bots": {b: {"bot_id": b} for b in bot_ids}}))
    ctx = receiver.ReceiverContext(
        root, [], log_fn=lambda msg: None, min_gap=0)
    return root, ctx


def _guarded(fn, errors):
    """Boc ham chay trong thread: ghi loi vao errors thay vi chim."""

    def _run():
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - test ghi lai loi
            errors.append(exc)

    return _run


def _write_replies(path, old_count, now):
    """File replies.jsonl: old_count dong cu (>30 ngay) + 1 dong moi."""
    lines = []
    for i in range(old_count):
        lines.append(json.dumps({
            "reply_key": "old-%03d" % i,
            "sent_at": (now - timedelta(days=40)).isoformat()}))
    lines.append(json.dumps({
        "reply_key": "fresh-0",
        "sent_at": (now - timedelta(days=1)).isoformat()}))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class ReceiverFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        (self.root / "data" / "bot-a").mkdir(parents=True)
        (self.root / "data" / "bot-b").mkdir(parents=True)
        (self.root / "registry.json").write_text(json.dumps({
            "version": 1,
            "bots": {
                "bot-a": {"bot_id": "bot-a", "platform": "zalo"},
                "bot-b": {"bot_id": "bot-b", "platform": "telegram"},
            }}))
        (self.root / "secrets" / "bot-a.sync_secret").write_text("SECRET_A\n")
        (self.root / "secrets" / "bot-b.sync_secret").write_text("SECRET_B\n")
        self.networks = [ipaddress.ip_network("127.0.0.0/8"),
                         ipaddress.ip_network("::1/128")]
        self.ctx = receiver.ReceiverContext(
            self.root, self.networks, log_fn=lambda msg: None, min_gap=0)
        self.server = receiver.make_server(self.ctx, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.02},
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def post(self, path, payload=None, secret="SECRET_A", raw=None,
             headers=None):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        if raw is not None:
            body = raw if isinstance(raw, bytes) else raw.encode("utf-8")
        else:
            body = json.dumps(payload).encode("utf-8")
        hdrs = {"Content-Type": "application/json"}
        if secret is not None:
            hdrs["Authorization"] = "Bearer %s" % secret
        hdrs.update(headers or {})
        req = urllib.request.Request(url, data=body, headers=hdrs,
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8")), resp.headers
        except urllib.error.HTTPError as exc:
            data = exc.read().decode("utf-8")
            try:
                parsed = json.loads(data)
            except ValueError:
                parsed = {"raw": data}
            return exc.code, parsed, exc.headers

    def get(self, path):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def replies_lines(self, bot_id="bot-a"):
        path = self.root / "data" / bot_id / "replies.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]


class TestReceiverHttp(ReceiverFixture):
    def test_valid_batch_accepted_and_written_600(self):
        status, body, _ = self.post(
            "/v1/bots/bot-a/replies",
            {"entries": [_entry("k1"), _entry("k2")]})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["accepted"], 2)
        self.assertEqual(body["duplicates"], 0)
        rows = self.replies_lines()
        self.assertEqual([r["reply_key"] for r in rows], ["k1", "k2"])
        path = self.root / "data" / "bot-a" / "replies.jsonl"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_duplicate_batch_counted_not_rewritten(self):
        self.post("/v1/bots/bot-a/replies", {"entries": [_entry("k1")]})
        status, body, _ = self.post(
            "/v1/bots/bot-a/replies", {"entries": [_entry("k1")]})
        self.assertEqual(status, 200)
        self.assertEqual((body["accepted"], body["duplicates"]), (0, 1))
        self.assertEqual(len(self.replies_lines()), 1)

    def test_mixed_batch_partial_duplicates(self):
        self.post("/v1/bots/bot-a/replies", {"entries": [_entry("k1")]})
        status, body, _ = self.post(
            "/v1/bots/bot-a/replies",
            {"entries": [_entry("k1"), _entry("k2")]})
        self.assertEqual((body["accepted"], body["duplicates"]), (1, 1))
        self.assertEqual(len(self.replies_lines()), 2)

    def test_wrong_secret_401(self):
        status, body, _ = self.post(
            "/v1/bots/bot-a/replies", {"entries": [_entry("k1")]},
            secret="SAI")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"], "unauthorized")
        self.assertEqual(self.replies_lines(), [])

    def test_missing_auth_401(self):
        status, _, _ = self.post(
            "/v1/bots/bot-a/replies", {"entries": [_entry("k1")]},
            secret=None)
        self.assertEqual(status, 401)

    def test_secret_of_other_bot_401(self):
        status, _, _ = self.post(
            "/v1/bots/bot-a/replies", {"entries": [_entry("k1")]},
            secret="SECRET_B")
        self.assertEqual(status, 401)
        self.assertEqual(self.replies_lines(), [])

    def test_unknown_bot_404(self):
        status, _, _ = self.post(
            "/v1/bots/bot-z/replies", {"entries": [_entry("k1", "bot-z")]})
        self.assertEqual(status, 404)

    def test_bad_bot_id_400(self):
        status, body, _ = self.post(
            "/v1/bots/BAD_ID/replies", {"entries": []})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "bad_bot_id")

    def test_wrong_route_404(self):
        status, _, _ = self.post("/v1/bots/bot-a/queue", {"entries": []})
        self.assertEqual(status, 404)
        status, _, _ = self.post("/health", {})
        self.assertEqual(status, 404)

    def test_get_returns_501_no_read_endpoint(self):
        status, _ = self.get("/v1/bots/bot-a/replies")
        self.assertEqual(status, 501)

    def test_bad_json_400(self):
        status, body, _ = self.post("/v1/bots/bot-a/replies", raw="{ hỏng")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "bad_json")

    def test_entries_not_list_400(self):
        status, body, _ = self.post("/v1/bots/bot-a/replies",
                                    {"entries": "không phải list"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "bad_entries")

    def test_batch_too_large_400(self):
        entries = [_entry("k%d" % i) for i in range(101)]
        status, body, _ = self.post("/v1/bots/bot-a/replies",
                                    {"entries": entries})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "batch_too_large")
        self.assertEqual(self.replies_lines(), [])

    def test_bad_entry_rejects_whole_batch(self):
        good = _entry("k1")
        bad = _entry("k2")
        del bad["reply_key"]
        status, body, _ = self.post("/v1/bots/bot-a/replies",
                                    {"entries": [good, bad]})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "bad_entry")
        self.assertEqual(self.replies_lines(), [])

    def test_bot_id_mismatch_inside_entry_400(self):
        entry = _entry("k1", bot_id="bot-b")
        status, _, _ = self.post("/v1/bots/bot-a/replies",
                                 {"entries": [entry]})
        self.assertEqual(status, 400)

    def test_entry_too_large_400(self):
        entry = _entry("k1", text_full="x" * (64 * 1024 + 1))
        status, body, _ = self.post("/v1/bots/bot-a/replies",
                                    {"entries": [entry]})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "entry_too_large")

    def test_body_too_large_413(self):
        status, body, _ = self.post(
            "/v1/bots/bot-a/replies", raw=b"x" * (1024 * 1024 + 1))
        self.assertEqual(status, 413)
        self.assertEqual(body["error"], "body_too_large")

    def test_secret_rotation_without_restart(self):
        (self.root / "secrets" / "bot-a.sync_secret").write_text("SECRET_NEW\n")
        status, _, _ = self.post(
            "/v1/bots/bot-a/replies", {"entries": [_entry("k1")]},
            secret="SECRET_A")
        self.assertEqual(status, 401)
        status, body, _ = self.post(
            "/v1/bots/bot-a/replies", {"entries": [_entry("k1")]},
            secret="SECRET_NEW")
        self.assertEqual(status, 200)

    def test_empty_entries_accepted(self):
        status, body, _ = self.post("/v1/bots/bot-a/replies",
                                    {"entries": []})
        self.assertEqual(status, 200)
        self.assertEqual((body["accepted"], body["duplicates"]), (0, 0))


class TestReceiverRateLimit(unittest.TestCase):
    def test_second_immediate_request_429_with_retry_after(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "secrets").mkdir()
            (root / "registry.json").write_text(json.dumps(
                {"version": 1, "bots": {"bot-a": {"bot_id": "bot-a"}}}))
            (root / "secrets" / "bot-a.sync_secret").write_text("S\n")
            clock = [1000.0]
            ctx = receiver.ReceiverContext(
                root, [ipaddress.ip_network("127.0.0.0/8")],
                log_fn=lambda msg: None, min_gap=2.0,
                clock=lambda: clock[0])
            server = receiver.make_server(ctx, "127.0.0.1", 0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.02},
                                      daemon=True)
            thread.start()
            try:
                def post():
                    req = urllib.request.Request(
                        "http://127.0.0.1:%d/v1/bots/bot-a/replies" % port,
                        data=json.dumps({"entries": []}).encode(),
                        headers={"Authorization": "Bearer S"},
                        method="POST")
                    try:
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            return resp.status, resp.headers
                    except urllib.error.HTTPError as exc:
                        return exc.code, exc.headers
                status, _ = post()
                self.assertEqual(status, 200)
                status, headers = post()
                self.assertEqual(status, 429)
                self.assertEqual(headers.get("Retry-After"), "2")
                clock[0] += 2.5
                status, _ = post()
                self.assertEqual(status, 200)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


class TestReceiverIpAllowlist(unittest.TestCase):
    def test_forbidden_ip_403(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "secrets").mkdir()
            (root / "registry.json").write_text(json.dumps(
                {"version": 1, "bots": {"bot-a": {"bot_id": "bot-a"}}}))
            (root / "secrets" / "bot-a.sync_secret").write_text("S\n")
            ctx = receiver.ReceiverContext(
                root, [ipaddress.ip_network("10.0.0.0/8")],
                log_fn=lambda msg: None, min_gap=0)
            server = receiver.make_server(ctx, "127.0.0.1", 0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.02},
                                      daemon=True)
            thread.start()
            try:
                req = urllib.request.Request(
                    "http://127.0.0.1:%d/v1/bots/bot-a/replies" % port,
                    data=json.dumps({"entries": []}).encode(),
                    headers={"Authorization": "Bearer S"}, method="POST")
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(cm.exception.code, 403)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


class TestValidateReplyEntry(unittest.TestCase):
    def test_valid_entry_no_errors(self):
        self.assertEqual(receiver.validate_reply_entry(_entry("k1"), "bot-a"),
                         [])

    def test_missing_required_fields(self):
        for field in ("reply_key", "bot_id", "chat_id", "sent_at", "status",
                      "kind"):
            entry = _entry("k1")
            del entry[field]
            errors = receiver.validate_reply_entry(entry, "bot-a")
            self.assertTrue(any(field in e for e in errors), field)

    def test_bad_status(self):
        entry = _entry("k1", status="đang gửi")
        self.assertTrue(receiver.validate_reply_entry(entry, "bot-a"))

    def test_failed_status_accepted(self):
        self.assertEqual(
            receiver.validate_reply_entry(_entry("k1", status="failed"),
                                          "bot-a"), [])

    def test_non_string_message_id_rejected(self):
        entry = _entry("k1", message_id=12345)
        self.assertTrue(receiver.validate_reply_entry(entry, "bot-a"))

    def test_bad_retry_count(self):
        entry = _entry("k1", retry_count=-1)
        self.assertTrue(receiver.validate_reply_entry(entry, "bot-a"))
        entry = _entry("k1", retry_count=True)
        self.assertTrue(receiver.validate_reply_entry(entry, "bot-a"))

    def test_non_dict_rejected(self):
        self.assertTrue(receiver.validate_reply_entry("chuỗi", "bot-a"))
        self.assertTrue(receiver.validate_reply_entry(None, "bot-a"))


class TestPruneAndKeys(unittest.TestCase):
    def test_prune_cuts_old_keeps_fresh_and_unparseable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "replies.jsonl"
            now = datetime.now(timezone.utc)
            old = (now - timedelta(days=40)).isoformat()
            fresh = (now - timedelta(days=1)).isoformat()
            path.write_text(
                json.dumps({"reply_key": "old", "sent_at": old}) + "\n"
                + json.dumps({"reply_key": "new", "sent_at": fresh}) + "\n"
                + "dòng hỏng\n",
                encoding="utf-8")
            stats = receiver.prune_replies_file(path, now=now)
            self.assertEqual(stats["cut"], 1)
            self.assertEqual(stats["kept"], 2)
            self.assertEqual(stats["unparseable_kept"], 1)
            text = path.read_text(encoding="utf-8")
            self.assertIn('"new"', text)
            self.assertIn("dòng hỏng", text)
            self.assertNotIn('"old"', text)

    def test_prune_missing_file_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            stats = receiver.prune_replies_file(Path(tmp) / "nope.jsonl")
            self.assertEqual(stats, {"cut": 0, "kept": 0,
                                     "unparseable_kept": 0})

    def test_prune_append_race_no_loss(self):
        # G4 (21/11): prune doc xong -> append chen 20 dong moi -> prune
        # rename. Xen ke ep bang seam (read_done, release) qua
        # _test_pause_after_read; test goi ctx.prune_all, khong goi
        # prune_replies_file truc tiep (N2-03). Trinh tu dung: mo seam
        # khi prune doc xong, KHOI DONG thread append ma KHONG join,
        # cho ngan 0.3 s cho append kip cham khoa (chon cho ngan thay
        # vi tin hieu "append da bat dau": append tren code cu xong
        # trong vai ms; tren code moi append ket o khoa nen cho nay
        # chi troi qua vo hai), roi mo seam, join ca 2 (timeout 10 s).
        failed_rounds = []
        for round_no in range(10):
            with tempfile.TemporaryDirectory() as tmp:
                root, ctx = _make_prune_ctx(tmp)
                now = datetime.now(timezone.utc)
                path = receiver.replies_path(root, "bot-a")
                _write_replies(path, 200, now)
                fresh_ts = (now - timedelta(days=1)).isoformat()
                read_done = threading.Event()
                release = threading.Event()
                errors = []

                def _run_prune():
                    try:
                        ctx.prune_all(
                            now=now,
                            _test_pause_after_read=(read_done, release))
                    except Exception as exc:  # noqa: BLE001 - ghi lai
                        errors.append(exc)

                prune_thread = threading.Thread(
                    target=_run_prune, daemon=True)
                prune_thread.start()
                try:
                    if not read_done.wait(timeout=10):
                        failed_rounds.append(
                            (round_no, "prune khong cham seam trong 10 s",
                             errors))
                        continue
                    append_thread = threading.Thread(
                        target=lambda: ctx.append_entries(
                            "bot-a", [_entry("race-%03d" % i,
                                             sent_at=fresh_ts)
                                      for i in range(20)]),
                        daemon=True)
                    append_thread.start()
                    time.sleep(0.3)
                    release.set()
                    prune_thread.join(timeout=10)
                    append_thread.join(timeout=10)
                    if prune_thread.is_alive():
                        failed_rounds.append(
                            (round_no, "prune treo qua 10 s", errors))
                        continue
                    if append_thread.is_alive():
                        failed_rounds.append(
                            (round_no, "append treo qua 10 s", errors))
                        continue
                    if errors:
                        failed_rounds.append(
                            (round_no, "prune loi: %r" % (errors,), None))
                        continue
                    text = path.read_text(encoding="utf-8")
                    missing_file = [
                        "race-%03d" % i for i in range(20)
                        if "race-%03d" % i not in text]
                    known = ctx._known_keys.get("bot-a", set())
                    missing_keys = [
                        "race-%03d" % i for i in range(20)
                        if "race-%03d" % i not in known]
                    if missing_file or missing_keys:
                        failed_rounds.append(
                            (round_no,
                             "mat khoi file: %s; mat khoi _known_keys: %s"
                             % (missing_file, missing_keys), None))
                finally:
                    release.set()
        self.assertEqual(failed_rounds, [])

    def test_prune_resyncs_known_keys(self):
        # G4/D-G4-3: prune cat dong cu -> key dong cu phai bien khoi
        # _known_keys, dong moi con; append lai key cu duoc chap nhan.
        with tempfile.TemporaryDirectory() as tmp:
            root, ctx = _make_prune_ctx(tmp)
            now = datetime.now(timezone.utc)
            old_ts = (now - timedelta(days=40)).isoformat()
            fresh_ts = (now - timedelta(days=1)).isoformat()
            accepted, _dup = ctx.append_entries("bot-a", [
                _entry("old-key", sent_at=old_ts),
                _entry("new-key", sent_at=fresh_ts)])
            self.assertEqual(accepted, 2)
            self.assertIn("old-key", ctx._known_keys["bot-a"])
            ctx.prune_all(now=now)
            self.assertNotIn("old-key", ctx._known_keys["bot-a"])
            self.assertIn("new-key", ctx._known_keys["bot-a"])
            text = receiver.replies_path(root, "bot-a").read_text(
                encoding="utf-8")
            self.assertNotIn("old-key", text)
            self.assertIn("new-key", text)
            accepted, duplicates = ctx.append_entries(
                "bot-a", [_entry("old-key", sent_at=fresh_ts)])
            self.assertEqual((accepted, duplicates), (1, 0))

    def test_prune_twice_in_a_row_stable(self):
        # G4: prune lan 2 ngay sau lan 1: cut=0 (file khong doi theo
        # hash), _known_keys khong doi.
        with tempfile.TemporaryDirectory() as tmp:
            root, ctx = _make_prune_ctx(tmp)
            now = datetime.now(timezone.utc)
            path = receiver.replies_path(root, "bot-a")
            _write_replies(path, 200, now)
            fresh_ts = (now - timedelta(days=1)).isoformat()
            ctx.append_entries("bot-a", [_entry("seed-key",
                                                sent_at=fresh_ts)])
            ctx.prune_all(now=now)
            text1 = path.read_text(encoding="utf-8")
            self.assertNotIn("old-000", text1)
            self.assertIn("fresh-0", text1)
            self.assertIn("seed-key", text1)
            keys1 = set(ctx._known_keys["bot-a"])
            self.assertEqual(keys1, {"fresh-0", "seed-key"})
            hash1 = hashlib.sha256(text1.encode("utf-8")).hexdigest()
            ctx.prune_all(now=now)
            text2 = path.read_text(encoding="utf-8")
            self.assertEqual(
                hashlib.sha256(text2.encode("utf-8")).hexdigest(), hash1)
            self.assertEqual(set(ctx._known_keys["bot-a"]), keys1)

    def test_append_during_prune_empty_file(self):
        # G4 (bien): file rong (0 byte) + append song song prune ->
        # khong crash, dong append con nguyen, cut=0 (khong tao file).
        with tempfile.TemporaryDirectory() as tmp:
            root, ctx = _make_prune_ctx(tmp)
            path = receiver.replies_path(root, "bot-a")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
            errors = []
            threads = [
                threading.Thread(target=_guarded(ctx.prune_all, errors),
                                 daemon=True),
                threading.Thread(
                    target=_guarded(
                        lambda: ctx.append_entries(
                            "bot-a", [_entry("k1")]), errors),
                    daemon=True),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertIn("k1", path.read_text(encoding="utf-8"))
            self.assertIn("k1", ctx._known_keys["bot-a"])

    def test_prune_missing_file_with_concurrent_append(self):
        # G4 (bien): chua co file + append song song prune -> append
        # thang (file duoc tao, dong con), prune khong tao file rong,
        # khong crash (bot-b khong co file van khong co file).
        with tempfile.TemporaryDirectory() as tmp:
            root, ctx = _make_prune_ctx(tmp, bot_ids=("bot-a", "bot-b"))
            errors = []
            threads = [
                threading.Thread(target=_guarded(ctx.prune_all, errors),
                                 daemon=True),
                threading.Thread(
                    target=_guarded(
                        lambda: ctx.append_entries(
                            "bot-a", [_entry("k1")]), errors),
                    daemon=True),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            path_a = receiver.replies_path(root, "bot-a")
            self.assertIn("k1", path_a.read_text(encoding="utf-8"))
            self.assertFalse(
                receiver.replies_path(root, "bot-b").exists())

    def test_prune_all_does_not_deadlock(self):
        # G4/NS-01: prune_all + append song song trong thread, timeout
        # 10 s; treo = rot; dong append phai con trong file.
        with tempfile.TemporaryDirectory() as tmp:
            root, ctx = _make_prune_ctx(tmp)
            now = datetime.now(timezone.utc)
            path = receiver.replies_path(root, "bot-a")
            _write_replies(path, 200, now)
            fresh_ts = (now - timedelta(days=1)).isoformat()
            errors = []
            threads = [
                threading.Thread(
                    target=_guarded(
                        lambda: ctx.prune_all(now=now), errors),
                    daemon=True),
                threading.Thread(
                    target=_guarded(
                        lambda: ctx.append_entries(
                            "bot-a", [_entry("dk-%02d" % i,
                                             sent_at=fresh_ts)
                                      for i in range(5)]),
                        errors),
                    daemon=True),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            text = path.read_text(encoding="utf-8")
            for i in range(5):
                self.assertIn("dk-%02d" % i, text)

    def test_load_reply_keys_skips_bad_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "replies.jsonl"
            path.write_text(
                json.dumps({"reply_key": "k1"}) + "\n"
                + "hỏng\n"
                + json.dumps({"no_key": 1}) + "\n"
                + json.dumps({"reply_key": "k2"}) + "\n",
                encoding="utf-8")
            self.assertEqual(receiver.load_reply_keys(path), {"k1", "k2"})
            self.assertEqual(receiver.load_reply_keys(Path(tmp) / "nope"),
                             set())

    def test_restart_reloads_keys_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data" / "bot-a").mkdir(parents=True)
            (root / "data" / "bot-a" / "replies.jsonl").write_text(
                json.dumps(_entry("k1")) + "\n", encoding="utf-8")
            ctx = receiver.ReceiverContext(
                root, [], log_fn=lambda msg: None, min_gap=0)
            accepted, duplicates = ctx.append_entries(
                "bot-a", [_entry("k1"), _entry("k2")])
            self.assertEqual((accepted, duplicates), (1, 1))


class TestResolveSettings(unittest.TestCase):
    def test_defaults(self):
        root, bind, port, networks = receiver.resolve_settings([])
        self.assertEqual(port, 8766)
        self.assertEqual(bind, "0.0.0.0")
        self.assertTrue(networks)

    def test_cli_overrides(self):
        root, bind, port, _ = receiver.resolve_settings(
            ["--root", "/tmp/x", "--port", "9999", "--bind", "127.0.0.1"])
        self.assertEqual(port, 9999)
        self.assertEqual(bind, "127.0.0.1")
        self.assertEqual(str(root), "/tmp/x")


if __name__ == "__main__":
    unittest.main()
