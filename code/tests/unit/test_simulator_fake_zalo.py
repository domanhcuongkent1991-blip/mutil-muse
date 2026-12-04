#!/usr/bin/env python3
"""Test may chu Zalo gia + fixture hoi quy. Chi dung thu vien chuan.

Chay 1 lenh tu thu muc `multibot-code/`:
    python3 -m unittest discover -s tests/unit -v

Moi test khoi dong may chu gia tren cong tam (localhost), xong tat sach.
Khong goi mang that, khong token that — chi token gia `TEST_TOKEN_*`.
"""

import http.client
import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "simulators"))

try:
    from fake_zalo_server import FakeZaloServer  # noqa: E402
except ImportError:
    # Cay PC khong co simulators/ (pham vi khac) — bo qua co
    # ly do thay vi loi nap module (don test 04/12/2026).
    raise unittest.SkipTest(
        "thieu simulators/fake_zalo_server.py trong cay nay "
        "(pham vi PC khong co) — bo qua test may chu Zalo gia")

FIXTURES = ROOT / "tests" / "fixtures"
TOKEN_A = "TEST_TOKEN_DUMMY_A"
TOKEN_B = "TEST_TOKEN_DUMMY_B"
GROUP_CHAT = "zgr-aaaa1111bbbb2222cccc"


def load_fixture(name):
    with open(FIXTURES / name, encoding="utf-8") as f:
        return json.load(f)


class Client:
    """Client HTTP toi gian (http.client), noi moi request 1 ket noi."""

    def __init__(self, port, timeout=5):
        self.port = port
        self.timeout = timeout

    def request(self, method, path, body=None, timeout=None):
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.port,
            timeout=self.timeout if timeout is None else timeout)
        try:
            payload = None
            headers = {}
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                parsed = None
            return resp.status, parsed, raw
        finally:
            conn.close()

    def bot(self, token, method, body=None, timeout=None):
        return self.request(
            "POST", "/bot%s/%s" % (token, method),
            body={} if body is None else body, timeout=timeout)

    def control_get(self, path):
        return self.request("GET", path)

    def control_post(self, path, body=None):
        return self.request("POST", path, body={} if body is None else body)


class FakeZaloTestCase(unittest.TestCase):
    def setUp(self):
        self.server = FakeZaloServer(
            tokens=[TOKEN_A], empty_poll_wait_seconds=0.05)
        self.port = self.server.start()
        self.client = Client(self.port)
        self.addCleanup(self.server.stop)

    def start_extra_server(self, **kwargs):
        server = FakeZaloServer(**kwargs)
        server.start()
        self.addCleanup(server.stop)
        return server


class TestBasics(FakeZaloTestCase):
    def test_getme_ok(self):
        status, body, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        result = body["result"]
        self.assertIsInstance(result["id"], int)
        self.assertEqual(result["account_name"], "Fake Bot")
        self.assertEqual(result["account_type"], "BASIC")
        self.assertTrue(result["can_join_groups"])

    def test_unknown_token_401(self):
        status, body, _ = self.client.bot("TOKEN_LA_KHONG_CO", "getMe")
        self.assertEqual(status, 401)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error_code"], 401)

    def test_token_with_colon(self):
        server = self.start_extra_server(
            tokens=["12345:FAKE_SECRET"], empty_poll_wait_seconds=0.05)
        client = Client(server.port)
        status, body, _ = client.bot("12345:FAKE_SECRET", "getMe")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_binds_localhost_only(self):
        self.assertEqual(self.server._httpd.server_address[0], "127.0.0.1")
        with self.assertRaises(ValueError):
            FakeZaloServer(host="0.0.0.0")
        with self.assertRaises(ValueError):
            FakeZaloServer(tokens=[""])

    def test_unknown_method_404(self):
        status, body, _ = self.client.bot(TOKEN_A, "noSuchMethod")
        self.assertEqual(status, 404)
        self.assertEqual(body["error_code"], 404)

    def test_unknown_path_404(self):
        status, _, _ = self.client.request("GET", "/duong-dan-la")
        self.assertEqual(status, 404)


class TestGetUpdates(FakeZaloTestCase):
    def test_empty_returns_408_body_quickly(self):
        # Mac dinh: HTTP 200 + body error_code 408 (xem ghi chu U2 trong
        # fake_zalo_server.py). Cho ngan ~0.05s, KHONG cho du 50s.
        started = time.monotonic()
        status, body, _ = self.client.bot(TOKEN_A, "getUpdates",
                                          {"timeout": 50})
        elapsed = time.monotonic() - started
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error_code"], 408)
        self.assertLess(elapsed, 2.0)

    def test_empty_poll_http_status_configurable(self):
        status, _, _ = self.client.control_post(
            "/__control/config", {"empty_poll_http_status": 408})
        self.assertEqual(status, 200)
        status, body, _ = self.client.bot(TOKEN_A, "getUpdates",
                                          {"timeout": 50})
        self.assertEqual(status, 408)
        self.assertEqual(body["error_code"], 408)

    def test_inject_then_getupdates_returns_single_dict(self):
        event = load_fixture("zalo_group_tag.json")
        status, body, _ = self.client.control_post(
            "/__control/inject", event)
        self.assertEqual(status, 200)
        self.assertEqual(body["queued"], 1)
        status, body, _ = self.client.bot(TOKEN_A, "getUpdates",
                                          {"timeout": 50})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIsInstance(body["result"], dict)  # KHONG phai list
        self.assertEqual(body["result"]["message"]["message_id"],
                         "aaaa1111bbbb2222cccc0001")
        # Hang doi da het: lan ke tiep tra 408.
        _, body, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertEqual(body["error_code"], 408)

    def test_fifo_order(self):
        first = load_fixture("zalo_dm.json")
        second = load_fixture("zalo_group_tag.json")
        self.client.control_post("/__control/inject", {"events": [first, second]})
        _, body1, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        _, body2, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertEqual(body1["result"]["message"]["message_id"],
                         "aaaa1111bbbb2222cccc0003")
        self.assertEqual(body2["result"]["message"]["message_id"],
                         "aaaa1111bbbb2222cccc0001")

    def test_list_mode_returns_list(self):
        server = self.start_extra_server(
            tokens=[TOKEN_A], empty_poll_wait_seconds=0.05,
            get_updates_returns_list=True)
        client = Client(server.port)
        client.control_post("/__control/inject",
                            load_fixture("zalo_group_tag.json"))
        _, body, _ = client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertIsInstance(body["result"], list)
        self.assertEqual(len(body["result"]), 1)

    def test_list_mode_toggle_via_config(self):
        self.client.control_post("/__control/config",
                                 {"get_updates_returns_list": True})
        self.client.control_post("/__control/inject",
                                 load_fixture("zalo_dm.json"))
        _, body, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertIsInstance(body["result"], list)

    def test_concurrent_pollers_no_duplicate_delivery(self):
        # 10 poller cung luc, 5 event: moi event chi toi dung 1 poller,
        # 5 poller con lai nhan 408. Kiem tra thread-safe cua hang doi.
        names = ["zalo_group_tag.json", "zalo_group_reply.json",
                 "zalo_dm.json", "zalo_unsupported.json",
                 "zalo_file_hint.json"]
        self.client.control_post(
            "/__control/inject",
            {"events": [load_fixture(n) for n in names]})
        results = []
        results_lock = threading.Lock()

        def poll():
            _, body, _ = self.client.bot(TOKEN_A, "getUpdates",
                                         {"timeout": 50}, timeout=5)
            with results_lock:
                results.append(body)

        threads = [threading.Thread(target=poll, daemon=True)
                   for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(len(results), 10)
        got_events = [r for r in results if r.get("ok")]
        got_408 = [r for r in results if r.get("error_code") == 408]
        self.assertEqual(len(got_events), 5)
        self.assertEqual(len(got_408), 5)
        ids = [r["result"]["message"]["message_id"] for r in got_events]
        self.assertEqual(len(set(ids)), 5)  # khong event nao giao 2 lan

    def test_event_injected_during_wait_is_returned(self):
        server = self.start_extra_server(
            tokens=[TOKEN_A], empty_poll_wait_seconds=1.0)
        client = Client(server.port)
        outcome = {}

        def poll():
            outcome["res"] = client.bot(TOKEN_A, "getUpdates",
                                        {"timeout": 50}, timeout=5)

        thread = threading.Thread(target=poll, daemon=True)
        thread.start()
        time.sleep(0.2)
        client.control_post("/__control/inject",
                            load_fixture("zalo_group_tag.json"))
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        status, body, _ = outcome["res"]
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["result"]["message"]["message_id"],
                         "aaaa1111bbbb2222cccc0001")


class TestSending(FakeZaloTestCase):
    def test_sendmessage_ok_and_ledger(self):
        status, body, _ = self.client.bot(
            TOKEN_A, "sendMessage", {"chat_id": GROUP_CHAT, "text": "Tin gia"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["result"]["message_id"].startswith("fake-msg-"))
        _, sent, _ = self.client.control_get("/__control/sent")
        self.assertEqual(len(sent["sent"]), 1)
        entry = sent["sent"][0]
        self.assertEqual(entry["method"], "sendMessage")
        self.assertEqual(entry["chat_id"], GROUP_CHAT)
        self.assertEqual(entry["text"], "Tin gia")
        self.assertEqual(entry["message_id"], body["result"]["message_id"])

    def test_sendmessage_boundary_2000_ok_2001_rejected(self):
        status, _, _ = self.client.bot(
            TOKEN_A, "sendMessage",
            {"chat_id": GROUP_CHAT, "text": "x" * 2000})
        self.assertEqual(status, 200)
        status, body, _ = self.client.bot(
            TOKEN_A, "sendMessage",
            {"chat_id": GROUP_CHAT, "text": "x" * 2001})
        self.assertEqual(status, 400)
        self.assertEqual(body["error_code"], 400)
        # Tin qua dai KHONG duoc ghi vao so.
        _, sent, _ = self.client.control_get("/__control/sent")
        self.assertEqual(len(sent["sent"]), 1)

    def test_sendmessage_missing_fields_400(self):
        status, body, _ = self.client.bot(
            TOKEN_A, "sendMessage", {"chat_id": GROUP_CHAT})
        self.assertEqual(status, 400)
        status, _, _ = self.client.bot(
            TOKEN_A, "sendMessage", {"text": "Tin gia"})
        self.assertEqual(status, 400)
        status, _, _ = self.client.bot(
            TOKEN_A, "sendMessage",
            {"chat_id": GROUP_CHAT, "text": 123})
        self.assertEqual(status, 400)

    def test_sendmessage_unique_ids(self):
        ids = set()
        for _ in range(3):
            _, body, _ = self.client.bot(
                TOKEN_A, "sendMessage",
                {"chat_id": GROUP_CHAT, "text": "Tin gia"})
            ids.add(body["result"]["message_id"])
        self.assertEqual(len(ids), 3)

    def test_sendmessage_no_id_mode(self):
        server = self.start_extra_server(
            tokens=[TOKEN_A], empty_poll_wait_seconds=0.05,
            send_returns_message_id=False)
        client = Client(server.port)
        _, body, _ = client.bot(
            TOKEN_A, "sendMessage", {"chat_id": GROUP_CHAT, "text": "Tin gia"})
        self.assertEqual(body, {"ok": True, "result": True})
        _, sent, _ = client.control_get("/__control/sent")
        self.assertIsNone(sent["sent"][0]["message_id"])

    def test_sendmessage_no_id_toggle_via_config(self):
        self.client.control_post("/__control/config",
                                 {"send_returns_message_id": False})
        _, body, _ = self.client.bot(
            TOKEN_A, "sendMessage", {"chat_id": GROUP_CHAT, "text": "Tin gia"})
        self.assertEqual(body, {"ok": True, "result": True})

    def test_sendchataction_ok_and_ledger(self):
        status, body, _ = self.client.bot(
            TOKEN_A, "sendChatAction",
            {"chat_id": GROUP_CHAT, "action": "typing"})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": True, "result": True})
        _, sent, _ = self.client.control_get("/__control/sent")
        self.assertEqual(len(sent["sent"]), 0)
        self.assertEqual(len(sent["actions"]), 1)
        self.assertEqual(sent["actions"][0]["action"], "typing")
        self.assertEqual(sent["actions"][0]["chat_id"], GROUP_CHAT)

    def test_sendchataction_missing_chat_id_400(self):
        status, _, _ = self.client.bot(
            TOKEN_A, "sendChatAction", {"action": "typing"})
        self.assertEqual(status, 400)

    def test_sendphoto_url_ok(self):
        status, body, _ = self.client.bot(
            TOKEN_A, "sendPhoto",
            {"chat_id": GROUP_CHAT,
             "photo": "https://example.invalid/anh-gia.jpg",
             "caption": "Chu thich gia"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        _, sent, _ = self.client.control_get("/__control/sent")
        self.assertEqual(sent["sent"][0]["method"], "sendPhoto")
        self.assertEqual(sent["sent"][0]["photo"],
                         "https://example.invalid/anh-gia.jpg")

    def test_sendphoto_non_url_400(self):
        bad_photos = [
            {"file_id": "abc"},  # dict
            ["https://example.invalid/a.jpg"],  # list
            "data:image/png;base64,iVBORw0KGgo=",  # base64
            "/duong/dan/file.jpg",  # duong dan file
            "ftp://example.invalid/a.jpg",  # scheme khac
        ]
        for photo in bad_photos:
            status, body, _ = self.client.bot(
                TOKEN_A, "sendPhoto",
                {"chat_id": GROUP_CHAT, "photo": photo})
            self.assertEqual(status, 400, "photo=%r" % (photo,))
            self.assertEqual(body["error_code"], 400)
        _, sent, _ = self.client.control_get("/__control/sent")
        self.assertEqual(len(sent["sent"]), 0)

    def test_senddocument_and_getfile_404(self):
        for method in ("sendDocument", "getFile"):
            status, body, _ = self.client.bot(
                TOKEN_A, method, {"chat_id": GROUP_CHAT})
            self.assertEqual(status, 404, method)
            self.assertEqual(body["error_code"], 404)

    def test_getwebhookinfo_never_set_404(self):
        # Hanh vi that 15/11/2026: bot chua bao gio dat webhook tra
        # HTTP 200 + body 404 (khong phai stub url rong).
        status, body, _ = self.client.bot(TOKEN_A, "getWebhookInfo")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": False, "error_code": 404,
                                "description": "Not Found"})


class TestErrorScripts(FakeZaloTestCase):
    def _set_script(self, mode, count, **extra):
        payload = {"mode": mode, "count": count}
        payload.update(extra)
        status, body, _ = self.client.control_post(
            "/__control/script", payload)
        self.assertEqual(status, 200, body)
        return body

    def test_script_429_with_retry_after_then_recover(self):
        self._set_script("429_with_retry_after", 2, retry_after=7)
        for _ in range(2):
            status, body, _ = self.client.bot(TOKEN_A, "getMe")
            self.assertEqual(status, 429)
            self.assertEqual(body["error_code"], 429)
            self.assertEqual(body["parameters"]["retry_after"], 7)
        status, body, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_script_429_no_retry_after(self):
        self._set_script("429_no_retry_after", 1)
        status, body, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 429)
        self.assertEqual(body["error_code"], 429)
        self.assertNotIn("parameters", body)
        self.assertNotIn("retry_after", json.dumps(body))
        status, _, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)

    def test_script_401_then_recover(self):
        self._set_script("401", 3)
        for _ in range(3):
            status, body, _ = self.client.bot(TOKEN_A, "getUpdates",
                                              {"timeout": 50})
            self.assertEqual(status, 401)
            self.assertEqual(body["error_code"], 401)
        _, body, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertEqual(body["error_code"], 408)  # het kich ban -> rong

    def test_script_403_410_500(self):
        for mode, code in (("403", 403), ("410", 410), ("500", 500)):
            self._set_script(mode, 1)
            status, body, _ = self.client.bot(TOKEN_A, "getMe")
            self.assertEqual(status, code, mode)
            self.assertEqual(body["error_code"], code)
            status, _, _ = self.client.bot(TOKEN_A, "getMe")
            self.assertEqual(status, 200, mode)

    def test_script_http_status_override_200_with_body(self):
        # Bien the HTTP 200 + body loi (nguon thu cap thu 2) — kiem tra
        # phan loai 2 kenh cua client.
        self._set_script("401", 1, http_status=200)
        status, body, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error_code"], 401)

    def test_script_method_filter(self):
        self._set_script("500", 5, method="sendMessage")
        status, _, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)  # getMe khong bi anh huong
        status, _, _ = self.client.bot(
            TOKEN_A, "sendMessage", {"chat_id": GROUP_CHAT, "text": "Tin gia"})
        self.assertEqual(status, 500)
        status, _, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)

    def test_script_hang_then_recover(self):
        self._set_script("hang", 1)
        with self.assertRaises((http.client.HTTPException, ConnectionError,
                                TimeoutError, socket.timeout, OSError)):
            self.client.bot(TOKEN_A, "getMe", timeout=2)
        # May chu van song, lan goi ke tiep binh thuong.
        status, body, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_script_clear(self):
        self._set_script("500", 10)
        status, _, _ = self.client.control_post(
            "/__control/script", {"mode": "clear"})
        self.assertEqual(status, 200)
        status, _, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)

    def test_script_bad_mode_400(self):
        status, _, _ = self.client.control_post(
            "/__control/script", {"mode": "khong-co", "count": 1})
        self.assertEqual(status, 400)

    def test_script_does_not_block_control_api(self):
        self._set_script("500", 5)
        status, _, _ = self.client.control_get("/__control/calls")
        self.assertEqual(status, 200)
        status, _, _ = self.client.control_post("/__control/reset")
        self.assertEqual(status, 200)
        status, _, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)  # reset cung xoa kich ban


class TestControlApi(FakeZaloTestCase):
    def test_calls_counted(self):
        self.client.bot(TOKEN_A, "getMe")
        self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.client.bot(TOKEN_A, "sendMessage",
                        {"chat_id": GROUP_CHAT, "text": "Tin gia"})
        self.client.bot("TOKEN_LA", "getMe")  # token sai van dem
        _, body, _ = self.client.control_get("/__control/calls")
        self.assertEqual(body["calls"]["getMe"], 2)
        self.assertEqual(body["calls"]["getUpdates"], 2)
        self.assertEqual(body["calls"]["sendMessage"], 1)
        self.assertEqual(body["total"], 5)

    def test_reset_clears_everything(self):
        self.client.control_post("/__control/inject",
                                 load_fixture("zalo_dm.json"))
        self.client.bot(TOKEN_A, "sendMessage",
                        {"chat_id": GROUP_CHAT, "text": "Tin gia"})
        self.client.bot(TOKEN_A, "sendChatAction",
                        {"chat_id": GROUP_CHAT, "action": "typing"})
        self.client.control_post("/__control/script",
                                 {"mode": "500", "count": 5})
        status, _, _ = self.client.control_post("/__control/reset")
        self.assertEqual(status, 200)
        _, sent, _ = self.client.control_get("/__control/sent")
        self.assertEqual(sent["sent"], [])
        self.assertEqual(sent["actions"], [])
        _, calls, _ = self.client.control_get("/__control/calls")
        self.assertEqual(calls["total"], 0)
        _, body, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertEqual(body["error_code"], 408)  # hang doi rong
        status, _, _ = self.client.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 200)  # kich ban da het

    def test_inject_accepts_response_wrapper(self):
        wrapped = load_fixture("zalo_result_list.json")
        status, body, _ = self.client.control_post(
            "/__control/inject", wrapped)
        self.assertEqual(status, 200)
        self.assertEqual(body["queued"], 1)
        _, got, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertEqual(got["result"]["message"]["message_id"],
                         "aaaa1111bbbb2222cccc0007")

    def test_inject_rejects_non_object(self):
        status, _, _ = self.client.control_post(
            "/__control/inject", {"events": ["khong-phai-dict"]})
        self.assertEqual(status, 400)

    def test_control_wrong_method_405_unknown_404(self):
        status, _, _ = self.client.control_get("/__control/inject")
        self.assertEqual(status, 405)
        status, _, _ = self.client.control_get("/__control/khong-co")
        self.assertEqual(status, 404)

    def test_config_roundtrip_and_bad_key(self):
        _, body, _ = self.client.control_get("/__control/config")
        self.assertTrue(body["config"]["send_returns_message_id"])
        status, body, _ = self.client.control_post(
            "/__control/config", {"empty_poll_wait_seconds": 0.01})
        self.assertEqual(status, 200)
        self.assertEqual(body["config"]["empty_poll_wait_seconds"], 0.01)
        status, _, _ = self.client.control_post(
            "/__control/config", {"khoa_la": True})
        self.assertEqual(status, 400)


class TestTwoServersIndependent(FakeZaloTestCase):
    def test_two_servers_two_tokens_no_crosstalk(self):
        server_b = self.start_extra_server(
            tokens=[TOKEN_B], empty_poll_wait_seconds=0.05)
        client_b = Client(server_b.port)
        # Token A bi B tu choi, token B bi A tu choi.
        status, _, _ = client_b.bot(TOKEN_A, "getMe")
        self.assertEqual(status, 401)
        status, _, _ = self.client.bot(TOKEN_B, "getMe")
        self.assertEqual(status, 401)
        # Moi may chu chap nhan dung token cua minh, id bot khac nhau.
        _, body_a, _ = self.client.bot(TOKEN_A, "getMe")
        _, body_b, _ = client_b.bot(TOKEN_B, "getMe")
        self.assertTrue(body_a["ok"])
        self.assertTrue(body_b["ok"])
        self.assertNotEqual(body_a["result"]["id"], body_b["result"]["id"])
        # So gui doc lap: gui o A thi B van rong.
        self.client.bot(TOKEN_A, "sendMessage",
                        {"chat_id": GROUP_CHAT, "text": "Tin gia o A"})
        _, sent_b, _ = client_b.control_get("/__control/sent")
        self.assertEqual(sent_b["sent"], [])
        _, sent_a, _ = self.client.control_get("/__control/sent")
        self.assertEqual(len(sent_a["sent"]), 1)
        # Hang doi doc lap: inject o B thi A van rong.
        client_b.control_post("/__control/inject",
                              load_fixture("zalo_dm.json"))
        _, body, _ = self.client.bot(TOKEN_A, "getUpdates", {"timeout": 50})
        self.assertEqual(body["error_code"], 408)


class TestFixtures(unittest.TestCase):
    def test_all_event_fixtures_inject_and_poll_in_order(self):
        names = [
            "zalo_group_tag.json", "zalo_group_reply.json", "zalo_dm.json",
            "zalo_unsupported.json", "zalo_file_hint.json",
            "zalo_caption_only.json", "zalo_no_message_id.json",
            "zalo_emoji_heavy.json",
        ]
        events = [load_fixture(name) for name in names]
        server = FakeZaloServer(tokens=[TOKEN_A],
                                empty_poll_wait_seconds=0.05)
        server.start()
        try:
            client = Client(server.port)
            status, body, _ = client.control_post(
                "/__control/inject", {"events": events})
            self.assertEqual(status, 200)
            self.assertEqual(body["queued"], len(events))
            for name, event in zip(names, events):
                _, got, _ = client.bot(TOKEN_A, "getUpdates",
                                       {"timeout": 50})
                self.assertEqual(got["result"], event, name)
        finally:
            server.stop()

    def test_fixture_shapes(self):
        tag = load_fixture("zalo_group_tag.json")
        self.assertIn("@BotGia", tag["message"]["text"])
        self.assertEqual(tag["message"]["chat"]["chat_type"], "GROUP")
        reply = load_fixture("zalo_group_reply.json")
        self.assertNotIn("@", reply["message"]["text"])  # reply ko can tag
        unsupported = load_fixture("zalo_unsupported.json")
        self.assertEqual(unsupported["event_name"],
                         "message.unsupported.received")
        self.assertNotIn("text", unsupported["message"])
        self.assertNotIn("caption", unsupported["message"])
        self.assertNotIn("message_type", unsupported["message"])
        file_hint = load_fixture("zalo_file_hint.json")
        self.assertTrue(file_hint["message"]["text"].startswith("[File] "))
        caption = load_fixture("zalo_caption_only.json")
        self.assertNotIn("text", caption["message"])
        self.assertIn("caption", caption["message"])
        no_id = load_fixture("zalo_no_message_id.json")
        self.assertNotIn("message_id", no_id["message"])
        dm = load_fixture("zalo_dm.json")
        self.assertEqual(dm["message"]["chat"]["id"],
                         dm["message"]["from"]["id"])
        for name in names_all_events():
            event = load_fixture(name)
            self.assertNotIn("update_id", event)  # QUIRKS: khong co update_id

    def test_emoji_fixture_counts(self):
        event = load_fixture("zalo_emoji_heavy.json")
        text = event["message"]["text"]
        cautious = sum(2 if ord(ch) > 0xFFFF else 1 for ch in text)
        self.assertEqual(len(text), 1050)
        self.assertEqual(cautious, 2050)
        self.assertGreater(cautious, 2000)  # vuot gioi han -> phai cat
        self.assertLess(len(text), 1900)  # len() thuan thi thay "duoi bien"

    def test_error_fixture_bodies(self):
        cases = [
            ("zalo_408.json", 408), ("zalo_401.json", 401),
            ("zalo_429.json", 429), ("zalo_410.json", 410),
            ("zalo_400.json", 400),
        ]
        for name, code in cases:
            body = load_fixture(name)
            self.assertFalse(body["ok"], name)
            self.assertEqual(body["error_code"], code, name)
        body_429 = load_fixture("zalo_429.json")
        self.assertEqual(body_429["parameters"]["retry_after"], 60)
        send_ok = load_fixture("zalo_send_response.json")
        self.assertIn("message_id", send_ok["result"])
        send_no_id = load_fixture("zalo_send_response_no_id.json")
        self.assertEqual(send_no_id["result"], True)

    def test_fixtures_contain_no_real_content(self):
        # Phong ve: khong id that, khong ten that, khong token trong fixture.
        forbidden = ["668669809842554177", "zgr-75552278c11728497106",
                     "zgr-7150d3135c7cb522ec6d", "zgr-5ef56a10b173582d0162",
                     "Bot CuongKent", "TEST_TOKEN"]
        for path in FIXTURES.glob("*.json"):
            text = path.read_text(encoding="utf-8")
            for bad in forbidden:
                self.assertNotIn(bad, text, "%s chua %r" % (path.name, bad))


def names_all_events():
    return [
        "zalo_group_tag.json", "zalo_group_reply.json", "zalo_dm.json",
        "zalo_unsupported.json", "zalo_file_hint.json",
        "zalo_caption_only.json", "zalo_no_message_id.json",
        "zalo_emoji_heavy.json",
    ]


if __name__ == "__main__":
    unittest.main()
