#!/usr/bin/env python3
"""Test đợt vá sau GĐ0 — nhóm 4: giới hạn đăng nhập theo IP.

Lỗi thật: UI bind loopback, truy cập qua Tailscale Serve nên peer TCP
luôn là 127.0.0.1 — dùng peer làm khóa thì mọi IP thật gộp chung 1
bucket, giới hạn theo IP thành hư. Sửa: peer loopback + có
X-Forwarded-For thì lấy mục cuối phân tích được; peer không loopback
thì bỏ qua header. Thêm khóa luồng cho chu trình đọc-sửa-ghi
login_attempts.json (ThreadingHTTPServer).
"""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from pc.ui import ui_auth
from pc.ui.ui_main import resolve_client_ip


class TestResolveClientIp(unittest.TestCase):
    def test_loopback_single_forwarded_ip(self):
        self.assertEqual(
            resolve_client_ip("127.0.0.1",
                              {"x-forwarded-for": "100.64.0.5"}),
            "100.64.0.5")

    def test_loopback_chain_takes_last_parseable(self):
        # Mục đầu chuỗi có thể do client tự bịa; mục cuối là của
        # proxy gần nhất thêm vào.
        self.assertEqual(
            resolve_client_ip(
                "127.0.0.1",
                {"x-forwarded-for": "203.0.113.9, 100.64.0.5"}),
            "100.64.0.5")

    def test_loopback_chain_skips_junk_entries(self):
        self.assertEqual(
            resolve_client_ip(
                "127.0.0.1",
                {"x-forwarded-for": "khong-phai-ip, 100.64.0.7"}),
            "100.64.0.7")

    def test_loopback_unparseable_header_falls_back_to_peer(self):
        self.assertEqual(
            resolve_client_ip("127.0.0.1",
                              {"x-forwarded-for": "nonsense,,,"}),
            "127.0.0.1")

    def test_loopback_no_header_returns_peer(self):
        self.assertEqual(resolve_client_ip("127.0.0.1", {}), "127.0.0.1")
        self.assertEqual(resolve_client_ip("::1", {}), "::1")

    def test_non_loopback_peer_ignores_header(self):
        self.assertEqual(
            resolve_client_ip("192.168.1.10",
                              {"x-forwarded-for": "100.64.0.5"}),
            "192.168.1.10")

    def test_ipv4_with_port(self):
        self.assertEqual(
            resolve_client_ip("127.0.0.1",
                              {"x-forwarded-for": "100.64.0.5:51234"}),
            "100.64.0.5")

    def test_bracketed_ipv6_with_port(self):
        self.assertEqual(
            resolve_client_ip("127.0.0.1",
                              {"x-forwarded-for": "[2001:db8::1]:443"}),
            "2001:db8::1")

    def test_ip_normalized_to_canonical_form(self):
        self.assertEqual(
            resolve_client_ip("127.0.0.1",
                              {"x-forwarded-for": "0:0:0:0:0:0:0:1"}),
            "::1")

    def test_headers_not_a_dict(self):
        self.assertEqual(resolve_client_ip("127.0.0.1", None), "127.0.0.1")


class TestAttemptsConcurrency(unittest.TestCase):
    def test_concurrent_failures_lose_no_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = time.time()
            threads = []
            errors = []

            def record_many():
                try:
                    for _ in range(10):
                        ui_auth.record_login_failure(root, "100.64.0.5",
                                                     now=now)
                except Exception as exc:  # noqa: BLE001 - thu lỗi về assert
                    errors.append(exc)

            for _ in range(10):
                thread = threading.Thread(target=record_many)
                threads.append(thread)
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            data = ui_auth._load_attempts(root)
            self.assertEqual(len(data["by_ip"]["100.64.0.5"]), 100)
            self.assertEqual(len(data["global"]), 100)

    def test_ips_counted_separately_in_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = time.time()
            for _ in range(3):
                ui_auth.record_login_failure(root, "100.64.0.5", now=now)
            for _ in range(2):
                ui_auth.record_login_failure(root, "100.64.0.9", now=now)
            data = ui_auth._load_attempts(root)
            self.assertEqual(len(data["by_ip"]["100.64.0.5"]), 3)
            self.assertEqual(len(data["by_ip"]["100.64.0.9"]), 2)
            self.assertEqual(len(data["global"]), 5)

    def test_five_failures_block_that_ip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = time.time()
            for _ in range(5):
                ui_auth.record_login_failure(root, "100.64.0.5", now=now)
            self.assertFalse(ui_auth.login_allowed(root, "100.64.0.5",
                                                   now=now))
            # Bucket toàn cục cũng đầy (5) nên IP khác cũng bị chặn —
            # đó là lớp toàn cục, không phải lỗi đếm theo IP.
            data = ui_auth._load_attempts(root)
            self.assertEqual(len(data["by_ip"]["100.64.0.5"]), 5)
            self.assertNotIn("100.64.0.9", data["by_ip"])

    def test_attempts_file_is_json_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ui_auth.record_login_failure(root, "100.64.0.5")
            raw = json.loads((root / "ui-config"
                              / "login_attempts.json").read_text())
            self.assertIn("by_ip", raw)
            self.assertIn("100.64.0.5", raw["by_ip"])


if __name__ == "__main__":
    unittest.main()
