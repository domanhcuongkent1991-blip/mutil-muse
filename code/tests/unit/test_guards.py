"""Rào chắn: quét cây pc/ + shared/ tìm chuỗi cấm (D17, luật cứng).

- CẤM method gửi tin dưới cây pc/.
- CẤM đường dẫn riêng của máy ảo trong code pc/ + shared/.
- CẤM host API thật hard-code trong code pc/ + shared/.
- CẤM HTTP server trong cây pc/ear/ (gateway là tiến trình riêng).
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PC_DIR = ROOT / "pc"
SHARED_DIR = ROOT / "shared"
UI_PRESENT = (PC_DIR / "ui").is_dir()
UI_SKIP_REASON = "pc/ui khong co trong goi ban giao — UI nam trong goi PC day du"

SEND_STRINGS = ("sendMessage", "sendPhoto", "sendChatAction", "sendDocument",
                "sendVideo")
VM_PATH_STRINGS = ("/home/hatch", "/home/hatch/workspace")
REAL_HOST_STRINGS = ("bot-api.zaloplatforms.com", "api.telegram.org")


def _py_files(directory):
    return sorted(p for p in directory.rglob("*.py") if p.is_file())


class TestGuards(unittest.TestCase):
    def test_no_send_methods_under_pc(self):
        for path in _py_files(PC_DIR):
            text = path.read_text(encoding="utf-8")
            for banned in SEND_STRINGS:
                self.assertNotIn(
                    banned, text,
                    "%s chứa chuỗi cấm %s" % (path.relative_to(ROOT), banned))

    def test_no_vm_paths_in_pc_and_shared(self):
        for directory in (PC_DIR, SHARED_DIR):
            for path in _py_files(directory):
                text = path.read_text(encoding="utf-8")
                for banned in VM_PATH_STRINGS:
                    self.assertNotIn(
                        banned, text,
                        "%s chứa đường dẫn máy ảo %s"
                        % (path.relative_to(ROOT), banned))

    def test_no_real_api_host_hardcoded(self):
        for directory in (PC_DIR, SHARED_DIR):
            for path in _py_files(directory):
                text = path.read_text(encoding="utf-8")
                for banned in REAL_HOST_STRINGS:
                    self.assertNotIn(
                        banned, text,
                        "%s chứa host thật %s"
                        % (path.relative_to(ROOT), banned))

    def test_no_http_server_in_ear(self):
        ear_dir = PC_DIR / "ear"
        for path in _py_files(ear_dir):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("http.server", text,
                             "%s không được chứa HTTP server" % path.name)
            self.assertNotIn("ThreadingHTTPServer", text, path.name)

    def test_no_message_text_logging_helpers(self):
        # ear_main/poller không được log text tin nhắn: quét mẫu log text.
        for path in _py_files(PC_DIR / "ear"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn('["text"]', text.replace(" ", ""),
                             path.name)

    # -- GĐ3: ranh giới gateway / receiver / UI ---------------------------

    def test_gateway_has_no_post(self):
        text = (PC_DIR / "gateway" / "gateway_main.py").read_text(
            encoding="utf-8")
        self.assertNotIn("def do_POST", text)
        self.assertIn("def do_GET", text)

    def test_receiver_has_no_read_or_control_endpoints(self):
        text = (PC_DIR / "sync_receiver" / "receiver_main.py").read_text(
            encoding="utf-8")
        for method in ("def do_GET", "def do_PUT", "def do_DELETE",
                       "def do_PATCH"):
            self.assertNotIn(method, text, method)
        self.assertIn("def do_POST", text)

    def test_receiver_does_not_touch_token_queue_state(self):
        text = (PC_DIR / "sync_receiver" / "receiver_main.py").read_text(
            encoding="utf-8")
        for banned in (".token", "queue.jsonl", "state.json",
                       "capability.json", "getMe", "getUpdates"):
            self.assertNotIn(banned, text, banned)

    @unittest.skipUnless(UI_PRESENT, UI_SKIP_REASON)
    def test_ui_never_reads_secret_files(self):
        # UI chỉ GHI secret (thêm/thay token) và XÓA secret (xóa bot);
        # không dòng nào đọc nội dung file trong thư mục secrets/.
        for path in _py_files(PC_DIR / "ui"):
            for lineno, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1):
                if '"secrets"' in line or "'secrets'" in line:
                    self.assertNotIn("read_text", line,
                                     "%s:%d" % (path.name, lineno))
                    self.assertNotIn("read_bytes", line,
                                     "%s:%d" % (path.name, lineno))
                    self.assertNotIn('open(', line,
                                     "%s:%d" % (path.name, lineno))
        # Không tên file secret dạng literal trong code UI (tên file
        # dựng từ suffix ở đúng 2 helper ghi/xóa). Regex yêu cầu quote
        # để không khớp nhầm secrets.token_urlsafe của stdlib.
        import re as _re
        for path in _py_files(PC_DIR / "ui"):
            text = path.read_text(encoding="utf-8")
            for banned in (r"""["']\.token["']""",
                           r"""["']\.queue_secret["']""",
                           r"""["']\.sync_secret["']"""):
                self.assertIsNone(
                    _re.search(banned, text),
                    "%s chứa tên file secret %s" % (path.name, banned))

    @unittest.skipUnless(UI_PRESENT, UI_SKIP_REASON)
    def test_verify_token_only_calls_get_me(self):
        text = (PC_DIR / "ui" / "verify_token.py").read_text(
            encoding="utf-8")
        self.assertIn('"getMe"', text)
        for banned in ("getUpdates", "setWebhook", "deleteWebhook",
                       "getWebhookInfo"):
            self.assertNotIn(banned, text, banned)

    @unittest.skipUnless(UI_PRESENT, UI_SKIP_REASON)
    def test_ui_main_binds_loopback_only(self):
        text = (PC_DIR / "ui" / "ui_main.py").read_text(encoding="utf-8")
        self.assertIn("127.0.0.1", text)
        self.assertNotIn('"0.0.0.0"', text)


if __name__ == "__main__":
    unittest.main()
