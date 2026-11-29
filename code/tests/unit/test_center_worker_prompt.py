#!/usr/bin/env python3
"""Test nhánh prompt worker việc trung tâm (payload kind=center_task).

Kiểm chứng điều kiện trước T4: payload kind=center_task đi vào nhánh
prompt trung tâm (không phải prompt bot) và payload bot không đổi.

- Định nghĩa hook mới (hooks/definitions/multibot-incoming.json v2):
  phân nhánh theo kind ngay đầu prompt; nhánh bot giữ nguyên từng
  byte so với prompt v1 (fixture
  code/tests/fixtures/multibot-incoming-prompt-v1.txt).
- Helper ops/center_worker_brief.py trên thư mục gốc giả lập (1 bản
  ghi việc + 2 tin nhắn): output chứa tiêu đề việc + nội dung tin,
  KHÔNG chứa đường dẫn prompt/thẻ/trí nhớ bot.
- Hàm chọn nhánh select_branch với cả 2 dạng payload.
- Script hook sinh payload trung tâm có kind=center_task và payload
  bot không có kind, đúng 4 trường cũ.
- CLI báo cáo việc mới của center_outbox.py (--status / --message-kind
  / --report-done): ghi đúng dòng outbox; giao-viec tay bị từ chối.

unittest, stdlib-only, không mạng, không secret thật. Mọi tiêu đề/nội
dung việc trong test đều là dữ liệu giả ("Viec thu", "Noi dung viec").
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[3]
CODE_ROOT = PACKAGE_ROOT / "code"
# Đường dẫn cây multibot-code (để import fetcher/muse_common/shared/pc
# khi chạy test này từ trong gói T2, trước khi áp gói vào cây).
TREE_ROOT = Path("/home/hatch/workspace/multibot-code")
# Vị trí đã cài đặt thật trên máy ảo này (hook + ops chạy bằng đường
# dẫn này, không phải bố cục gói T2). Test ưu tiên đọc file trong gói
# (nếu chạy từ trong gói), không có thì đọc vị trí đã cài đặt.
HOME = Path("/home/hatch")
RUNTIME_OPS = HOME / "workspace" / "multibot-runtime" / "ops"
INSTALLED_HOOK_DEF = HOME / "hooks" / "definitions" / "multibot-incoming.json"
INSTALLED_HOOK_SCRIPT = HOME / "hooks" / "scripts" / "multibot_incoming.sh"


def _first_existing(*candidates):
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


for _p in (str(PACKAGE_ROOT / "ops"), str(RUNTIME_OPS),
           str(CODE_ROOT / "muse-side"),
           str(CODE_ROOT), str(TREE_ROOT), str(TREE_ROOT / "muse-side")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import center_worker_brief  # noqa: E402  (ops/, import trực tiếp theo file)

TASK_ID = "t-abcdef000001"
OTHER_TASK_ID = "t-abcdef000002"
ACCOUNT = "muse-chinh"
OTHER_ACCOUNT = "muse-phu"
DUE_FUTURE = "2026-11-25T10:00:00+07:00"

HOOK_DEF_PKG = PACKAGE_ROOT / "hooks" / "definitions" / "multibot-incoming.json"
HOOK_DEF = _first_existing(HOOK_DEF_PKG, INSTALLED_HOOK_DEF)
# True khi đọc file trong gói (chưa cài): enabled=false là mặc định
# vận chuyển. Khi đọc file đã cài đặt, enabled phản ánh trạng thái
# chạy thật (đã bật theo lệnh chủ nhân) nên test không ép false.
HOOK_DEF_IS_PACKAGE = HOOK_DEF == HOOK_DEF_PKG
HOOK_SCRIPT = _first_existing(
    PACKAGE_ROOT / "hooks" / "scripts" / "multibot_incoming.sh",
    INSTALLED_HOOK_SCRIPT)
BRIEF_HELPER = _first_existing(
    PACKAGE_ROOT / "ops" / "center_worker_brief.py",
    RUNTIME_OPS / "center_worker_brief.py")
OUTBOX_CLI = _first_existing(
    CODE_ROOT / "muse-side" / "center_outbox.py",
    TREE_ROOT / "muse-side" / "center_outbox.py")
PROMPT_V1_FIXTURE = _first_existing(
    CODE_ROOT / "tests" / "fixtures" / "multibot-incoming-prompt-v1.txt",
    TREE_ROOT / "tests" / "fixtures" / "multibot-incoming-prompt-v1.txt")


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _build_fake_root(tmp):
    """Thư mục gốc giả lập: 1 việc của muse-chinh + 2 tin gắn việc đó
    + 1 việc + 1 tin của việc khác (để kiểm tra không lẫn)."""
    root = Path(tmp)
    record = {
        "schema_version": 1, "task_id": TASK_ID, "title": "Viec thu",
        "body": "Noi dung viec", "kind": "nghien-cuu",
        "created_by": "owner", "assigned_from": "owner",
        "assigned_to": ACCOUNT, "status": "moi",
        "due_at": DUE_FUTURE, "created_at": "2026-11-19T10:00:00+07:00",
        "updated_at": "2026-11-19T10:00:00+07:00", "seen_at": None,
        "history": [],
    }
    _write_json(root / "center_tasks" / ("%s.json" % TASK_ID),
                {"seq": 1, "task_id": TASK_ID, "record": record})
    other = dict(record, task_id=OTHER_TASK_ID, title="Viec khac",
                 assigned_to=OTHER_ACCOUNT)
    _write_json(root / "center_tasks" / ("%s.json" % OTHER_TASK_ID),
                {"seq": 2, "task_id": OTHER_TASK_ID, "record": other})
    messages = [
        {"seq": 10, "at": "2026-11-19T10:01:00+07:00", "msg_id": "m-aaa",
         "record": {"from": "owner", "to": ACCOUNT, "kind": "giao-viec",
                    "task_id": TASK_ID, "body": "Giao viec thu"}},
        {"seq": 11, "at": "2026-11-19T10:02:00+07:00", "msg_id": "m-bbb",
         "record": {"from": "owner", "to": ACCOUNT, "kind": "hoi",
                    "task_id": TASK_ID, "body": "Lam xong chua?"}},
        {"seq": 12, "at": "2026-11-19T10:03:00+07:00", "msg_id": "m-ccc",
         "record": {"from": "owner", "to": OTHER_ACCOUNT, "kind": "hoi",
                    "task_id": OTHER_TASK_ID, "body": "Tin viec khac"}},
    ]
    (root / "center_messages.jsonl").write_text(
        "\n".join(json.dumps(m, ensure_ascii=False) for m in messages),
        encoding="utf-8")
    return root


def _extract_payload_exprs(script_text):
    """Trích các biểu thức json.dumps({...}) trong script hook."""
    return re.findall(r"json\.dumps\((\{.*?\})\)", script_text)


class TestHookPromptBranch(unittest.TestCase):
    """(a) Prompt mới phân nhánh theo kind; nhánh bot nguyên từng byte."""

    def setUp(self):
        self.definition = json.loads(HOOK_DEF.read_text(encoding="utf-8"))
        self.prompt = self.definition["prompt"]
        self.prompt_v1 = PROMPT_V1_FIXTURE.read_text(encoding="utf-8")

    def test_prompt_routes_center_task_first(self):
        self.assertIn('"kind" == "center_task"', self.prompt)
        self.assertIn("NHÁNH VIỆC TRUNG TÂM", self.prompt)
        self.assertIn("NHÁNH BOT", self.prompt)
        # Phân nhánh đứng NGAY ĐẦU prompt, trước cả 2 nhánh.
        head = self.prompt.split("=== NHÁNH VIỆC TRUNG TÂM ===")[0]
        self.assertIn('"kind" == "center_task"', head)
        self.assertIn("BỎ QUA toàn bộ NHÁNH BOT", head)
        # Nhánh trung tâm gọi đúng helper mới với đúng id payload.
        self.assertIn(
            "center_worker_brief.py --account-id <account_id> "
            "--center-task-id <center_task_id>", self.prompt)

    def test_bot_branch_byte_identical_to_v1(self):
        bot_section = self.prompt.split("=== NHÁNH BOT ===\n", 1)[1]
        self.assertEqual(bot_section, self.prompt_v1)

    def test_prompt_has_mandatory_prohibitions(self):
        required = [
            # Không nạp prompt/thẻ/trí nhớ bot.
            "nạp prompt lõi/thẻ/trí nhớ/journal của BẤT KỲ bot nào",
            "chỉ nhận bản ghi việc + tin nhắn gắn task_id",
            # Cấm làm việc của tài khoản khác (TT10).
            "KHÔNG phải của mình",
            "kể cả khi tài khoản kia đang offline",
            # Báo qua outbox, đúng luồng trạng thái.
            "moi -> da-nhan -> dang-lam",
            "da-bao-xong",
            "lệnh report-done",
            # Cấm gửi giao-viec tay.
            'gửi tin kind "giao-viec" tay',
            # Cấm secret.
            "đưa secret/token vào tin nhắn/log/lệnh",
            # Cấm tự xác nhận (C6).
            "Không tự xác nhận việc của mình là da-xac-nhan",
        ]
        for phrase in required:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.prompt)

    def test_hook_definition_meta_runtime_valid(self):
        self.assertEqual(self.definition["id"], "multibot-incoming")
        if HOOK_DEF_IS_PACKAGE:
            # File trong gói: mặc định vận chuyển là tắt, chỉ bật khi
            # chủ nhân lệnh.
            self.assertEqual(self.definition["enabled"], False)
        else:
            # File đã cài đặt: enabled là trạng thái chạy thật.
            self.assertIsInstance(self.definition["enabled"], bool)
        self.assertEqual(self.definition["poll_interval_secs"], 10)
        self.assertEqual(self.definition["script_timeout_secs"], 600)
        # "version" là phiên bản lược đồ của runtime (runtime chỉ nhận 1,
        # file ghi 2 sẽ bị từ chối khi đọc) — nội dung prompt nhánh mới
        # vẫn là bản v2, kiểm chứng ở các test prompt bên trên.
        self.assertEqual(self.definition["version"], 1)


class TestSelectBranch(unittest.TestCase):
    """(d) Hàm chọn nhánh với cả 2 dạng payload."""

    def test_center_task_payload(self):
        self.assertEqual(
            center_worker_brief.select_branch(
                {"kind": "center_task", "account_id": ACCOUNT,
                 "center_task_id": TASK_ID}),
            "center_task")

    def test_bot_payload(self):
        self.assertEqual(
            center_worker_brief.select_branch(
                {"bot_id": "bot-a", "chat_id": "c1",
                 "event_keys": ["k1"], "merged": False}),
            "bot")

    def test_unknown_payload(self):
        self.assertEqual(center_worker_brief.select_branch({}), "unknown")
        self.assertEqual(center_worker_brief.select_branch(None), "unknown")
        self.assertEqual(
            center_worker_brief.select_branch({"kind": "la"}), "unknown")


class TestHookScriptPayloads(unittest.TestCase):
    """(b) Script hook sinh đúng payload 2 dạng."""

    def test_payload_shapes(self):
        script = HOOK_SCRIPT.read_text(encoding="utf-8")
        exprs = _extract_payload_exprs(script)
        bot_exprs = [e for e in exprs if "'bot_id'" in e]
        center_exprs = [e for e in exprs if "'center_task'" in e]
        self.assertEqual(len(bot_exprs), 1)
        self.assertEqual(len(center_exprs), 1)

        lane = {"bot_id": "bot-a", "chat_id": "c1",
                "event_keys": ["k1", "k2"], "merged": True}
        bot_payload = eval(bot_exprs[0], {"__builtins__": {}},
                           {"d": lane, "json": json, "bool": bool})
        self.assertEqual(set(bot_payload), {"bot_id", "chat_id",
                                            "event_keys", "merged"})
        self.assertNotIn("kind", bot_payload)
        self.assertEqual(bot_payload["bot_id"], "bot-a")
        self.assertEqual(bot_payload["merged"], True)

        task = {"account_id": ACCOUNT, "task_id": TASK_ID}
        center_payload = eval(center_exprs[0], {"__builtins__": {}},
                              {"d": task, "json": json, "bool": bool})
        # (Sua 28/11, G-CNTC) Payload mang wake_id + ack_task_id de
        # worker ack truoc brief.
        self.assertEqual(center_payload,
                         {"kind": "center_task", "account_id": ACCOUNT,
                          "center_task_id": TASK_ID, "wake_id": None,
                          "ack_task_id": TASK_ID})

    def test_script_comment_no_longer_says_branch_missing(self):
        script = HOOK_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("chưa có nhánh worker việc", script)
        self.assertIn("NHANH VIEC TRUNG TAM", script)


class TestCenterWorkerBrief(unittest.TestCase):
    """(c) Helper brief trên thư mục gốc giả lập."""

    def _run_brief(self, root, account_id, task_id):
        return subprocess.run(
            [sys.executable, str(BRIEF_HELPER), "--root", str(root),
             "--account-id", account_id, "--center-task-id", task_id],
            capture_output=True, text=True, timeout=30)

    def test_brief_shows_task_and_messages_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_fake_root(tmp)
            proc = self._run_brief(root, ACCOUNT, TASK_ID)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = proc.stdout
            self.assertIn("Viec thu", out)
            self.assertIn("Noi dung viec", out)
            self.assertIn("Giao viec thu", out)
            self.assertIn("Lam xong chua?", out)
            self.assertIn("VIEC CUA MINH: CO", out)
            # Không lẫn tin/việc khác.
            self.assertNotIn("Tin viec khac", out)
            self.assertNotIn("Viec khac", out)
            # KHÔNG chứa đường dẫn prompt/thẻ/trí nhớ bot.
            for forbidden in ("prompts/cards", "prompts/core",
                              "memory/", "journal", "worker_brief.py"):
                self.assertNotIn(forbidden, out)

    def test_brief_wrong_owner_marks_not_mine(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_fake_root(tmp)
            proc = self._run_brief(root, OTHER_ACCOUNT, TASK_ID)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("KHÔNG PHẢI CỦA MÌNH", proc.stdout)
            self.assertIn("KET THUC IM LANG", proc.stdout)

    def test_brief_missing_task_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = self._run_brief(root, ACCOUNT, TASK_ID)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("KHONG DOC DUOC BAN GHI VIEC", proc.stdout)

    def test_brief_sample_commands_use_outbox_cli(self):
        # (Sua 28/11, G-CNTC) Brief an toan khong in lenh thuc thi;
        # lenh co dinh nam trong prompt hook, brief chi in du lieu.
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_fake_root(tmp)
            proc = self._run_brief(root, ACCOUNT, TASK_ID)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn("--report-done --body-file", proc.stdout)
            self.assertNotIn("center_outbox.py --root", proc.stdout)
            self.assertIn("dedupe_key bao xong: report-done:", proc.stdout)
            self.assertIn("wake_id:", proc.stdout)


def _build_fake_root_with_file(tmp):
    """Nhu _build_fake_root + 1 tin bao-cao kem file gan viec."""
    root = _build_fake_root(tmp)
    file_msg = {"seq": 13, "at": "2026-11-19T10:04:00+07:00",
                "msg_id": "m-ddd",
                "record": {"from": ACCOUNT, "to": "owner",
                           "kind": "bao-cao", "task_id": TASK_ID,
                           "body": "Bao cao kem file",
                           "file": {"file_id": "f-abcdef000001",
                                    "file_name": "bao-cao.pdf",
                                    "file_size": 12345,
                                    "sha256": "ab" * 32}}}
    with (root / "center_messages.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("\n" + json.dumps(file_msg, ensure_ascii=False))
    return root


class TestCenterWorkerBriefSendFile(unittest.TestCase):
    """(B1) Brief viec co muc GUI FILE + hien file dinh kem."""

    def _run_brief(self, root, account_id, task_id):
        return subprocess.run(
            [sys.executable, str(BRIEF_HELPER), "--root", str(root),
             "--account-id", account_id, "--center-task-id", task_id],
            capture_output=True, text=True, timeout=30)

    def test_brief_has_send_file_section(self):
        # (Sua 28/11, G-CNTC) Brief khong con muc lenh gui file;
        # chi sieu du lieu file con trong tin gan viec.
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_fake_root_with_file(tmp)
            proc = self._run_brief(root, ACCOUNT, TASK_ID)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = proc.stdout
            self.assertNotIn("=== GỬI FILE ===", out)
            self.assertNotIn("center_files.py", out)
            self.assertIn("f-abcdef000001", out)

    def test_brief_send_file_limits_and_fallback(self):
        # (Sua 28/11, G-CNTC) Gioi han file nam o prompt/skill, brief
        # an toan khong in huong dan thuc thi.
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_fake_root(tmp)
            proc = self._run_brief(root, ACCOUNT, TASK_ID)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = proc.stdout
            self.assertNotIn("50 MB", out)
            self.assertNotIn("upload", out)
            self.assertIn("khung chung", out)
            self.assertIn("assigned_to", out)

    def test_format_message_shows_attachment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _build_fake_root_with_file(tmp)
            proc = self._run_brief(root, ACCOUNT, TASK_ID)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = proc.stdout
            self.assertIn("Bao cao kem file", out)
            self.assertIn("bao-cao.pdf", out)
            self.assertIn("12345", out)
            self.assertIn("f-abcdef000001", out)

    def test_format_message_top_level_file_id(self):
        item = {"seq": 1, "at": "2026-11-19T10:00:00+07:00",
                "msg_id": "m-x",
                "record": {"from": ACCOUNT, "to": "owner",
                           "kind": "bao-cao", "task_id": TASK_ID,
                           "body": "chi co file",
                           "file_id": "f-abcdef000002"}}
        text = center_worker_brief._format_message(item)
        self.assertIn("f-abcdef000002", text)
        self.assertIn("file dinh kem", text)


class TestCenterOutboxReportCli(unittest.TestCase):
    """CLI báo cáo việc mới của center_outbox.py (T2)."""

    def _run_cli(self, root, *args):
        env = dict(os.environ)
        env["PYTHONPATH"] = ":".join(
            [str(CODE_ROOT / "muse-side"), str(CODE_ROOT),
             str(TREE_ROOT), str(TREE_ROOT / "muse-side")])
        return subprocess.run(
            [sys.executable, str(OUTBOX_CLI), "--root", str(root)] + list(args),
            capture_output=True, text=True, timeout=30, env=env)

    def _read_outbox(self, root):
        path = Path(root) / "center_outbox.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_status_and_message_and_report_done(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = ["--account-id", ACCOUNT, "--task-id", TASK_ID]
            proc = self._run_cli(root, *base, "--status", "da-nhan")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rows = self._read_outbox(root)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["kind"], "status")
            self.assertEqual(rows[0]["to_status"], "da-nhan")

            body_file = root / "hoi.txt"
            body_file.write_text("Can them thong tin?", encoding="utf-8")
            proc = self._run_cli(root, *base, "--message-kind", "hoi",
                                 "--body-file", str(body_file))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rows = self._read_outbox(root)
            self.assertEqual(rows[1]["kind"], "hoi")
            self.assertEqual(rows[1]["task_id"], TASK_ID)

            report_file = root / "bao-cao.txt"
            report_file.write_text("Da lam xong viec thu.",
                                   encoding="utf-8")
            proc = self._run_cli(root, *base, "--report-done",
                                 "--body-file", str(report_file))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rows = self._read_outbox(root)
            # Báo xong thật = da-bao-xong + bao-cao LIỀN NHAU.
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[2]["kind"], "status")
            self.assertEqual(rows[2]["to_status"], "da-bao-xong")
            self.assertEqual(rows[3]["kind"], "bao-cao")
            self.assertEqual(rows[3]["task_id"], TASK_ID)

    def test_message_kind_giao_viec_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body_file = root / "x.txt"
            body_file.write_text("x", encoding="utf-8")
            proc = self._run_cli(
                root, "--account-id", ACCOUNT, "--task-id", TASK_ID,
                "--message-kind", "giao-viec", "--body-file", str(body_file))
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(self._read_outbox(root), [])

    def test_invalid_status_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = self._run_cli(root, "--account-id", ACCOUNT,
                                 "--task-id", TASK_ID,
                                 "--status", "khong-co")
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(self._read_outbox(root), [])


if __name__ == "__main__":
    unittest.main()
