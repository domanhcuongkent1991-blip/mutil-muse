"""Test shared.zalo_errors: phân loại 2 kênh đủ các dòng bảng."""

import json
import unittest
from pathlib import Path

from shared.errors import ErrorClass
from shared.zalo_errors import classify_code, classify_response

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def load_fixture(name):
    with open(FIXTURES / name, encoding="utf-8") as handle:
        return json.load(handle)


def _resp(http_status=None, body=None, error_code=None, transport_error=None):
    return {"http_status": http_status, "body": body,
            "error_code": error_code, "transport_error": transport_error}


class TestClassifyResponse(unittest.TestCase):
    def test_success_ok_true(self):
        result = classify_response(_resp(200, {"ok": True, "result": {}}))
        self.assertTrue(result.is_success)
        self.assertIsNone(result.error_class)

    def test_success_with_error_code_zero_fixture(self):
        # Traffic that 15/11/2026: moi response thanh cong deu mang
        # error_code 0 kem ok:true. error_code 0 phai la thanh cong.
        body = load_fixture("zalo_getme_success.json")
        result = classify_response(_resp(200, body, error_code=0))
        self.assertTrue(result.is_success)
        self.assertIsNone(result.error_class)

    def test_getwebhookinfo_404_body_channel(self):
        # Loi that ve bang HTTP 200 + body: kenh body thang, khong
        # duoc coi HTTP 200 la thanh cong.
        body = load_fixture("zalo_getwebhookinfo_404.json")
        result = classify_response(_resp(200, body, error_code=404))
        self.assertEqual(result.error_class, ErrorClass.UNKNOWN)
        self.assertTrue(result.signal.startswith("body:"))

    def test_getwebhookinfo_empty_success_fixture(self):
        body = load_fixture("zalo_getwebhookinfo_empty.json")
        result = classify_response(_resp(200, body, error_code=0))
        self.assertTrue(result.is_success)
        self.assertIsNone(result.error_class)

    def test_408_is_normal_not_error(self):
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 408}, error_code=408))
        self.assertTrue(result.is_no_new_messages)
        self.assertIsNone(result.error_class)
        self.assertFalse(result.is_error)

    def test_408_via_http_status_only(self):
        result = classify_response(_resp(408, None))
        self.assertTrue(result.is_no_new_messages)
        self.assertIsNone(result.error_class)

    def test_body_error_code_beats_http_status(self):
        # HTTP 200 + mã trong body: ưu tiên body.
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 401}, error_code=401))
        self.assertEqual(result.error_class, ErrorClass.TOKEN_INVALID)
        # HTTP 429 + body nói 401: ưu tiên body.
        result = classify_response(
            _resp(429, {"ok": False, "error_code": 401}, error_code=401))
        self.assertEqual(result.error_class, ErrorClass.TOKEN_INVALID)

    def test_http_status_fallback_when_body_unparseable(self):
        result = classify_response(_resp(401, "not json at all"))
        self.assertEqual(result.error_class, ErrorClass.TOKEN_INVALID)
        result = classify_response(_resp(429, None))
        self.assertEqual(result.error_class, ErrorClass.RATE_LIMITED)
        self.assertTrue(result.quota_suspect)

    def test_401_token_invalid(self):
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 401}, error_code=401))
        self.assertEqual(result.error_class, ErrorClass.TOKEN_INVALID)

    def test_403_poll_vs_send(self):
        poll = classify_response(
            _resp(200, {"ok": False, "error_code": 403}, error_code=403),
            direction="poll")
        self.assertEqual(poll.error_class, ErrorClass.TOKEN_INVALID)
        send = classify_response(
            _resp(200, {"ok": False, "error_code": 403}, error_code=403),
            direction="send")
        self.assertEqual(send.error_class, ErrorClass.UNKNOWN)
        # Kênh HTTP cũng tách poll/gửi.
        self.assertEqual(
            classify_response(_resp(403, None), direction="poll").error_class,
            ErrorClass.TOKEN_INVALID)
        self.assertEqual(
            classify_response(_resp(403, None), direction="send").error_class,
            ErrorClass.UNKNOWN)

    def test_429_rate_limited_quota_suspect(self):
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 429}, error_code=429))
        self.assertEqual(result.error_class, ErrorClass.RATE_LIMITED)
        self.assertTrue(result.quota_suspect)

    def test_410_chat_gone(self):
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 410}, error_code=410))
        self.assertEqual(result.error_class, ErrorClass.CHAT_GONE)

    def test_400_permanent(self):
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 400}, error_code=400))
        self.assertEqual(result.error_class, ErrorClass.PERMANENT)

    def test_unknown_code(self):
        result = classify_response(
            _resp(200, {"ok": False, "error_code": 418}, error_code=418))
        self.assertEqual(result.error_class, ErrorClass.UNKNOWN)

    def test_transport_error_retryable(self):
        result = classify_response(_resp(transport_error="URLError: boom"))
        self.assertEqual(result.error_class, ErrorClass.RETRYABLE_NETWORK)

    def test_no_signal_unknown(self):
        result = classify_response(_resp())
        self.assertEqual(result.error_class, ErrorClass.UNKNOWN)

    def test_http_200_without_ok_unknown(self):
        result = classify_response(_resp(200, {"something": "else"}))
        self.assertEqual(result.error_class, ErrorClass.UNKNOWN)

    def test_error_code_string_normalized(self):
        result = classify_response(
            _resp(200, {"ok": False, "error_code": "401"}))
        self.assertEqual(result.error_class, ErrorClass.TOKEN_INVALID)

    def test_bad_direction_rejected(self):
        with self.assertRaises(ValueError):
            classify_response(_resp(200, {"ok": True}), direction="sideways")


class TestClassifyCode(unittest.TestCase):
    def test_all_rows(self):
        self.assertTrue(classify_code(0).is_success)
        self.assertIsNone(classify_code(0).error_class)
        self.assertTrue(classify_code("0").is_success)
        self.assertEqual(classify_code(401).error_class,
                         ErrorClass.TOKEN_INVALID)
        self.assertEqual(classify_code(429).error_class,
                         ErrorClass.RATE_LIMITED)
        self.assertTrue(classify_code(429).quota_suspect)
        self.assertEqual(classify_code(410).error_class, ErrorClass.CHAT_GONE)
        self.assertEqual(classify_code(400).error_class, ErrorClass.PERMANENT)
        self.assertEqual(classify_code(500).error_class,
                         ErrorClass.RETRYABLE_NETWORK)
        self.assertTrue(classify_code(408).is_no_new_messages)


if __name__ == "__main__":
    unittest.main()
