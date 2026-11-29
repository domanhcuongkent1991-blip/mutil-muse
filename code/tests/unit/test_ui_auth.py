#!/usr/bin/env python3
"""Test xác thực UI (pc/ui/ui_auth.py): hash scrypt, phiên phía server,
giới hạn đăng nhập. Dùng tham số scrypt NHỎ cho nhanh — tham số thật
(N=2^17) đã kiểm chứng chạy được (~1,4s) ở vòng code, không chạy lại
trong suite. unittest, stdlib-only."""

import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path

from pc.ui import ui_auth

NOW = 1793000000.0
SMALL = {"n": 2 ** 10, "r": 8, "p": 1}


class AuthFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)


class TestPasswordHash(AuthFixture):
    def test_hash_verify_roundtrip(self):
        stored = ui_auth.hash_password("mat-khau-dai-123", **SMALL)
        self.assertTrue(ui_auth.verify_password("mat-khau-dai-123", stored))

    def test_wrong_password_fails(self):
        stored = ui_auth.hash_password("mat-khau-dai-123", **SMALL)
        self.assertFalse(ui_auth.verify_password("sai", stored))
        self.assertFalse(ui_auth.verify_password("", stored))

    def test_hash_format_carries_params(self):
        stored = ui_auth.hash_password("x" * 12, **SMALL)
        parts = stored.split("$")
        self.assertEqual(parts[0], "scrypt")
        self.assertEqual(parts[1:4], ["1024", "8", "1"])
        self.assertEqual(len(parts), 6)

    def test_different_salts_different_hashes(self):
        first = ui_auth.hash_password("same-password", **SMALL)
        second = ui_auth.hash_password("same-password", **SMALL)
        self.assertNotEqual(first, second)
        self.assertTrue(ui_auth.verify_password("same-password", first))
        self.assertTrue(ui_auth.verify_password("same-password", second))

    def test_malformed_stored_never_raises(self):
        for bad in ("", "scrypt", "scrypt$1$2$3", "scrypt$a$b$c$d$e",
                    "md5$1$2$3$salt$hash", None, 123):
            self.assertFalse(ui_auth.verify_password("x", bad))

    def test_default_params_are_2_to_17(self):
        self.assertEqual(ui_auth.SCRYPT_N, 2 ** 17)
        self.assertEqual(ui_auth.SCRYPT_R, 8)
        self.assertEqual(ui_auth.SCRYPT_P, 1)

    def test_session_lifetime_within_8_to_12_hours(self):
        self.assertGreaterEqual(ui_auth.SESSION_LIFETIME_SECONDS, 8 * 3600)
        self.assertLessEqual(ui_auth.SESSION_LIFETIME_SECONDS, 12 * 3600)


class TestPasswordFile(AuthFixture):
    def test_load_missing_returns_none(self):
        self.assertIsNone(ui_auth.load_password_hash(self.root))

    def test_set_password_writes_600_and_verifies(self):
        ui_auth.set_password(self.root, "mat-khau-moi-456", **SMALL)
        path = ui_auth.password_hash_path(self.root)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        stored = ui_auth.load_password_hash(self.root)
        self.assertTrue(ui_auth.verify_password("mat-khau-moi-456", stored))

    def test_set_password_revokes_all_sessions(self):
        ui_auth.set_password(self.root, "mat-khau-1", **SMALL)
        token, _ = ui_auth.create_session(self.root, now=NOW)
        self.assertIsNotNone(ui_auth.get_session(self.root, token, now=NOW))
        ui_auth.set_password(self.root, "mat-khau-2", **SMALL)
        self.assertIsNone(ui_auth.get_session(self.root, token, now=NOW))


class TestSessions(AuthFixture):
    def test_create_and_get_session(self):
        token, csrf = ui_auth.create_session(self.root, ip="1.2.3.4",
                                             now=NOW)
        self.assertNotEqual(token, csrf)
        self.assertGreaterEqual(len(token), 32)
        session = ui_auth.get_session(self.root, token, now=NOW)
        self.assertIsNotNone(session)
        self.assertEqual(session["csrf_token"], csrf)
        self.assertEqual(session["ip"], "1.2.3.4")

    def test_session_file_is_600(self):
        token, _ = ui_auth.create_session(self.root, now=NOW)
        sessions = list((self.root / "ui-config" / "sessions").iterdir())
        self.assertEqual(len(sessions), 1)
        self.assertEqual(stat.S_IMODE(sessions[0].stat().st_mode), 0o600)
        # Tên file là hash, không phải token.
        self.assertNotIn(token, sessions[0].name)

    def test_unknown_token_returns_none(self):
        self.assertIsNone(ui_auth.get_session(self.root, "nope", now=NOW))
        self.assertIsNone(ui_auth.get_session(self.root, "", now=NOW))
        self.assertIsNone(ui_auth.get_session(self.root, None, now=NOW))

    def test_expired_session_returns_none_and_removes_file(self):
        token, _ = ui_auth.create_session(self.root, now=NOW, lifetime=60)
        self.assertIsNotNone(
            ui_auth.get_session(self.root, token, now=NOW + 59))
        self.assertIsNone(
            ui_auth.get_session(self.root, token, now=NOW + 61))
        sessions = list((self.root / "ui-config" / "sessions").iterdir())
        self.assertEqual(sessions, [])

    def test_revoke_session(self):
        token, _ = ui_auth.create_session(self.root, now=NOW)
        ui_auth.revoke_session(self.root, token)
        self.assertIsNone(ui_auth.get_session(self.root, token, now=NOW))

    def test_revoke_all_sessions(self):
        tokens = [ui_auth.create_session(self.root, now=NOW)[0]
                  for _ in range(3)]
        ui_auth.revoke_all_sessions(self.root)
        for token in tokens:
            self.assertIsNone(ui_auth.get_session(self.root, token, now=NOW))

    def test_two_sessions_have_distinct_tokens_and_csrf(self):
        first = ui_auth.create_session(self.root, now=NOW)
        second = ui_auth.create_session(self.root, now=NOW)
        self.assertNotEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])


class TestLoginRateLimit(AuthFixture):
    def test_five_failures_blocks_ip(self):
        for i in range(5):
            self.assertTrue(
                ui_auth.login_allowed(self.root, "1.2.3.4", now=NOW + i))
            ui_auth.record_login_failure(self.root, "1.2.3.4", now=NOW + i)
        self.assertFalse(ui_auth.login_allowed(self.root, "1.2.3.4",
                                               now=NOW + 10))

    def test_window_expiry_unblocks(self):
        for i in range(5):
            ui_auth.record_login_failure(self.root, "1.2.3.4", now=NOW + i)
        self.assertFalse(ui_auth.login_allowed(self.root, "1.2.3.4",
                                               now=NOW + 10))
        self.assertTrue(ui_auth.login_allowed(
            self.root, "1.2.3.4", now=NOW + 901))

    def test_global_limit_blocks_other_ip_too(self):
        for i in range(5):
            ui_auth.record_login_failure(self.root, "1.2.3.4", now=NOW + i)
        self.assertFalse(ui_auth.login_allowed(self.root, "5.6.7.8",
                                               now=NOW + 10))

    def test_success_clears_ip_and_global_history(self):
        # QUYẾT ĐỢT A 21/11 — ĐỔI HÀNH VI CÓ CHỦ ĐÍCH (thay test cũ
        # test_success_clears_ip_history_only): hành vi cũ chỉ xóa
        # by_ip, giữ nguyên bộ đếm global -> sau khi đăng nhập đúng,
        # chủ nhân vẫn bị khóa khỏi UI 15 phút (chỉ cần 1 lần sai
        # nữa là đủ 5 global). Hành vi mới: đăng nhập đúng xóa CẢ
        # global. Rủi ro gần như bằng 0 vì chỉ người nhập đúng mật
        # khẩu mới reset được bộ đếm.
        for i in range(4):
            ui_auth.record_login_failure(self.root, "1.2.3.4", now=NOW + i)
        ui_auth.record_login_success(self.root, "1.2.3.4", now=NOW + 10)
        # NS-01 (audit đợt A 21/11): ghim trực tiếp nửa by_ip — chỉ
        # assert login_allowed chưa đủ vì 4 lần sai < ngưỡng 5 nên
        # login_allowed vẫn True dù by_ip còn nguyên.
        self.assertIsNone(
            ui_auth._load_attempts(self.root)["by_ip"].get("1.2.3.4"))
        # Bộ đếm toàn cục đã rỗng ngay sau khi đăng nhập đúng.
        self.assertEqual(ui_auth._load_attempts(self.root)["global"], [])
        # IP này lại được thử, và IP khác cũng không bị chặn nữa.
        self.assertTrue(ui_auth.login_allowed(self.root, "1.2.3.4",
                                              now=NOW + 11))
        self.assertTrue(ui_auth.login_allowed(self.root, "5.6.7.8",
                                              now=NOW + 11))
        # 1 lần sai nữa KHÔNG đủ khóa (global mới bắt đầu từ 0):
        # cần đủ 5 lần sai mới chặn IP khác.
        ui_auth.record_login_failure(self.root, "1.2.3.4", now=NOW + 12)
        self.assertTrue(ui_auth.login_allowed(self.root, "5.6.7.8",
                                              now=NOW + 13))
        for i in range(4):
            ui_auth.record_login_failure(self.root, "1.2.3.4",
                                         now=NOW + 14 + i)
        self.assertFalse(ui_auth.login_allowed(self.root, "5.6.7.8",
                                               now=NOW + 20))

    def test_success_keeps_other_ip_history(self):
        # Đăng nhập đúng chỉ xóa global + lịch sử của IP đó,
        # KHÔNG xóa lịch sử sai của IP khác.
        for i in range(4):
            ui_auth.record_login_failure(self.root, "5.6.7.8", now=NOW + i)
        ui_auth.record_login_success(self.root, "1.2.3.4", now=NOW + 10)
        self.assertEqual(ui_auth._load_attempts(self.root)["global"], [])
        self.assertEqual(
            len(ui_auth._load_attempts(self.root)["by_ip"]["5.6.7.8"]), 4)


    def test_limits_constants(self):
        self.assertEqual(ui_auth.LOGIN_MAX_FAILURES, 5)
        self.assertEqual(ui_auth.LOGIN_WINDOW_SECONDS, 15 * 60)


class TestVerifyPasswordConcurrency(AuthFixture):
    """#5 (đợt A 21/11): scrypt N=2^17 tốn ~134 MB/lần — giới hạn
    tối đa 2 lần chạy đồng thời bằng Semaphore, tránh bùng RAM khi
    nhiều request đăng nhập song song. Tham số N giữ nguyên 2^17."""

    def _stored_for_fake(self):
        # Hash giả mà hàm scrypt giả trả về đúng digest mong đợi:
        # 32 byte "A", muối 16 byte 0.
        return "scrypt$1024$8$1$%s$%s" % (
            ("00" * 16), ("41" * 32))

    def test_parallel_verify_runs_at_most_two_scrypt_at_once(self):
        import hashlib

        real_scrypt = hashlib.scrypt
        counter_lock = threading.Lock()
        state = {"current": 0, "peak": 0}

        def slow_fake(password, *, salt, n, r, p, dklen, maxmem=None):
            with counter_lock:
                state["current"] += 1
                state["peak"] = max(state["peak"], state["current"])
            try:
                time.sleep(0.05)
            finally:
                with counter_lock:
                    state["current"] -= 1
            return b"A" * dklen

        hashlib.scrypt = slow_fake
        try:
            stored = self._stored_for_fake()
            results = []
            errors = []

            def worker():
                try:
                    results.append(
                        ui_auth.verify_password("bat-ky", stored))
                except Exception as exc:  # noqa: BLE001 - ghi lại lỗi luồng
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            self.assertEqual(errors, [])
            self.assertEqual(results, [True] * 6)
            self.assertLessEqual(state["peak"], 2)
            self.assertGreaterEqual(state["peak"], 2)
        finally:
            hashlib.scrypt = real_scrypt

    def test_semaphore_released_when_scrypt_raises(self):
        import hashlib

        real_scrypt = hashlib.scrypt

        def raising_fake(password, *, salt, n, r, p, dklen, maxmem=None):
            raise ValueError("scrypt loi gia lap")

        hashlib.scrypt = raising_fake
        try:
            stored = self._stored_for_fake()
            # 2 lần lỗi liên tiếp: nếu semaphore không được trả thì
            # cả 2 giấy phép đều kẹt sau 2 lần này.
            self.assertFalse(ui_auth.verify_password("x", stored))
            self.assertFalse(ui_auth.verify_password("x", stored))
        finally:
            hashlib.scrypt = real_scrypt
        # Scrypt thật vẫn chạy được ngay sau đó -> semaphore đã trả.
        stored = ui_auth.hash_password("mat-khau-dai-123", **SMALL)
        self.assertTrue(ui_auth.verify_password("mat-khau-dai-123", stored))


if __name__ == "__main__":
    unittest.main()
