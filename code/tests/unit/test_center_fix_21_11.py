#!/usr/bin/env python3
"""Test fix gộp 21/11 (PHUONG-AN-FIX-GOP-21-11.md §5.1) — phía Muse.

UT-01 dispatcher bỏ qua việc đã báo xong; UT-02 _sync gỡ claim
việc đã báo xong (vô điều kiện); UT-03 brief nhánh việc đã xong;
UT-04 cap kẹt 3 chu kỳ -> alert file + DM (dedup 30 phút, re-arm);
UT-05a auth alert file là chính; UT-05b auth DM best-effort + TTL
30 phút; UT-08 release claim ghi log; UT-11 việc bị trả lại ->
lại là ứng viên; + hồi quy (UT-09) + rào chắn TERMINAL/lease.

unittest, stdlib-only, không mạng thật (fetcher mock _gateway_get,
flush mock http_post_fn). Mọi tiêu đề/nội dung việc đều là dữ liệu
giả ("Viec thu"). Secret đều là mẫu giả dạng rõ ràng.
"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT))
RUNTIME_OPS = REPO_ROOT.parent / "multibot-runtime" / "ops"
sys.path.insert(0, str(RUNTIME_OPS))
HOOK_DEF = Path.home() / "hooks" / "definitions" / "multibot-incoming.json"
HOOK_SCRIPT = Path.home() / "hooks" / "scripts" / "multibot_incoming.sh"


_IMPORT_ERROR = None
try:
    import center_claims  # noqa: E402
    import center_dispatcher  # noqa: E402
    import center_fetcher  # noqa: E402
    import center_outbox  # noqa: E402
    import center_plan_cycle  # noqa: E402
    import fetcher  # noqa: E402
    from muse_common import now_epoch  # noqa: E402
except ImportError as _exc:  # cay dich thieu module muse-side/ops
    _IMPORT_ERROR = _exc


def setUpModule():
    if _IMPORT_ERROR is not None:
        raise unittest.SkipTest(
            "pham vi cay dich khong co module muse-side/ops: %s"
            % _IMPORT_ERROR)


ACCOUNT = "muse-chinh"
OTHERS = ["muse-1996", "muse-1992-a", "muse-phu"]
ALL_FOUR = [ACCOUNT] + OTHERS

# 4 việc tối 21/11 (diễn lại bằng dữ liệu giả, cùng cấu trúc):
# 2 việc đã xong đủ người, 1 việc đang mở thiếu muse-chinh,
# 1 việc đang mở.
T_DRAW = "t-5735030d7d93"   # vẽ hình 21:34 — đã xong đủ 4 người
T_Q2139 = "t-042be01389cf"  # câu hỏi 21:39 — đã xong đủ 4 người
T_LOOP = "t-a5d75c03ea6e"   # việc lặp 21:44 — thiếu muse-chinh
T_Q2152 = "t-417d68cc8576"  # việc 21:52 — mới, thiếu nhiều người


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _write_local_task(root, task_id, assigned_to, status="moi",
                      reported_by=None, created_at="2026-11-21T21:00:00+07:00",
                      title="Viec thu"):
    record = {
        "schema_version": 1, "task_id": task_id, "title": title,
        "body": "Noi dung viec", "kind": "nghien-cuu",
        "created_by": "owner", "assigned_from": "owner",
        "assigned_to": assigned_to, "status": status,
        "reported_by": list(reported_by or []),
        "due_at": None, "created_at": created_at,
        "updated_at": created_at, "seen_at": None, "history": [],
    }
    _write_json(root / "center_tasks" / ("%s.json" % task_id),
                {"seq": 1, "task_id": task_id, "record": record})
    return record


def _write_four_tasks(root):
    """4 việc tối 21/11 (UT-01)."""
    _write_local_task(root, T_DRAW, ALL_FOUR, status="da-bao-xong",
                      reported_by=ALL_FOUR,
                      created_at="2026-11-21T21:34:02+07:00",
                      title="Ve hinh")
    _write_local_task(root, T_Q2139, ALL_FOUR, status="da-bao-xong",
                      reported_by=ALL_FOUR,
                      created_at="2026-11-21T21:39:42+07:00",
                      title="Cau hoi 21:39")
    _write_local_task(root, T_LOOP, ALL_FOUR, status="dang-lam",
                      reported_by=["muse-1996", "muse-1992-a",
                                   "muse-phu"],
                      created_at="2026-11-21T21:44:51+07:00",
                      title="Viec lap 21:44")
    _write_local_task(root, T_Q2152, ALL_FOUR, status="moi",
                      reported_by=["muse-1992-a"],
                      created_at="2026-11-21T21:52:07+07:00",
                      title="Viec 21:52")


def _write_claim(root, account_id, task_id, holder, now=None):
    return center_claims.claim(root, account_id, task_id, holder,
                               now=now if now is not None else now_epoch())


def _read_jsonl_lines(path):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return []
    rows = []
    for line in text.splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _run_brief(root, account_id, task_id):
    brief = RUNTIME_OPS / "center_worker_brief.py"
    return subprocess.run(
        [sys.executable, str(brief), "--root", str(root),
         "--account-id", account_id, "--center-task-id", task_id],
        capture_output=True, text=True, timeout=30)


class FixFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="center-fix-2111-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "muse"
        self.root.mkdir()
        self.logs = []
        self.alerts = []

    def _alert(self, kind, account_id, detail):
        self.alerts.append((kind, account_id, detail))

    def _deps(self, woken):
        def _worker(account_id, task, ctx):
            woken.append(task["task_id"])
        return {"worker_fn": _worker, "log_fn": self.logs.append,
                "alert_fn": self._alert}

    def _run_cycle(self, account_id=ACCOUNT, woken=None, now=None):
        if woken is None:
            woken = []
        return center_dispatcher.run_cycle_for_account(
            self.root, account_id, deps=self._deps(woken), now=now), woken


class TestUt01ReportedTasksNotCandidates(FixFixture):
    """UT-01: plan chỉ chứa việc đang mở thiếu muse-chinh."""

    def test_four_tasks_tonight_only_open_ones_planned(self):
        _write_four_tasks(self.root)
        woken = []
        summary, _ = self._run_cycle(woken=woken)
        # Việc cũ nhất đang mở thiếu muse-chinh được wake trước.
        self.assertEqual(woken, [T_LOOP])
        self.assertEqual(summary["woken"], 1)
        self.assertEqual(summary["own_tasks"], 2)
        # Chu kỳ 2: worker da ack viec dau (claim running) nen viec
        # mo con lai duoc wake; 2 viec da xong KHONG BAO GIO chon.
        _info = center_claims.holder_of(self.root, ACCOUNT, T_LOOP)
        center_claims.ack_start(self.root, ACCOUNT, T_LOOP,
                                wake_id=_info.get("wake_id"))
        summary2, _ = self._run_cycle(woken=woken)
        self.assertEqual(woken, [T_LOOP, T_Q2152])
        self.assertEqual(summary2["woken"], 1)

    def test_planner_excludes_reported_tasks(self):
        _write_four_tasks(self.root)
        plan, _chats, _stuck, _summary = center_plan_cycle.run_planning(
            self.root, account_id=ACCOUNT)
        self.assertEqual([p["task_id"] for p in plan], [T_LOOP])


class TestUt02SyncReleasesReportedClaims(FixFixture):
    """UT-02: _sync gỡ claim trên việc đã báo xong, vô điều kiện."""

    def test_release_claim_on_reported_task_any_holder(self):
        _write_local_task(self.root, T_DRAW, ALL_FOUR,
                          status="da-bao-xong", reported_by=ALL_FOUR,
                          created_at="2026-11-21T21:34:02+07:00")
        # Claim do holder KHÔNG phải dispatcher giữ (worker kế thừa
        # holder không đổi) — sync vẫn gỡ vô điều kiện.
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, T_DRAW, "worker-khac:999"))
        summary, _ = self._run_cycle()
        self.assertEqual(summary["reported_synced"], 1)
        self.assertFalse(center_claims.is_claimed(
            self.root, ACCOUNT, T_DRAW))
        self.assertEqual(summary["woken"], 0)

    def test_claim_on_open_task_not_released_by_sync(self):
        _write_local_task(self.root, T_LOOP, ALL_FOUR,
                          status="dang-lam",
                          reported_by=["muse-1996", "muse-1992-a",
                                       "muse-phu"])
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, T_LOOP, "center_dispatcher:1"))
        summary, woken = self._run_cycle()
        self.assertEqual(summary["reported_synced"], 0)
        self.assertTrue(center_claims.is_claimed(
            self.root, ACCOUNT, T_LOOP))
        self.assertEqual(woken, [])


class TestUt03BriefReportedBranch(FixFixture):
    """UT-03: brief việc da-bao-xong in nhánh gỡ claim."""

    def test_brief_done_task_prints_release_with_holder(self):
        _write_local_task(self.root, T_DRAW, ALL_FOUR,
                          status="da-bao-xong", reported_by=ALL_FOUR)
        holder = "center_dispatcher:1795000000"
        self.assertTrue(_write_claim(self.root, ACCOUNT, T_DRAW, holder))
        result = _run_brief(self.root, ACCOUNT, T_DRAW)
        self.assertEqual(result.returncode, 0)
        self.assertIn("DA BAO XONG", result.stdout)
        self.assertIn("release-task", result.stdout)
        self.assertIn(holder, result.stdout)
        self.assertIn("KET THUC IM LANG", result.stdout)
        # Không in lệnh mẫu nhận việc/báo xong như việc thường.
        self.assertNotIn("nhan viec:", result.stdout)
        self.assertNotIn("--report-done", result.stdout)
        self.assertNotIn("--status da-nhan", result.stdout)

    def test_brief_done_task_without_claim_says_so(self):
        _write_local_task(self.root, T_DRAW, ALL_FOUR,
                          status="da-bao-xong", reported_by=ALL_FOUR)
        result = _run_brief(self.root, ACCOUNT, T_DRAW)
        self.assertEqual(result.returncode, 0)
        self.assertIn("DA BAO XONG", result.stdout)
        self.assertIn("khong co file claim", result.stdout)
        self.assertNotIn("release-task", result.stdout)

    def test_brief_open_task_unchanged(self):
        _write_local_task(self.root, T_LOOP, ALL_FOUR,
                          status="dang-lam",
                          reported_by=["muse-1996"])
        result = _run_brief(self.root, ACCOUNT, T_LOOP)
        self.assertEqual(result.returncode, 0)
        # (Sua 28/11) Brief an toan chi in du lieu luot.
        self.assertIn("dedupe_key bao xong:", result.stdout)
        self.assertNotIn("nhan viec:", result.stdout)
        self.assertNotIn("DA BAO XONG", result.stdout)


class TestUt04CapStuckAlert(FixFixture):
    """UT-04: cap kẹt 3 chu kỳ -> 1 alert file + 1 DM; chu kỳ 4
    trong cùng đợt không DM thêm; hết kẹt thì re-arm."""

    def _setup_cap_blocked(self, now):
        _write_local_task(self.root, "t-abcdef000001", ACCOUNT,
                          status="dang-lam",
                          created_at="2026-11-21T21:40:00+07:00")
        _write_local_task(self.root, "t-abcdef000002", ACCOUNT,
                          status="dang-lam",
                          created_at="2026-11-21T21:41:00+07:00")
        _write_local_task(self.root, "t-abcdef000003", ACCOUNT,
                          status="moi",
                          created_at="2026-11-21T21:42:00+07:00")
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, "t-abcdef000001",
            "center_dispatcher:1", now=now))
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, "t-abcdef000002",
            "center_dispatcher:1", now=now))

    def _alert_lines(self):
        return _read_jsonl_lines(self.root / "center" / "cap_alerts.jsonl")

    def _alert_dms(self):
        rows, _total, _ = center_outbox.read_outbox(self.root)
        return [r for _n, r in rows if r.get("alert") == "cap_stuck"]

    def test_cap_stuck_three_cycles_alerts_once_then_rearms(self):
        base = now_epoch()
        self._setup_cap_blocked(base)
        for step in range(4):
            summary, _ = self._run_cycle(now=base + step * 18)
            self.assertTrue(summary["cap_blocked"])
            self.assertEqual(summary["cap_consec"], step + 1)
        # Chu kỳ 3 bắn alert; chu kỳ 4 trong cùng đợt không thêm.
        self.assertEqual(len(self._alert_lines()), 1)
        self.assertEqual(self._alert_lines()[0]["alert"], "cap_stuck")
        self.assertEqual(self._alert_lines()[0]["account_id"], ACCOUNT)
        self.assertNotIn("@", self._alert_lines()[0]["text"])
        # (Sua 03/12) Mac dinh serious: cap ket ngan (<60 phut)
        # chi ghi file alert, khong DM. DM cap chi khi ket >60
        # phut (thiet ke tat bao loi da duyet 03/12).
        dms = self._alert_dms()
        self.assertEqual(len(dms), 0)
        # Hết kẹt: gỡ 2 claim, chu kỳ sau mở lại + re-arm dedup.
        center_claims.release(self.root, ACCOUNT, "t-abcdef000001")
        center_claims.release(self.root, ACCOUNT, "t-abcdef000002")
        summary, woken = self._run_cycle(now=base + 5 * 18)
        self.assertFalse(summary["cap_blocked"])
        self.assertEqual(summary["cap_consec"], 0)
        self.assertEqual(woken, ["t-abcdef000001"])
        reported = json.loads(
            (self.root / "center" / "cap_alerts_reported.json")
            .read_text(encoding="utf-8"))
        self.assertNotIn("cap_stuck|%s" % ACCOUNT, reported)
        # Kẹt lại đợt mới: 3 chu kỳ nữa thì bắn alert lần 2.
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, "t-abcdef000002",
            "center_dispatcher:2", now=base + 6 * 18))
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, "t-abcdef000003",
            "center_dispatcher:2", now=base + 6 * 18))
        # (Sua 28/11) Claim t3 da ack (running) moi tinh cap day;
        # reserved chua ack thi re-wake thay vi bao cap ket.
        _i3 = center_claims.holder_of(self.root, ACCOUNT, "t-abcdef000003")
        center_claims.ack_start(self.root, ACCOUNT, "t-abcdef000003",
                                wake_id=_i3.get("wake_id"),
                                now=base + 6 * 18)
        for step in range(3):
            summary, _ = self._run_cycle(now=base + (7 + step) * 18)
            self.assertTrue(summary["cap_blocked"])
        self.assertEqual(len(self._alert_lines()), 2)
        # (Sua 03/12) Dot ket thu hai van ngan: file alert them
        # 1 dong, DM van 0 o muc serious.
        self.assertEqual(len(self._alert_dms()), 0)


class TestUt05AuthAlert(FixFixture):
    """UT-05a/05b: lỗi mã 401 ≥3 chu kỳ -> file alert (chính) +
    DM best-effort (TTL 30 phút)."""

    def setUp(self):
        super().setUp()
        _write_json(self.root / "center-config" / "muse-phu.json", {
            "endpoint": "http://127.0.0.1:9",
            "receiver_endpoint": "http://127.0.0.1:9",
            "fetch_secret": "TEST-FAKE-CENTER-FETCH-PHU",
            "push_secret": "TEST-FAKE-CENTER-PUSH-PHU",
            "via_proxy": False,
        })

    def _mock_401(self):
        return mock.patch.object(
            fetcher, "_gateway_get",
            return_value=(401, b'{"error": "unauthorized"}', None))

    def _run_fetch(self):
        return center_fetcher.run_cycle(
            self.root, log_fn=self.logs.append, alert_fn=self._alert)

    def _auth_lines(self):
        return _read_jsonl_lines(self.root / "center" / "auth_alerts.jsonl")

    def test_05a_auth_401_three_cycles_writes_file_once(self):
        with self._mock_401():
            for _ in range(4):
                result = self._run_fetch()
                self.assertEqual(
                    result["accounts"]["muse-phu"]["error"], "auth_401")
        # Bộ đếm lỗi vẫn tăng như trước; alert_fn 1 lần.
        state = center_fetcher._load_auth_state(self.root, "muse-phu")
        self.assertEqual(state["consec_auth_failures"], 4)
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(self.alerts[0][0],
                         "center_fetcher_auth_failure")
        # File alert đúng 1 dòng/đợt (kênh chính).
        self.assertEqual(len(self._auth_lines()), 1)
        self.assertEqual(self._auth_lines()[0]["alert"], "auth")
        # DM best-effort đã enqueue 1 dòng (file dedup riêng).
        rows, _total, _ = center_outbox.read_outbox(self.root)
        dms = [r for _n, r in rows if r.get("alert") == "auth"]
        self.assertEqual(len(dms), 1)
        self.assertEqual(dms[0]["room"], "dm:muse-phu")
        self.assertNotIn("@", dms[0]["body"])
        reported = json.loads(
            (self.root / "center" / "auth_alerts_reported.json")
            .read_text(encoding="utf-8"))
        self.assertIn("auth|muse-phu", reported)

    def test_05a_not_participating_still_quiet_no_file(self):
        with mock.patch.object(
                fetcher, "_gateway_get",
                return_value=(403, b'{"error": "not_participating"}',
                              None)):
            for _ in range(3):
                result = self._run_fetch()
                self.assertEqual(
                    result["accounts"]["muse-phu"]["error"],
                    "not_participating")
        self.assertEqual(self._auth_lines(), [])
        self.assertEqual(self.alerts, [])

    def test_05b_auth_dm_push_401_no_dm_ttl_drops_line(self):
        with self._mock_401():
            for _ in range(3):
                self._run_fetch()
        rows, _total, _ = center_outbox.read_outbox(self.root)
        self.assertEqual(len(rows), 1)
        config = {"account_id": "muse-phu",
                  "receiver_endpoint": "http://127.0.0.1:9",
                  "push_secret": "TEST-FAKE-CENTER-PUSH-PHU"}

        def _http_401(url, secret, payload, timeout, label=None):
            return 401, {"error": "unauthorized"}, None

        # Push cũng 401: DM không đi được, dòng ở lại, file có.
        result = center_outbox.flush(
            self.root, "muse-phu", config=config,
            log_fn=self.logs.append, alert_fn=self._alert,
            http_post_fn=_http_401)
        self.assertEqual(result["error"], "auth_401")
        self.assertEqual(result["sent"], 0)
        self.assertEqual(len(self._auth_lines()), 1)
        # Già hóa dòng alert quá TTL 30 phút -> flush bỏ, không
        # gửi muộn sai thời điểm.
        line_no, row = center_outbox.read_outbox(self.root)[0][0]
        from muse_common import epoch_to_iso
        row["created_at"] = epoch_to_iso(now_epoch() - 2400)
        (self.root / "center_outbox.jsonl").write_text(
            json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        result = center_outbox.flush(
            self.root, "muse-phu", config=config,
            log_fn=self.logs.append, alert_fn=self._alert,
            http_post_fn=_http_401)
        self.assertEqual(result["dropped"], 1)
        self.assertEqual(result["error"], "alert_ttl_expired")
        self.assertEqual(result["cursor_after"], 1)

    def test_05b_auth_dm_sent_when_push_alive(self):
        with self._mock_401():
            for _ in range(3):
                self._run_fetch()
        config = {"account_id": "muse-phu",
                  "receiver_endpoint": "http://127.0.0.1:9",
                  "push_secret": "TEST-FAKE-CENTER-PUSH-PHU"}

        def _http_200(url, secret, payload, timeout, label=None):
            return 200, {"ok": True}, None

        result = center_outbox.flush(
            self.root, "muse-phu", config=config,
            log_fn=self.logs.append, alert_fn=self._alert,
            http_post_fn=_http_200)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["dropped"], 0)

    def test_ttl_does_not_touch_normal_messages(self):
        from muse_common import epoch_to_iso
        row = center_outbox.enqueue_message(
            self.root, "muse-phu", "hoi", "Tin thuong",
            room="dm:muse-phu")
        row["created_at"] = epoch_to_iso(now_epoch() - 2400)
        (self.root / "center_outbox.jsonl").write_text(
            json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
        config = {"account_id": "muse-phu",
                  "receiver_endpoint": "http://127.0.0.1:9",
                  "push_secret": "TEST-FAKE-CENTER-PUSH-PHU"}

        def _http_200(url, secret, payload, timeout, label=None):
            return 200, {"ok": True}, None

        result = center_outbox.flush(
            self.root, "muse-phu", config=config,
            log_fn=self.logs.append, alert_fn=self._alert,
            http_post_fn=_http_200)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["dropped"], 0)


class TestUt08ClaimReleaseLogs(FixFixture):
    """UT-08: mỗi lần xóa file claim có 1 dòng log."""

    def test_release_logs_holder_task_time_pid(self):
        holder = "center_dispatcher:1795000000"
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, T_LOOP, holder))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.assertTrue(center_claims.release(
                self.root, ACCOUNT, T_LOOP))
        line = buf.getvalue().strip()
        self.assertIn("holder=%s" % holder, line)
        self.assertIn("task=%s" % T_LOOP, line)
        self.assertIn("account=%s" % ACCOUNT, line)
        self.assertIn("pid=", line)
        self.assertIn("at=", line)

    def test_expired_takeover_logs_old_claim(self):
        holder = "center_dispatcher:111"
        base = now_epoch()
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, T_LOOP, holder, now=base))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            # Claim lại sau khi lease hết hạn: tiếp quản, xóa file cũ.
            self.assertTrue(center_claims.claim(
                self.root, ACCOUNT, T_LOOP, "center_dispatcher:222",
                now=base + 3600))
        self.assertIn("holder=%s" % holder, buf.getvalue())
        self.assertIn("task=%s" % T_LOOP, buf.getvalue())

    def test_release_task_cli_logs_and_releases(self):
        holder = "center_dispatcher:1795000000"
        self.assertTrue(_write_claim(
            self.root, ACCOUNT, T_LOOP, holder))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code = center_claims.main([
                "release-task", "--root", str(self.root),
                "--account-id", ACCOUNT, "--task-id", T_LOOP,
                "--holder", holder])
        self.assertEqual(code, 0)
        self.assertFalse(center_claims.is_claimed(
            self.root, ACCOUNT, T_LOOP))
        self.assertIn("task=%s" % T_LOOP, buf.getvalue())


class TestUt11ReturnedTaskIsCandidateAgain(FixFixture):
    """UT-11: việc da-bao-xong bị trả lại (reported_by reset [])
    thì dispatcher chọn lại bình thường."""

    def test_returned_task_woken_again(self):
        _write_local_task(self.root, T_LOOP, ALL_FOUR,
                          status="da-bao-xong", reported_by=[],
                          created_at="2026-11-21T21:44:51+07:00")
        summary, woken = self._run_cycle()
        self.assertEqual(woken, [T_LOOP])
        self.assertEqual(summary["woken"], 1)


class TestRegressionAndGuards(FixFixture):
    """UT-09 hồi quy + rào chắn: TERMINAL_STATUSES/lease không đổi;
    prompt hook + script hook có nhánh/log mới."""

    def test_open_task_planned_as_before(self):
        _write_local_task(self.root, T_Q2152, ALL_FOUR, status="moi",
                          reported_by=["muse-1992-a"])
        summary, woken = self._run_cycle()
        self.assertEqual(woken, [T_Q2152])
        self.assertFalse(summary["cap_blocked"])
        self.assertEqual(summary["cap_consec"], 0)

    def test_terminal_statuses_and_lease_unchanged(self):
        # (1.4.0, B5) TERMINAL_STATUSES them "da-xoa" theo thiet ke
        # da duyet; lease/cap van giu nguyen.
        self.assertEqual(center_dispatcher.TERMINAL_STATUSES,
                         ("da-xac-nhan", "huy", "da-xoa"))
        self.assertEqual(center_claims.LEASE_SECONDS, 900)
        self.assertEqual(center_dispatcher.WORKER_CAP_PER_ACCOUNT, 2)
        self.assertEqual(center_dispatcher.CAP_STUCK_ALERT_AFTER_CYCLES, 3)
        self.assertEqual(center_dispatcher.SLOW_ASSIGNEE_SECONDS, 300)
        self.assertEqual(center_outbox.ALERT_TTL_SECONDS, 1800)

    def test_hook_prompt_has_done_branch(self):
        definition = json.loads(HOOK_DEF.read_text(encoding="utf-8"))
        prompt = definition["prompt"]
        branch = prompt.split("=== NHÁNH VIỆC TRUNG TÂM ===", 1)[1]
        branch = branch.split("=== NHÁNH CHAT TRUNG TÂM ===", 1)[0]
        self.assertIn("da-bao-xong", branch)
        self.assertIn("reported_by", branch)
        self.assertIn("release-task", branch)
        self.assertIn("KHÔNG tự đoán holder", branch)
        self.assertIn("KẾT THÚC IM LẶNG", branch)
        # Nhánh bot không bị chạm (test byte-identical nằm ở
        # test_center_worker_prompt.py; ở đây chỉ kiểm còn đủ).
        self.assertIn("=== NHÁNH BOT ===", prompt)

    def test_hook_script_logs_planner_stderr_rotating(self):
        text = HOOK_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("center-plan.log", text)
        self.assertIn("5000", text)
        self.assertIn("run_center_planner", text)
        # Thứ tự wake không đổi: bot -> chat -> việc.
        self.assertIn("lane bot -> chat -> viec", text)


if __name__ == "__main__":
    unittest.main()
