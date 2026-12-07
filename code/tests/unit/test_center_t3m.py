#!/usr/bin/env python3
"""Test chặng T3m (v0.6.0): việc tồn đọng — GC-T3f-01, GC-F01, GC-F02,
GC-E01, GC-E05, GC-G02 + GC-G04 + ĐX-06, ĐX-04 + ĐX-05 + ĐX-07, ĐX-01,
NS-02, lệch T3 (b)(c)(d)(e) + (a) kiểm chứng.

Chạy bằng: python3 -m unittest tests.unit.test_center_t3m
Chuẩn: unittest, stdlib-only, không socket ra ngoài, không secret thật.
"""

import contextlib
import io
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from pc.center import center_store, prune_runner
from pc.ui import ui_app, ui_store
from pc.ui.ui_auth import hash_password
from tests.unit.test_center_t3f import PASSWORD, SettingsUiFixture, _iso

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "muse-side"))
import retry_dead  # noqa: E402
import delivery  # noqa: E402
from reply_outbox import (  # noqa: E402
    append_outbox,
    read_outbox_rows,
)


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _wait_port(port, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            sock = socket.create_connection(("127.0.0.1", port),
                                            timeout=0.5)
            sock.close()
            return True
        except OSError:
            time.sleep(0.1)
    return False


class TestGcT3f01Shutdown(SettingsUiFixture):
    """GC-T3f-01: UI nhận SIGTERM/SIGINT thì thoát ≤5 giây, cổng
    đóng, mã thoát 0 (không treo ở server.shutdown trong handler)."""

    def _spawn_ui(self):
        port = _free_port()
        code_root = Path(__file__).resolve().parents[2]
        env = dict(os.environ)
        proc = subprocess.Popen(
            [sys.executable, "-m", "pc.ui.ui_main",
             "--root", str(self.root), "--port", str(port)],
            cwd=str(code_root), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)
        self.addCleanup(proc.kill)
        self.assertTrue(_wait_port(port), "UI không mở cổng kịp")
        return proc, port

    def test_sigterm_exits_quickly(self):
        proc, port = self._spawn_ui()
        started = time.time()
        proc.send_signal(signal.SIGTERM)
        try:
            code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail("UI treo sau SIGTERM quá 5 giây")
        self.assertLess(time.time() - started, 5)
        self.assertEqual(code, 0)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1)

    def test_sigint_exits_quickly(self):
        proc, port = self._spawn_ui()
        proc.send_signal(signal.SIGINT)
        try:
            code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail("UI treo sau SIGINT quá 5 giây")
        self.assertEqual(code, 0)


class _CenterStoreFixture(unittest.TestCase):
    """Fixture store trung tâm tối thiểu (2 tài khoản tham gia)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "ui-config").mkdir()
        (self.root / "ui-config" / "accounts.json").write_text(
            json.dumps({"version": 1, "accounts": {
                "muse-chinh": {"display_name": "Muse chính",
                              "label": "muse-chinh",
                              "center_participating": True},
                "muse-phu": {"display_name": "Muse phụ",
                            "label": "muse-phu",
                            "center_participating": True}}}),
            encoding="utf-8")
        self.store = center_store.CenterStore(self.root)
        self.now = datetime.now(timezone.utc)

    def _write_events(self, rows):
        path = self.root / "data" / "center" / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                for row in rows), encoding="utf-8")
        (self.root / "data" / "center" / "seq.json").write_text(
            json.dumps({"center_seq": len(rows), "floor_seq": 0}),
            encoding="utf-8")

    def _event_row(self, seq, kind="message", at=None):
        moment = at if at is not None else self.now
        epoch = moment.timestamp() if isinstance(moment, datetime) \
            else moment
        return {"seq": seq, "kind": kind, "at": _iso(epoch),
                "record": {"task_id": "t-x"}}

    def _make_task(self, title="Việc thử", assignees="muse-phu"):
        self._ck = getattr(self, "_ck", 0) + 1
        record, _ = self.store.create_task(
            "muse-chinh", title, "Nội dung việc thử.", "khac",
            assignees, "2026-11-25T10:00:00+07:00",
            "ck-t3m-%d" % self._ck)
        return record

    def _move(self, task_id, to_status, caller, role="assigned_to",
              note=None, key=None):
        key = key or "ck-%s-%s" % (to_status, caller)
        return self.store.change_status(task_id, to_status, caller,
                                        role, note, key)

    def _age_tasks(self, days):
        path = self.root / "data" / "center" / "tasks_state.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        old = _iso((self.now - timedelta(days=days)).timestamp())
        for task in data["tasks"].values():
            task["updated_at"] = old
        path.write_text(json.dumps(data, ensure_ascii=False),
                        encoding="utf-8")


class TestGcF01Rename(_CenterStoreFixture):
    """GC-F01: events_archived -> tasks_archived; file cũ đọc
    tương thích; trong pc/ không còn chỗ nào ghi tên cũ."""

    def test_prune_uses_new_key(self):
        for index in range(3):
            task = self._make_task(title="Việc %d" % index)
            self._move(task["task_id"], "huy", "muse-chinh",
                       role="owner", note="hủy thử")
        rows = self.store.read_events()
        # Su kien cua viec GIU TUOI (khong bi cat); chi 5 tin them
        # gia tuoi 40 ngay -> events_pruned = 5.
        extra = [self._event_row(100 + i,
                                 at=self.now - timedelta(days=40))
                 for i in range(5)]
        all_rows = rows + extra
        for index, row in enumerate(all_rows, start=1):
            row["seq"] = index
        self._write_events(all_rows)
        self._age_tasks(40)
        stats = self.store.prune_all(trigger="manual", now=self.now)
        self.assertEqual(stats["tasks_archived"], 3)
        self.assertEqual(stats["events_pruned"], 5)
        state = center_store.read_prune_state(self.root)
        self.assertNotIn("events_archived",
                         state["last_prune_result"])
        self.assertEqual(state["last_prune_result"]["tasks_archived"], 3)
        self.assertEqual(state["last_prune_result"]["events_pruned"], 5)
        raw = (self.root / "data" / "center"
               / "prune_state.json").read_text(encoding="utf-8")
        self.assertNotIn("events_archived", raw)

    def test_legacy_file_reads_as_tasks_archived(self):
        path = self.root / "data" / "center" / "prune_state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "last_prune_trigger": "manual",
            "last_prune_at": _iso(self.now.timestamp()),
            "last_prune_result": {"events_archived": 3,
                                  "events_pruned": 5}}),
            encoding="utf-8")
        state = center_store.read_prune_state(self.root)
        self.assertEqual(state["last_prune_result"]["tasks_archived"], 3)
        self.assertNotIn("events_archived",
                         state["last_prune_result"])

    def test_no_old_key_left_in_pc_code(self):
        # Ten cu chi duoc phep xuat hien trong ham tuong thich doc file
        # cu (read_prune_state) — khong con cho ghi/doc nao khac.
        # Khoang dong cua ham duoc tim dong (khong ghi cung so dong
        # vi doi khac co the chen them ham phia tren).
        code_root = Path(__file__).resolve().parents[2] / "pc"
        store_path = code_root / "center" / "center_store.py"
        lines = store_path.read_text(encoding="utf-8").splitlines()
        start = next(i for i, line in enumerate(lines)
                     if line.startswith("def read_prune_state("))
        end = next(i for i in range(start + 1, len(lines))
                   if lines[i].startswith("def "))
        hits = []
        for path in sorted(code_root.rglob("*.py")):
            for number, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1):
                if "events_archived" in line:
                    hits.append((str(path), number))
        self.assertTrue(hits, "duong tuong thich phai con ton tai")
        for path, number in hits:
            self.assertTrue(path.endswith("pc/center/center_store.py"),
                            path)
            self.assertTrue(start + 1 <= number <= end,
                            "%s:%d" % (path, number))


class TestGcF02Cursors(_CenterStoreFixture):
    """GC-F02: watermark = min cursor; thiếu cursor -> chỉ cắt theo
    tuổi; cả 3 đường + CLI cho kết quả giống nhau."""

    def _seed_6000(self):
        rows = [self._event_row(seq) for seq in range(1, 6001)]
        self._write_events(rows)

    def _write_fetch_state(self, cursors):
        center = {}
        for account, seq in cursors.items():
            if seq is not None:
                center[account] = {"last_fetch_seq": seq}
        (self.root / "gateway-fetch-state.json").write_text(
            json.dumps({"center": center}), encoding="utf-8")

    def test_watermark_cuts_to_5000(self):
        self._seed_6000()
        self._write_fetch_state({"muse-chinh": 5000, "muse-phu": 5000})
        cursors = center_store.load_center_cursors(self.root)
        self.assertEqual(cursors, {"muse-chinh": 5000,
                                   "muse-phu": 5000})
        stats = self.store.prune_all(trigger="manual", now=self.now,
                                     cursors=cursors)
        self.assertEqual(stats["events_pruned"], 1000)
        self.assertEqual(len(self.store.read_events()), 5000)
        archive = list((self.root / "data" / "center"
                        / "archive").glob("events-*.jsonl"))
        self.assertEqual(len(archive), 1)
        self.assertEqual(len(archive[0].read_text(
            encoding="utf-8").splitlines()), 1000)

    def test_missing_cursor_no_count_cut(self):
        self._seed_6000()
        self._write_fetch_state({"muse-chinh": 5000})
        self.assertIsNone(center_store.load_center_cursors(self.root))
        stats = self.store.prune_all(trigger="manual", now=self.now,
                                     cursors=None)
        self.assertEqual(stats["events_pruned"], 0)
        self.assertEqual(len(self.store.read_events()), 6000)

    def test_runner_and_cli_match_store(self):
        self._seed_6000()
        self._write_fetch_state({"muse-chinh": 5000, "muse-phu": 5000})
        # (a) prune_runner (lich trinh): hom nay la chu nhat -> chay.
        sunday = self.now
        while sunday.weekday() != 6:
            sunday += timedelta(days=1)
        result = prune_runner.run(self.root, now=sunday)
        self.assertTrue(result["ran"], result)
        self.assertEqual(len(self.store.read_events()), 5000)
        # (b) CLI prune voi --cursors-file mac dinh.
        self._seed_6000()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = center_store.main(
                ["--root", str(self.root), "prune"])
        self.assertEqual(code, 0)
        stats = json.loads(out.getvalue())
        self.assertEqual(stats["events_pruned"], 1000)
        self.assertEqual(len(self.store.read_events()), 5000)
        # (c) CLI khi file cursor thieu -> canh bao stderr + chi cat
        # theo tuoi.
        self._seed_6000()
        (self.root / "gateway-fetch-state.json").unlink()
        err = io.StringIO()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = center_store.main(
                ["--root", str(self.root), "prune"])
        self.assertEqual(code, 0)
        self.assertIn("canh bao", err.getvalue())
        self.assertEqual(len(self.store.read_events()), 6000)

    def test_save_file_auto_prune_uses_cursors(self):
        # Duong (c): tu don trong save_file — ha tran kho xuong
        # (mock MAX 2 GB -> 1000 byte) de kich hoat ma khong can
        # ghi 1 GB file that.
        self._seed_6000()
        self._write_fetch_state({"muse-chinh": 5000, "muse-phu": 5000})
        with mock.patch.object(center_store, "MAX_FILE_STORE_BYTES",
                               1000):
            # Lan 1: kho len 850 byte (>= nguong 800) nhung chua don
            # (kiem tra tong TRUOC khi ghi); lan 2: tong >= nguong
            # -> tu don trong save_file.
            self.store.save_file("owner", "lon.bin", b"x" * 850)
            self.store.save_file("owner", "nho.bin", b"y" * 10)
        self.assertEqual(len(self.store.read_events()), 5000)


class TestGcE01Generation(_CenterStoreFixture):
    """GC-E01: dedupe client_key theo "thế hệ" (lần trả lại gần
    nhất); giữ lại sự kiện trả lại chính nó (retry mạng không 400)."""

    def _started_task(self):
        task = self._make_task()
        task_id = task["task_id"]
        self._move(task_id, "da-nhan", "muse-phu")
        self._move(task_id, "dang-lam", "muse-phu")
        return task_id

    def test_same_key_without_return_is_duplicate(self):
        task_id = self._started_task()
        record, dup = self._move(task_id, "da-bao-xong", "muse-phu",
                                 key="ck-x")
        self.assertFalse(dup)
        before = len(self.store.read_events())
        _record, dup = self._move(task_id, "da-bao-xong", "muse-phu",
                                  key="ck-x")
        self.assertTrue(dup)
        self.assertEqual(len(self.store.read_events()), before)

    def test_same_key_after_return_is_new(self):
        task_id = self._started_task()
        self._move(task_id, "da-bao-xong", "muse-phu", key="ck-x")
        self._move(task_id, "dang-lam", "muse-chinh", role="owner",
                   note="Trả lại: làm chưa đạt", key="ck-tra")
        before = len(self.store.read_events())
        _record, dup = self._move(task_id, "da-bao-xong", "muse-phu",
                                  key="ck-x")
        self.assertFalse(dup)
        self.assertEqual(len(self.store.read_events()), before + 1)

    def test_return_retry_itself_is_duplicate(self):
        # Retry mang cua chinh lan tra lai (cung key, seq == the he)
        # phai tra duplicate, khong 400 bad_transition.
        task_id = self._started_task()
        self._move(task_id, "da-bao-xong", "muse-phu", key="ck-x")
        _record, dup = self._move(task_id, "dang-lam", "muse-chinh",
                                  role="owner", note="Trả lại: làm chưa đạt",
                                  key="ck-tra")
        self.assertFalse(dup)
        before = len(self.store.read_events())
        _record, dup = self._move(task_id, "dang-lam", "muse-chinh",
                                  role="owner", note="Trả lại: làm chưa đạt",
                                  key="ck-tra")
        self.assertTrue(dup)
        self.assertEqual(len(self.store.read_events()), before)

    def test_same_key_different_status_conflicts(self):
        task_id = self._started_task()
        self._move(task_id, "da-bao-xong", "muse-phu", key="ck-x")
        with self.assertRaises(center_store.CenterError) as ctx:
            self._move(task_id, "dang-lam", "muse-phu", key="ck-x")
        self.assertEqual(ctx.exception.http_status, 409)
        self.assertEqual(ctx.exception.error, "client_key_conflict")

class TestGcE05DueChange(SettingsUiFixture):
    """GC-E05: nút "Đổi hạn" chỉ chủ nhân; đổi hạn ghi history +
    audit; hạn sai -> 400, không ghi gì."""

    def _make_task(self, due="2026-11-28T10:00:00+07:00"):
        record, _ = self.store.create_task(
            "muse-chinh", "Việc thử", "Nội dung việc thử.", "khac",
            "muse-phu", due, "ck-due-%s" % due)
        return record

    def _task(self, task_id):
        return self.store.get_task(task_id)

    def _future_due(self, days=7):
        # Moc han tuong lai tinh tuong doi theo thoi diem chay
        # (khong ghim ngay cung de test khong het han theo thoi gian).
        tz = timezone(timedelta(hours=7))
        return datetime.now(tz) + timedelta(days=days)

    def test_change_due_via_api_route(self):
        task = self._make_task()
        task_id = task["task_id"]
        session_cookie, csrf = self.login()
        html = self.get("/center/tasks/%s" % task_id,
                        session_cookie).body.decode()
        self.assertIn("Đổi hạn", html)
        new_due = self._future_due().strftime("%Y-%m-%dT%H:%M")
        resp = self.post("/api/tasks/%s/due" % task_id, session_cookie,
                         csrf, {"due_at": new_due})
        self.assertEqual(resp.status, 302, resp.body[:300])
        updated = self._task(task_id)
        self.assertTrue(updated["due_at"].startswith(new_due))
        actions = [entry.get("action") for entry in updated["history"]]
        self.assertIn("doi-han", actions)
        entry = [e for e in updated["history"]
                 if e.get("action") == "doi-han"][0]
        self.assertEqual(entry["old_due_at"], "2026-11-28T10:00:00+07:00")
        self.assertTrue(entry["new_due_at"].startswith(new_due))
        self.assertEqual(entry["by"], "owner")
        audits = [a for a in self.audit_entries()
                  if a["action"] == "center_task_due_changed"]
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["task_id"], task_id)

    def test_overdue_chip_disappears_after_change(self):
        task = self._make_task()
        task_id = task["task_id"]
        # Gia han ve qua khu (qua truc tiep tasks_state) de viec
        # thanh "Qua han" truoc khi doi.
        path = self.root / "data" / "center" / "tasks_state.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["tasks"][task_id]["due_at"] = "2026-11-19T10:00:00+07:00"
        path.write_text(json.dumps(data, ensure_ascii=False),
                        encoding="utf-8")
        session_cookie, csrf = self.login()
        html = self.get("/center/tasks/%s" % task_id,
                        session_cookie).body.decode()
        self.assertIn("Quá hạn", html)
        resp = self.post("/api/tasks/%s/due" % task_id, session_cookie,
                         csrf, {"due_at": self._future_due().strftime(
                             "%Y-%m-%dT%H:%M")})
        self.assertEqual(resp.status, 302)
        html = self.get("/center/tasks/%s" % task_id,
                        session_cookie).body.decode()
        self.assertNotIn("Quá hạn", html)

    def test_invalid_due_keeps_old_and_no_audit(self):
        task = self._make_task()
        task_id = task["task_id"]
        session_cookie, csrf = self.login()
        for bad in ("2020-01-01T10:00", "khong-phai-ngay", ""):
            resp = self.post("/api/tasks/%s/due" % task_id,
                             session_cookie, csrf, {"due_at": bad})
            self.assertEqual(resp.status, 400, bad)
        self.assertEqual(self._task(task_id)["due_at"],
                         "2026-11-28T10:00:00+07:00")
        self.assertEqual(self.audit_entries(), [])

    def test_no_due_only_edit_form_due_field(self):
        # (P2-3, 07/12/2026) Viec chua co han khong con nut "Dat
        # han" rieng: dat han qua o "Han xong" (trong) trong form
        # "Sua viec" — van khong co link "Doi han" (chi hien khi
        # da co han).
        record = self._make_task()
        # Xoa han truc tiep o tasks_state (create_task bat buoc co
        # han) de co viec chua co han.
        path = self.root / "data" / "center" / "tasks_state.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["tasks"][record["task_id"]]["due_at"] = None
        path.write_text(json.dumps(data, ensure_ascii=False),
                        encoding="utf-8")
        session_cookie, _csrf = self.login()
        html = self.get("/center/tasks/%s" % record["task_id"],
                        session_cookie).body.decode()
        self.assertNotIn("Đặt hạn", html)
        self.assertNotIn("Đổi hạn", html)
        self.assertNotIn("/center/tasks/%s/due" % record["task_id"],
                         html)
        self.assertIn('id="center-edit-due"', html)
        self.assertIn('name="due_at" value=""', html)

    def test_receiver_path_keeps_due_already_set(self):
        task = self._make_task()
        with self.assertRaises(center_store.CenterError) as ctx:
            self.store.set_task_due(task["task_id"],
                                    self._future_due().isoformat())
        self.assertEqual(ctx.exception.http_status, 400)
        self.assertEqual(ctx.exception.error, "due_already_set")


class TestSettingsIntPct(SettingsUiFixture):
    """ĐX-06 + GC-G02 + GC-G04: 1 câu lỗi số nguyên ở cả 2 form;
    form cảnh báo trống -> 400 rõ; version giữ nguyên; ngưỡng
    [0.5, 0.95] ở 1 nguồn hằng số."""

    def test_non_integer_rejected_both_forms(self):
        session_cookie, csrf = self.login()
        for form in ({"prune_retention_days": "80.5"},
                     {"prune_retention_days": "abc"},
                     {"quota_warn_pct": "80.5"},
                     {"quota_warn_pct": "abc"}):
            path = ("/api/settings/alerts" if "quota_warn_pct" in form
                    else "/api/settings/center")
            resp = self.post(path, session_cookie, csrf, form)
            self.assertEqual(resp.status, 400, form)
            self.assertIn("Chỉ nhập số nguyên, ví dụ 80",
                          resp.body.decode(), form)
        self.assertEqual(self.audit_entries(), [])

    def test_alerts_empty_form_reports_missing(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/alerts", session_cookie, csrf, {})
        self.assertEqual(resp.status, 400)
        self.assertIn("chưa nhập ngưỡng", resp.body.decode())
        self.assertEqual(self.audit_entries(), [])
        resp = self.post("/api/settings/alerts", session_cookie, csrf,
                         {"quota_warn_pct": ""})
        self.assertEqual(resp.status, 400)
        self.assertIn("chưa nhập ngưỡng", resp.body.decode())

    def test_valid_80_writes_one_audit_line(self):
        (self.root / "ui-config" / "alert_settings.json").write_text(
            json.dumps({"version": 1, "quota_warn_fraction": 0.7}),
            encoding="utf-8")
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/alerts", session_cookie, csrf,
                         {"quota_warn_pct": "80"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(len(self.audit_entries()), 1)
        self.assertEqual(ui_store.load_alert_settings(self.root), 0.8)

    def test_quota_estimate_bounds(self):
        # used=2700/3000 = 90%: 0.96/1.0 (ngoai [0.5, 0.95]) phai ve
        # mac dinh 0.8 -> warn True; 0.95 giu nguyen -> warn False.
        # used=1600: 0.5 giu nguyen -> threshold 1500 -> warn True
        # (neu ve 0.8 thi threshold 2400 -> False).
        high = {"month_received": 2700, "month_sent": 0}
        for bad in (0.96, 1.0):
            self.assertTrue(ui_store.quota_estimate_from_counters(
                high, "zalo", warn_fraction=bad)["warn"], bad)
        self.assertFalse(ui_store.quota_estimate_from_counters(
            high, "zalo", warn_fraction=0.95)["warn"])
        low = {"month_received": 1600, "month_sent": 0}
        self.assertTrue(ui_store.quota_estimate_from_counters(
            low, "zalo", warn_fraction=0.5)["warn"])
        self.assertEqual(ui_store.QUOTA_WARN_FRACTION_MIN, 0.5)
        self.assertEqual(ui_store.QUOTA_WARN_FRACTION_MAX, 0.95)

    def test_version_kept_not_reset_to_1(self):
        (self.root / "ui-config" / "alert_settings.json").write_text(
            json.dumps({"version": 2, "quota_warn_fraction": 0.7}),
            encoding="utf-8")
        ui_store.save_alert_settings(
            self.root, {"quota_warn_fraction": 0.75})
        raw = json.loads((self.root / "ui-config"
                          / "alert_settings.json").read_text(
                              encoding="utf-8"))
        self.assertEqual(raw["version"], 2)
        (self.root / "ui-config" / "center.json").write_text(
            json.dumps({"version": 2, "prune_day": "sat"}),
            encoding="utf-8")
        center_store.save_center_config(
            self.root, {"prune_day": "sun"})
        raw = json.loads((self.root / "ui-config" / "center.json")
                         .read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 2)

    def test_version_defaults_to_1_when_missing(self):
        ui_store.save_alert_settings(
            self.root, {"quota_warn_fraction": 0.75})
        raw = json.loads((self.root / "ui-config"
                          / "alert_settings.json").read_text(
                              encoding="utf-8"))
        self.assertEqual(raw["version"], 1)
        center_store.save_center_config(self.root, {"prune_day": "sun"})
        raw = json.loads((self.root / "ui-config" / "center.json")
                         .read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 1)


class TestSettingsAnchors(SettingsUiFixture):
    """ĐX-04 + ĐX-05 + ĐX-07: neo kết quả dọn + mục lục + redirect
    về neo nhóm; kiểm 360px mục lục."""

    def test_prune_now_redirects_to_result_anchor(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/prune-now", session_cookie, csrf, {})
        self.assertEqual(resp.status, 302)
        self.assertTrue(resp.headers["Location"].endswith(
            "/settings#ket-qua-don"))

    def test_settings_has_toc_and_unique_anchors(self):
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertEqual(html.count('id="ket-qua-don"'), 1)
        toc = re.search(r'<p class="toc">(.*?)</p>', html, re.S)
        self.assertIsNotNone(toc, "thieu muc luc")
        links = re.findall(r'href="(#[^"]+)"', toc.group(1))
        # (Link chung 21/11 — D-LC-16/S-13: mục lục nay co 7 link,
        # them "#nhom-link-chung" cuoi cung.)
        self.assertEqual(links, ["#nhom-don-dep", "#nhom-file",
                                 "#nhom-qua-han", "#nhom-canh-bao",
                                 "#nhom-giao-dien", "#nhom-dong-bo",
                                 "#nhom-link-chung"])
        for anchor in links + ["#ket-qua-don"]:
            anchor_id = anchor[1:]
            self.assertEqual(html.count('id="%s"' % anchor_id), 1,
                             anchor)

    def test_save_redirects_to_group_anchor(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"prune_retention_days": "60"})
        self.assertEqual(resp.status, 302)
        self.assertTrue(resp.headers["Location"].endswith(
            "/settings#nhom-don-dep"))
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"overdue_severe_hours": "48"})
        self.assertEqual(resp.status, 302)
        self.assertTrue(resp.headers["Location"].endswith(
            "/settings#nhom-qua-han"))
        resp = self.post("/api/settings/alerts", session_cookie, csrf,
                         {"quota_warn_pct": "80"})
        self.assertEqual(resp.status, 302)
        self.assertTrue(resp.headers["Location"].endswith(
            "/settings#nhom-canh-bao"))

    def test_error_keeps_400_no_redirect(self):
        session_cookie, csrf = self.login()
        resp = self.post("/api/settings/center", session_cookie, csrf,
                         {"prune_retention_days": "abc"})
        self.assertEqual(resp.status, 400)
        self.assertNotIn("Location", resp.headers)

    def test_toc_fits_360px(self):
        from PIL import ImageFont
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/liberation/"
            "LiberationSans-Regular.ttf", 17)
        budget = 360 - 20
        for label in ("1. Dọn dẹp · 2. File · 3. Việc quá hạn · "
                      "4. Cảnh báo · 5. Giao diện · 6. Đồng bộ",):
            # Muc luc duoc phep xuong dong (link thuong, khong form/
            # JS); moi link rieng phai vua khung 340px.
            for part in ("1. Dọn dẹp", "2. File", "3. Việc quá hạn",
                         "4. Cảnh báo", "5. Giao diện", "6. Đồng bộ"):
                self.assertLessEqual(font.getlength(part), budget, part)
        session_cookie, _ = self.login()
        html = self.get("/settings", session_cookie).body.decode()
        self.assertIn('class="toc"', html)
        self.assertIn('name="viewport"', html)


class TestDx01StorageWarning(SettingsUiFixture):
    """ĐX-01: cảnh báo kho trên khung chat (tính 1 lần mỗi lần
    render trang, không nằm trong fragment polling).

    (T3i) Khung chat đã rời sang tab Chat riêng nên dòng cảnh
    báo nay render ở tab Chat (theo đúng frag-06 §1.3: dòng này
    chuyển theo sang tab Chat khi T3i tách tab)."""

    def _seed_store_bytes(self, size):
        # Ha tran kho xuong (mock MAX 2 GB -> 1000 byte) de do %.
        self._max_patch = mock.patch.object(
            center_store, "MAX_FILE_STORE_BYTES", 1000)
        self._max_patch.start()
        self.addCleanup(self._max_patch.stop)
        if size:
            self.store.save_file("owner", "f.bin", b"x" * size)

    def _chat_html(self):
        session_cookie, _ = self.login()
        return self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()

    def test_warn_at_85_percent(self):
        self._seed_store_bytes(850)
        html = self._chat_html()
        self.assertEqual(html.count("Kho file đã dùng 85%"), 1)
        self.assertIn('href="/settings#ket-qua-don"', html)
        self.assertIn("Dọn ngay", html)

    def test_no_warn_at_79_percent(self):
        self._seed_store_bytes(790)
        self.assertNotIn("Kho file đã dùng", self._chat_html())

    def test_warn_disappears_when_threshold_raised(self):
        self._seed_store_bytes(850)
        self.assertIn("Kho file đã dùng 85%", self._chat_html())
        center_store.save_center_config(
            self.root, {"prune_near_full_fraction": 0.9})
        self.assertNotIn("Kho file đã dùng", self._chat_html())

    def test_warn_not_in_chat_fragment(self):
        # Dong canh bao chi o HTML tinh, khong lap lai moi 5 giay
        # trong fragment polling.
        self._seed_store_bytes(850)
        session_cookie, _ = self.login()
        frag = self.get("/fragments/center-chat",
                        session_cookie).body.decode()
        self.assertNotIn("Kho file đã dùng", frag)

    def test_warn_fits_360px(self):
        # Dong canh bao la <p> thuong (duoc phep xuong dong) — kiem
        # la khong co khoi co dinh nao tran khung: tu dai nhat va
        # link "Don ngay" deu vua 340px; khong co style width px co
        # dinh trong trang.
        from PIL import ImageFont
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/liberation/"
            "LiberationSans-Regular.ttf", 17)
        budget = 360 - 20
        line = "Kho file đã dùng 85% — nên dọn trước khi gửi file lớn"
        for word in line.split() + ["Dọn ngay"]:
            self.assertLessEqual(font.getlength(word), budget, word)
        self._seed_store_bytes(850)
        html = self._chat_html()
        self.assertIn('<p class="error">Kho file đã dùng 85%', html)
        self.assertNotRegex(html, r'style="[^"]*width:\s*\d+px')

class TestNs02DeadLettersUi(SettingsUiFixture):
    """NS-02 (UI): liệt kê thư chết + nút gửi lại / gửi lại tất
    cả; chỉ thử lại thư còn dead; lần thử hỏng -> số lần +1."""

    def _seed_dead(self, rows):
        path = self.root / "data" / "bot-a" / "replies.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                for row in rows), encoding="utf-8")

    def _dead_row(self, key, text, error="RETRYABLE_NETWORK",
                  chat="Chat 1", status="dead", retry_of=None):
        return {"reply_key": key, "bot_id": "bot-a", "chat_id": "c1",
                "chat_title": chat,
                "in_reply_to_event_key": "e-%s" % key,
                "sent_at": _iso(self.now), "status": status,
                "message_id": None, "kind": "text",
                "text_full": text, "caption": None,
                "error_class": error, "retry_count": 6,
                "group_id": None, "retry_of": retry_of}

    def _detail_html(self):
        session_cookie, _ = self.login()
        return self.get("/bots/bot-a", session_cookie).body.decode()

    def _requests(self):
        path = self.root / "data" / "bot-a" / "retry_dead_requests.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def test_lists_two_dead_letters_with_retry_all(self):
        self._seed_dead([
            self._dead_row("k1", "Tin chết một"),
            self._dead_row("k2", "Tin chết hai",
                           error="CHAT_GONE", chat="Chat 2"),
        ])
        html = self._detail_html()
        self.assertIn("Thư chết", html)
        self.assertIn("Tin chết một", html)
        self.assertIn("Tin chết hai", html)
        self.assertIn("Lỗi mạng", html)
        self.assertIn("bot đã bị gỡ", html)
        self.assertEqual(html.count(">Gửi lại</button>"), 2)
        self.assertIn("Gửi lại tất cả", html)
        self.assertIn("Đã thử lại 0 lần", html)

    def test_empty_dead_letters(self):
        html = self._detail_html()
        self.assertIn("Không có thư chết.", html)
        self.assertNotIn("Gửi lại tất cả", html)

    def test_retry_one_writes_request_and_audit(self):
        self._seed_dead([self._dead_row("k1", "Tin chết một"),
                         self._dead_row("k2", "Tin chết hai")])
        session_cookie, csrf = self.login()
        resp = self.post("/api/bots/bot-a/retry-dead", session_cookie,
                         csrf, {"reply_key": "k1"})
        self.assertEqual(resp.status, 302)
        self.assertTrue(resp.headers["Location"].endswith("/bots/bot-a"))
        requests = self._requests()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["reply_key"], "k1")
        self.assertEqual(requests[0]["seq"], 1)
        self.assertEqual(len(requests[0]["new_reply_key"]), 32)
        self.assertNotIn("Tin chết một",
                         json.dumps(requests[0], ensure_ascii=False))
        audits = [a for a in self.audit_entries()
                  if a["action"] == "bot_retry_dead"]
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["before"], "k1")
        self.assertEqual(audits[0]["after"],
                         requests[0]["new_reply_key"])
        self.assertEqual(audits[0]["bot_id"], "bot-a")

    def test_retry_all_writes_one_request_per_letter(self):
        self._seed_dead([self._dead_row("k1", "Tin một"),
                         self._dead_row("k2", "Tin hai")])
        session_cookie, csrf = self.login()
        resp = self.post("/api/bots/bot-a/retry-dead", session_cookie,
                         csrf, {"retry_all": "1"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(len(self._requests()), 2)
        self.assertEqual(len([a for a in self.audit_entries()
                              if a["action"] == "bot_retry_dead"]), 2)

    def test_second_click_after_success_sends_nothing(self):
        self._seed_dead([self._dead_row("k1", "Tin chết một")])
        session_cookie, csrf = self.login()
        self.post("/api/bots/bot-a/retry-dead", session_cookie, csrf,
                  {"reply_key": "k1"})
        self.assertEqual(len(self._requests()), 1)
        # Gia lap phia Muse: lan thu da gui thanh cong.
        self._seed_dead([
            self._dead_row("k1", "Tin chết một"),
            self._dead_row("k1r", "Tin chết một", status="sent",
                           retry_of="k1"),
        ])
        html = self._detail_html()
        self.assertIn("Không có thư chết.", html)
        resp = self.post("/api/bots/bot-a/retry-dead", session_cookie,
                         csrf, {"reply_key": "k1"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(len(self._requests()), 1)
        self.assertEqual(len([a for a in self.audit_entries()
                              if a["action"] == "bot_retry_dead"]), 1)

    def test_failed_retry_returns_with_count_plus_one(self):
        self._seed_dead([self._dead_row("k1", "Tin chết một")])
        # Gia lap lan thu moi hong han: dong chet moi tro ve goc.
        self._seed_dead([
            self._dead_row("k1", "Tin chết một"),
            self._dead_row("k1r", "Tin chết một", error="RATE_LIMITED",
                           retry_of="k1"),
        ])
        html = self._detail_html()
        self.assertEqual(html.count(">Gửi lại</button>"), 1)
        self.assertIn("Đã thử lại 1 lần", html)
        self.assertIn("Bị giới hạn gửi", html)
        # Van bam gui lai duoc (khong gioi han cung — Q-V060-36).
        session_cookie, csrf = self.login()
        resp = self.post("/api/bots/bot-a/retry-dead", session_cookie,
                         csrf, {"reply_key": "k1"})
        self.assertEqual(resp.status, 302)
        self.assertEqual(len(self._requests()), 1)

    def test_retry_requires_csrf_and_known_bot(self):
        self._seed_dead([self._dead_row("k1", "Tin chết một")])
        session_cookie, _ = self.login()
        resp = self.post_no_csrf("/api/bots/bot-a/retry-dead",
                                 session_cookie, {"reply_key": "k1"})
        self.assertEqual(resp.status, 403)
        self.assertEqual(self._requests(), [])
        session_cookie, csrf = self.login()
        resp = self.post("/api/bots/bot-khong-co/retry-dead",
                         session_cookie, csrf, {"reply_key": "k1"})
        self.assertEqual(resp.status, 404)


class TestNs02RetryDeadMuse(unittest.TestCase):
    """NS-02 (phía Muse): xử lý yêu cầu gửi lại — queued /
    already_sent / not_found / invalid; chống gửi trùng."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bot = "bot-a"
        self.logs = []
        self._outbox_row("k1", "dead")

    def _outbox_row(self, key, status, retry_of=None, text="xin chào"):
        append_outbox(self.root, self.bot, {
            "reply_key": key, "bot_id": self.bot, "chat_id": "c1",
            "chat_title": "Chat 1", "in_reply_to_event_key": "e1",
            "sent_at": "2026-11-20T10:00:00+07:00", "status": status,
            "message_id": None, "kind": "text", "text_full": text,
            "caption": None, "error_class": "RETRYABLE_NETWORK",
            "retry_count": 6, "group_id": None, "retry_of": retry_of})

    def _request(self, request_id, reply_key, new_key):
        return {"request_id": request_id, "reply_key": reply_key,
                "new_reply_key": new_key}

    def test_queued_creates_delivery_with_retry_of(self):
        results = retry_dead.process_requests(
            self.root, self.bot,
            [self._request("r1", "k1", "n" * 32)],
            log_fn=self.logs.append)
        self.assertEqual(results[0]["result"], "queued")
        self.assertEqual(results[0]["new_reply_key"], "n" * 32)
        entry = delivery.get_entry(self.root, self.bot, "n" * 32)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["retry_of"], "k1")
        self.assertEqual(entry["text"], "xin chào")
        self.assertEqual(entry["chat_id"], "c1")

    def test_already_sent_skips_without_new_delivery(self):
        self._outbox_row("k1r", "sent", retry_of="k1")
        results = retry_dead.process_requests(
            self.root, self.bot,
            [self._request("r1", "k1", "n" * 32)],
            log_fn=self.logs.append)
        self.assertEqual(results[0]["result"], "already_sent")
        self.assertEqual(results[0]["new_reply_key"], "k1r")
        self.assertIsNone(delivery.get_entry(self.root, self.bot,
                                             "n" * 32))

    def test_not_found_and_invalid(self):
        results = retry_dead.process_requests(
            self.root, self.bot,
            [self._request("r1", "khong-co", "n" * 32),
             {"request_id": "r2", "reply_key": "k1"},
             self._request("r3", "k1", "m" * 32)],
            log_fn=self.logs.append)
        self.assertEqual([r["result"] for r in results],
                         ["not_found", "invalid", "queued"])

    def test_same_request_processed_once(self):
        first = retry_dead.process_requests(
            self.root, self.bot,
            [self._request("r1", "k1", "n" * 32)],
            log_fn=self.logs.append)
        second = retry_dead.process_requests(
            self.root, self.bot,
            [self._request("r1", "k1", "n" * 32)],
            log_fn=self.logs.append)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(len(delivery.load_queue(self.root, self.bot)), 1)

    def test_outbox_row_keeps_retry_of(self):
        self._outbox_row("k2", "dead")
        rows = read_outbox_rows(self.root, self.bot)
        self.assertEqual(rows[0]["retry_of"], None)
        retry_dead.process_requests(
            self.root, self.bot,
            [self._request("r1", "k2", "n" * 32)],
            log_fn=self.logs.append)
        # Gia lap Sender ghi outbox cho lan thu: retry_of duoc giu.
        from sender import Sender
        sender = Sender(self.root, token_provider=lambda b: "x")
        entry = delivery.get_entry(self.root, self.bot, "n" * 32)
        sender._write_outbox(self.bot, entry, "dead",
                             error_class="RATE_LIMITED")
        rows = read_outbox_rows(self.root, self.bot)
        retry_row = [r for r in rows if r["reply_key"] == "n" * 32][0]
        self.assertEqual(retry_row["retry_of"], "k2")


class TestNs02GatewayAndFetcher(unittest.TestCase):
    """NS-02 (đường vận chuyển, quyết D11 (b)): endpoint gateway
    mới + fetcher kéo mỗi chu kỳ."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        (self.root / "secrets" / "bot-a.queue_secret").write_text(
            "TEST-SECRET-A\n", encoding="utf-8")
        (self.root / "registry.json").write_text(
            json.dumps({"version": 1, "bots": {
                "bot-a": {"bot_id": "bot-a", "platform": "zalo",
                          "display_name": "Bot A", "enabled": True}}}),
            encoding="utf-8")
        (self.root / "data" / "bot-a").mkdir(parents=True)

    def _write_requests(self, rows):
        path = self.root / "data" / "bot-a" / "retry_dead_requests.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n"
                                for row in rows), encoding="utf-8")

    def _serve(self):
        import threading
        from pc.gateway import gateway_main
        ctx = gateway_main.GatewayContext(
            self.root,
            gateway_main.parse_cidrs(gateway_main.DEFAULT_ALLOW_CIDRS),
            log_fn=lambda *a: None)
        server = gateway_main.make_server(ctx, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        return "http://127.0.0.1:%d" % server.server_address[1]

    def _get(self, base, path, secret=None):
        import urllib.request
        import urllib.error
        req = urllib.request.Request(base + path, method="GET")
        if secret is not None:
            req.add_header("Authorization", "Bearer %s" % secret)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_gateway_serves_retry_dead(self):
        self._write_requests([
            {"seq": 1, "request_id": "r1", "reply_key": "k1",
             "new_reply_key": "n1"},
            {"seq": 2, "request_id": "r2", "reply_key": "k2",
             "new_reply_key": "n2"},
        ])
        base = self._serve()
        status, body = self._get(
            base, "/v1/bots/bot-a/retry-dead?since=0&limit=100",
            secret="TEST-SECRET-A")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["requests"]), 2)
        self.assertEqual(body["latest_seq"], 2)
        status, body = self._get(
            base, "/v1/bots/bot-a/retry-dead?since=1&limit=100",
            secret="TEST-SECRET-A")
        self.assertEqual(status, 200)
        self.assertEqual([r["seq"] for r in body["requests"]], [2])
        self.assertNotIn("text_full", json.dumps(body))

    def test_gateway_retry_dead_auth_and_params(self):
        base = self._serve()
        status, _ = self._get(base, "/v1/bots/bot-a/retry-dead",
                              secret="SAI")
        self.assertEqual(status, 401)
        status, _ = self._get(base, "/v1/bots/bot-a/retry-dead")
        self.assertEqual(status, 401)
        status, _ = self._get(
            base, "/v1/bots/bot-a/retry-dead?since=abc",
            secret="TEST-SECRET-A")
        self.assertEqual(status, 400)
        status, _ = self._get(
            base, "/v1/bots/bot-khong-co/retry-dead",
            secret="TEST-SECRET-A")
        self.assertEqual(status, 404)

    def test_fetcher_pulls_and_advances_cursor(self):
        import fetcher
        root = Path(self.tmp.name)
        append_outbox(root, "bot-a", {
            "reply_key": "k1", "bot_id": "bot-a", "chat_id": "c1",
            "chat_title": "Chat 1", "in_reply_to_event_key": "e1",
            "sent_at": "2026-11-20T10:00:00+07:00", "status": "dead",
            "message_id": None, "kind": "text", "text_full": "xin chào",
            "caption": None, "error_class": "RETRYABLE_NETWORK",
            "retry_count": 6, "group_id": None, "retry_of": None})

        class _Resp:
            def __init__(self, body):
                self.status = 200
                self._body = body

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _Opener:
            def __init__(self, body):
                self.body = body

            def open(self, request, timeout=None):
                return _Resp(self.body)

        body = json.dumps({
            "requests": [{"request_id": "r1", "reply_key": "k1",
                          "new_reply_key": "n" * 32}],
            "latest_seq": 7}).encode("utf-8")
        logs = []
        count = fetcher._fetch_retry_dead(
            _Opener(body), root, "bot-a",
            {"endpoint": "http://127.0.0.1:9", "secret": "x"},
            logs.append, None)
        self.assertEqual(count, 1)
        self.assertIsNotNone(delivery.get_entry(root, "bot-a", "n" * 32))
        cursor = fetcher.load_cursor(
            fetcher._retry_dead_cursor_path(root, "bot-a"))
        self.assertEqual(cursor, 7)
        # Keo lai cung dot: processed -> khong tao them.
        count = fetcher._fetch_retry_dead(
            _Opener(body), root, "bot-a",
            {"endpoint": "http://127.0.0.1:9", "secret": "x"},
            logs.append, None)
        self.assertEqual(count, 0)
        self.assertEqual(len(delivery.load_queue(root, "bot-a")), 1)

class TestCollapsedNodeSummariesT3m(SettingsUiFixture):
    """Lệch T3 (b): đóng hết 13 node -> mỗi node đều hiện tóm tắt
    khác rỗng; 2 node lịch sử theo đúng mẫu "N dòng gần nhất ·
    mới nhất HH:MM"; log tai nghe giữ "50 dòng cuối"."""

    def setUp(self):
        super().setUp()
        from tests.unit.test_ui_center_t3 import CenterFixture
        # Dung them fixture CenterFixture (bot-b + log_fn dem) cho
        # trang chi tiet day du.
        self.center_fixture = CenterFixture()
        self.center_fixture.setUp()
        self.addCleanup(self.center_fixture.tmp.cleanup)
        self.root = self.center_fixture.root
        self.app = self.center_fixture.app
        self.now = self.center_fixture.now

    def login(self):
        return self.center_fixture.login()

    def get(self, path, session_cookie, query=None):
        return self.center_fixture.get(path, session_cookie,
                                       query=query)

    def _queue_row(self, seq):
        return {"seq": seq, "event_id": "m%d" % seq,
                "received_at": _iso(self.now - 60),
                "record": {"schema_version": 1, "bot_id": "bot-a",
                           "platform": "zalo",
                           "platform_event_id": str(seq),
                           "event_id": "m%d" % seq, "kind": "message",
                           "chat_id": "chat-1", "sender_id": "s1",
                           "text": "tin %d" % seq, "raw": {}}}

    def _seed(self):
        self.center_fixture.write_queue(
            "bot-a", [self._queue_row(1), self._queue_row(2)])
        (self.root / "data" / "bot-a" / "replies.jsonl").write_text(
            json.dumps({"reply_key": "r1", "bot_id": "bot-a",
                        "chat_id": "chat-1", "chat_title": "Chat 1",
                        "in_reply_to_event_key": "m1",
                        "sent_at": _iso(self.now - 30), "status": "sent",
                        "message_id": "1", "kind": "text",
                        "text_full": "tra loi", "caption": None,
                        "error_class": None, "retry_count": 0,
                        "group_id": None, "retry_of": None})
            + "\n", encoding="utf-8")
        (self.root / "ui-config" / "alert_events.jsonl").write_text(
            json.dumps({"ts": int(self.now - 120), "kind": "raised",
                        "bot_id": "bot-a", "level": "warn",
                        "text": "canh bao thu"})
            + "\n", encoding="utf-8")

    def _summaries(self, html):
        found = {}
        for match in re.finditer(
                r'<section class="node" data-node="([^"]+)">(.*?)'
                r'</section>', html, re.S):
            body = match.group(2)
            summary = re.search(
                r'<div class="node-summary">(.*?)</div>', body, re.S)
            found[match.group(1)] = (
                summary.group(1).strip() if summary else None)
        return found

    def test_all_13_nodes_have_summaries(self):
        self._seed()
        self.center_fixture.set_prefs({
            "five-stats": True, "bot-cards": True, "activity": True,
            "open-alerts": True, "event-history-30d": True,
            "health": True, "controls": True, "config": True,
            "stats-7d": True, "alerts-history-detail": True,
            "fetches": True, "message-history": True,
            "ear-log": True})
        session_cookie, _ = self.login()
        dash = self.get("/", session_cookie).body.decode()
        # Tab Canh bao chi hien 1 trong 2 node theo view: lay ca 2.
        alerts_open = self.get(
            "/", session_cookie,
            query={"tab": ["alerts"], "view": ["open"]}).body.decode()
        alerts_hist = self.get(
            "/", session_cookie,
            query={"tab": ["alerts"], "view": ["history"]}).body.decode()
        detail = self.get("/bots/bot-a", session_cookie).body.decode()
        summaries = self._summaries(dash)
        summaries.update(self._summaries(alerts_open))
        summaries.update(self._summaries(alerts_hist))
        summaries.update(self._summaries(detail))
        for key in ("five-stats", "bot-cards", "activity",
                    "open-alerts", "event-history-30d", "health",
                    "controls", "config", "stats-7d",
                    "alerts-history-detail", "fetches",
                    "message-history", "ear-log"):
            self.assertIn(key, summaries, key)
            self.assertTrue(summaries[key], "%s tom tat rong" % key)

    def test_history_summaries_format(self):
        self._seed()
        self.center_fixture.set_prefs({
            "event-history-30d": True, "alerts-history-detail": True,
            "message-history": True, "ear-log": True,
            "open-alerts": True})
        session_cookie, _ = self.login()
        dash = self.get("/", session_cookie).body.decode()
        # Node lich su su kien o tab Canh bao, che do xem lich su
        # (lenh doc bi bo qua -> dem nhe).
        alerts = self.get("/", session_cookie,
                          query={"tab": ["alerts"],
                                 "view": ["history"]}).body.decode()
        alerts_open = self.get("/", session_cookie,
                               query={"tab": ["alerts"],
                                      "view": ["open"]}).body.decode()
        detail = self.get("/bots/bot-a", session_cookie).body.decode()
        summaries = self._summaries(dash)
        summaries.update(self._summaries(alerts))
        summaries.update(self._summaries(alerts_open))
        summaries.update(self._summaries(detail))
        self.assertRegex(summaries["event-history-30d"],
                         r"\d+ dòng gần nhất · mới nhất \d\d:\d\d")
        self.assertRegex(summaries["alerts-history-detail"],
                         r"\d+ dòng gần nhất · mới nhất \d\d:\d\d")
        self.assertRegex(summaries["message-history"],
                         r"50 mục/trang · tổng 3 mục — mới nhất \d\d:\d\d")
        self.assertEqual(summaries["ear-log"], "50 dòng cuối")
        self.assertTrue(summaries["open-alerts"])


class TestConfirmOnce(_CenterStoreFixture):
    """Lệch T3 (c): 1 lần POST `da-bao-xong` của người báo cuối
    (việc chung) → đúng 1 sự kiện `task_status`."""

    def test_last_reporter_appends_exactly_one_event(self):
        task, _ = self.store.create_task(
            "muse-chinh", "Việc chung", "b.", "khac",
            ["muse-phu", "muse-ba"], "2026-11-25T10:00:00+07:00",
            "ck-once-t3m")
        task_id = task["task_id"]
        self._move(task_id, "da-nhan", "muse-phu")
        self._move(task_id, "dang-lam", "muse-phu")
        self._move(task_id, "da-bao-xong", "muse-phu", key="ck-r1")
        before = len([row for row in self.store.read_events()
                      if row["kind"] == "task_status"
                      and row.get("task_id") == task_id])
        self._move(task_id, "da-bao-xong", "muse-ba", key="ck-r2")
        after = len([row for row in self.store.read_events()
                     if row["kind"] == "task_status"
                     and row.get("task_id") == task_id])
        self.assertEqual(after - before, 1)
        self.assertEqual(self.store.get_task(task_id)["status"],
                         "da-bao-xong")


class TestRefuseVsCancel(_CenterStoreFixture):
    """Lệch T3 (d): từ chối tách khỏi hủy — history + audit riêng."""

    def _joint_task(self):
        task, _ = self.store.create_task(
            "muse-chinh", "Việc chung", "b.", "khac",
            ["muse-phu", "muse-ba"], "2026-11-25T10:00:00+07:00",
            "ck-joint-t3m")
        return task

    def test_last_refusal_cancels_with_tu_choi_only(self):
        task = self._joint_task()
        task_id = task["task_id"]
        # Nguoi dau tu choi: viec o lai, chi go nguoi do.
        self._move(task_id, "huy", "muse-phu", note="Không làm được")
        record = self.store.get_task(task_id)
        self.assertEqual(record["status"], "moi")
        self.assertIn("muse-phu", record["refused_by"])
        # Nguoi cuoi tu choi: viec huy, history chi co tu-choi.
        self._move(task_id, "huy", "muse-ba", note="Cũng không làm")
        record = self.store.get_task(task_id)
        self.assertEqual(record["status"], "huy")
        actions = [e.get("action") for e in record["history"]]
        self.assertIn("tu-choi", actions)
        self.assertNotIn("huy", actions)

    def test_owner_cancel_has_huy_only(self):
        task = self._make_task()
        task_id = task["task_id"]
        self._move(task_id, "da-nhan", "muse-phu")
        self._move(task_id, "dang-lam", "muse-phu")
        self._move(task_id, "huy", "muse-chinh", role="owner",
                   note="Hủy việc")
        record = self.store.get_task(task_id)
        self.assertEqual(record["status"], "huy")
        actions = [e.get("action") for e in record["history"]]
        self.assertIn("huy", actions)
        self.assertNotIn("tu-choi", actions)

    def test_ui_audit_splits_refuse_and_cancel(self):
        fixture = SettingsUiFixture()
        fixture.setUp()
        self.addCleanup(fixture.tmp.cleanup)
        task = fixture.store.create_task(
            "muse-chinh", "Việc thử", "Nội dung.", "khac", "muse-phu",
            "2026-11-25T10:00:00+07:00", "ck-refuse-ui")[0]
        session_cookie, csrf = fixture.login()
        resp = fixture.post(
            "/center/tasks/%s/status" % task["task_id"],
            session_cookie, csrf,
            {"to_status": "huy", "note": "Không nhận việc"})
        self.assertEqual(resp.status, 302, resp.body[:300])
        task2 = fixture.store.create_task(
            "muse-chinh", "Việc hai", "Nội dung.", "khac", "muse-phu",
            "2026-11-25T10:00:00+07:00", "ck-cancel-ui")[0]
        fixture.store.change_status(
            task2["task_id"], "da-nhan", "muse-phu", "assigned_to",
            None, "ck-nhan-2")
        fixture.store.change_status(
            task2["task_id"], "dang-lam", "muse-phu", "assigned_to",
            None, "ck-lam-2")
        resp = fixture.post(
            "/center/tasks/%s/status" % task2["task_id"],
            session_cookie, csrf,
            {"to_status": "huy", "note": "Hủy việc đang làm"})
        self.assertEqual(resp.status, 302)
        actions = [a["action"] for a in fixture.audit_entries()]
        self.assertIn("center_task_refuse", actions)
        self.assertIn("center_task_cancel", actions)


class TestChatStaticAndPurpleTab(SettingsUiFixture):
    """Lệch T3 (e) + (a): khung chat tĩnh còn đúng; tab Trung tâm
    active giữ nền tím #714cb6 ở cả 2 theme (chỉ kiểm chứng)."""

    def test_chat_form_outside_fragment(self):
        session_cookie, _ = self.login()
        frag = self.get("/fragments/center-chat",
                        session_cookie).body.decode()
        # Fragment chi co danh sach tin: khong form, khong nut tao
        # viec; o nhap nam ngoai fragment nen ban nhap khong mat
        # khi polling.
        self.assertNotIn("<form", frag)
        self.assertNotIn("Tạo việc mới", frag)
        # (T3i) Khung chat nay o tab Chat rieng; form tao viec o
        # lai tab Trung tam.
        html = self.get("/", session_cookie,
                        query={"tab": ["chat"]}).body.decode()
        self.assertIn('id="center-chat-box"', html)
        html = self.get("/", session_cookie,
                        query={"tab": ["center"]}).body.decode()
        self.assertIn("Tạo việc mới", html)

    def test_polling_keeps_draft(self):
        # APP_JS: polling chi thay innerHTML cua chinh phan tu
        # fragment; co guard hasFocus (dang go trong fragment thi
        # hoan luot sau); o nhap (#center-hoi-body) chi duoc DOC
        # (.value, khi doi phong de giu ban nhap), khong bao gio bi
        # polling ghi de.
        from pc.ui import ui_static
        js = ui_static.APP_JS
        self.assertIn("hasFocus", js)
        self.assertIn("el.innerHTML = html;", js)
        self.assertIn("data-fragment-url", js)
        self.assertNotIn(
            'getElementById("center-hoi-body").innerHTML', js)
        self.assertNotIn("chatBody.innerHTML", js)
        self.assertIn("chatBody.value", js)

    def test_center_tab_active_is_purple(self):
        from pc.ui import ui_static
        css = ui_static.APP_CSS
        self.assertIn("#714cb6", css)
        self.assertRegex(
            css,
            r'\.tab\.active\[data-tab="center"\]\s*\{\s*background:\s*'
            r'var\(--purple\)')
        self.assertIn("--purple: #714cb6", css)


if __name__ == "__main__":
    unittest.main()
