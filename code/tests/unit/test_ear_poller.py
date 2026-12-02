"""Test pc.ear.poller: 408, backoff+jitter, WAIT_TOKEN, capability.

Mọi gọi mạng đều là hàm tiêm vào — không mạng thật, không token thật
(chỉ TEST_TOKEN_DUMMY / TEST_TOKEN_DUMMY_2).
"""

import json
import os
import tempfile
import unittest

from pc.ear.dedupe import SeenStore
from pc.ear.poller import Poller
from pc.ear.queue_store import QueueStore
from pc.ear.state import StateWriter

TOKEN_1 = "TEST_TOKEN_DUMMY"
TOKEN_2 = "TEST_TOKEN_DUMMY_2"


def _ok(result):
    return {"http_status": 200, "body": {"ok": True, "result": result},
            "error_code": None, "transport_error": None}


def _err(code):
    return {"http_status": 200, "body": {"ok": False, "error_code": code},
            "error_code": code, "transport_error": None}


def _getme(can_join_groups=True):
    return _ok({"id": 123, "account_name": "Bot Test",
                "account_type": "BASIC",
                "can_join_groups": can_join_groups})


def _event(mid="mid-1", text="hello", chat="zgr-abcdefgh"):
    return {"message": {"message_id": mid, "chat": {"id": chat},
                        "from": {"id": "u-1"}, "text": text,
                        "date": 1793000000000}}


class FakeClock:
    def __init__(self):
        self.now = 1000000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Scripted:
    """Hàm giả trả về kịch bản cho trước, ghi lại token đã nhận."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.tokens = []

    def __call__(self, token, *args):
        self.calls.append((token,) + args)
        self.tokens.append(token)
        if len(self.responses) > 1:
            return self.responses.pop(0)
        return self.responses[0]


class PollerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = os.path.join(self.tmp.name, "data")
        os.makedirs(self.data_dir, exist_ok=True)
        self.token_path = os.path.join(self.tmp.name, "bot.token")
        with open(self.token_path, "w", encoding="utf-8") as handle:
            handle.write(TOKEN_1 + "\n")
        self.logs = []
        self.clock = FakeClock()

    def _make(self, poll_fn, get_me_fn, bot_id="zalo-a"):
        queue_store = QueueStore(self.data_dir)
        seen_store = SeenStore(os.path.join(self.data_dir, "seen.txt"))
        state_writer = StateWriter(
            os.path.join(self.data_dir, "state.json"), bot_id)
        poller = Poller(
            bot_id=bot_id, token_path=self.token_path,
            queue_store=queue_store, seen_store=seen_store,
            state_writer=state_writer, data_dir=self.data_dir,
            poll_fn=poll_fn, get_me_fn=get_me_fn,
            log=self.logs.append, monotonic=self.clock)
        return poller, queue_store, seen_store, state_writer

    def _state(self):
        with open(os.path.join(self.data_dir, "state.json"),
                  encoding="utf-8") as handle:
            return json.load(handle)

    def _start_ok(self, poll_fn, bot_id="zalo-a"):
        get_me = Scripted([_getme()])
        poller, qs, ss, sw = self._make(poll_fn, get_me, bot_id=bot_id)
        poller.run_once()
        self.assertEqual(poller.mode, "polling")
        return poller, qs, ss, sw


class TestStartup(PollerTestCase):
    def test_startup_success_writes_capability(self):
        poller, _, _, _ = self._make(Scripted([_err(408)]),
                                     Scripted([_getme()]))
        delay = poller.run_once()
        self.assertEqual(delay, 0.0)
        self.assertEqual(poller.mode, "polling")
        with open(os.path.join(self.data_dir, "capability.json"),
                  encoding="utf-8") as handle:
            snap = json.load(handle)
        # Lưu NGUYÊN response + trích trường.
        self.assertEqual(snap["response"]["result"]["account_name"],
                         "Bot Test")
        self.assertEqual(snap["id"], 123)
        self.assertEqual(snap["account_type"], "BASIC")
        self.assertTrue(snap["can_join_groups"])

    def test_webhook_warning_logged_once(self):
        poller, _, _, _ = self._make(Scripted([_err(408)]),
                                     Scripted([_getme()]))
        poller.run_once()
        poller.run_once()
        warnings = [l for l in self.logs if "chưa kiểm chứng" in l]
        self.assertEqual(len(warnings), 1)

    def test_startup_network_error_stays_starting(self):
        get_me = Scripted([{"http_status": None, "body": None,
                            "error_code": None,
                            "transport_error": "URLError: boom"}])
        poller, _, _, _ = self._make(Scripted([_err(408)]), get_me)
        delay = poller.run_once()
        self.assertEqual(poller.mode, "starting")
        self.assertGreaterEqual(delay, 5.0)
        self.assertEqual(self._state()["token_state"], "starting")

    def test_startup_401_x3_enters_wait_token_then_recovers(self):
        poll_fn = Scripted([_err(408)])
        get_me = Scripted([_err(401), _err(401), _err(401), _getme()])
        poller, _, _, _ = self._make(poll_fn, get_me)
        poller.run_once()
        poller.run_once()
        self.assertEqual(poller.mode, "starting")
        delay = poller.run_once()
        self.assertEqual(poller.mode, "wait_token")
        self.assertEqual(delay, 60.0)
        self.assertEqual(self._state()["token_state"], "WAIT_TOKEN")
        self.assertEqual(len(poll_fn.calls), 0, "chưa được poll khi chờ token")
        poller.run_once()
        self.assertEqual(poller.mode, "polling")
        self.assertEqual(self._state()["token_state"], "ok")


class TestPollLoop(PollerTestCase):
    def test_408_resets_consec_err(self):
        poll_fn = Scripted([_err(500), _err(408)])
        poller, _, _, _ = self._start_ok(poll_fn)
        poller.run_once()
        self.assertEqual(poller.consec_err, 1)
        self.assertFalse(self._state()["last_poll_ok"])
        poller.run_once()
        self.assertEqual(poller.consec_err, 0)
        self.assertTrue(self._state()["last_poll_ok"])

    def test_backoff_grows_and_caps(self):
        poll_fn = Scripted([_err(500)])
        poller, _, _, _ = self._start_ok(poll_fn)
        delays = [poller.run_once() for _ in range(15)]
        self.assertTrue(5.0 <= delays[0] < 7.0, delays[0])
        self.assertTrue(10.0 <= delays[1] < 12.0, delays[1])
        self.assertTrue(60.0 <= delays[-1] < 62.0, delays[-1])

    def test_jitter_deterministic_per_bot(self):
        def delays_for(bot_id):
            poll_fn = Scripted([_err(500)])
            poller, _, _, _ = self._start_ok(poll_fn, bot_id=bot_id)
            return [poller.run_once() for _ in range(3)]
        first = delays_for("zalo-a")
        second = delays_for("zalo-a")
        self.assertEqual(first, second)
        other = delays_for("zalo-b")
        self.assertNotEqual(first, other)

    def test_wait_token_after_3x401_in_polling_then_recover(self):
        poll_fn = Scripted([_err(401), _err(401), _err(401), _err(408)])
        get_me = Scripted([_getme(), _err(401), _getme()])
        poller, _, _, _ = self._make(poll_fn, get_me)
        poller.run_once()  # starting ok
        poller.run_once()
        poller.run_once()
        self.assertEqual(poller.mode, "polling")
        poller.run_once()
        self.assertEqual(poller.mode, "wait_token")
        poll_calls = len(poll_fn.calls)
        poller.run_once()  # thăm dò: vẫn 401
        self.assertEqual(poller.mode, "wait_token")
        self.assertEqual(len(poll_fn.calls), poll_calls,
                         "đang chờ token thì không poll")
        poller.run_once()  # thăm dò: token đúng
        self.assertEqual(poller.mode, "polling")

    def test_401_streak_broken_by_other_outcome(self):
        poll_fn = Scripted([_err(401), _err(408), _err(401), _err(401)])
        poller, _, _, _ = self._start_ok(poll_fn)
        poller.run_once()
        poller.run_once()  # 408 phá chuỗi 401
        poller.run_once()
        poller.run_once()
        self.assertEqual(poller.mode, "polling")
        self.assertEqual(poller.consec_401, 2)

    def test_dedupe_and_queue_before_seen_order(self):
        calls = []
        poll_fn = Scripted([_ok(_event()), _ok(_event())])
        poller, qs, ss, _ = self._start_ok(poll_fn)
        orig_append = qs.append
        orig_add = ss.add

        def rec_append(*args, **kwargs):
            calls.append("append")
            return orig_append(*args, **kwargs)

        def rec_add(*args, **kwargs):
            calls.append("add")
            return orig_add(*args, **kwargs)

        qs.append = rec_append
        ss.add = rec_add
        poller.run_once()
        poller.run_once()
        self.assertEqual(calls, ["append", "add"])
        self.assertEqual(qs.total, 1)
        rows, _, _ = qs.read_since(0)
        self.assertEqual(rows[0]["record"]["platform_event_id"], "mid-1")

    def test_state_written_after_each_poll(self):
        poll_fn = Scripted([_ok(_event()), _err(500)])
        poller, _, _, _ = self._start_ok(poll_fn)
        poller.run_once()
        state = self._state()
        self.assertTrue(state["last_poll_ok"])
        self.assertEqual(state["queue_latest_seq"], 1)
        self.assertEqual(state["queue_floor_seq"], 1)
        poller.run_once()
        state = self._state()
        self.assertFalse(state["last_poll_ok"])
        self.assertEqual(state["consec_err"], 1)
        # 5xx o poll: nhan loi doi thanh RETRYABLE_NETWORK (sua
        # 02/12/2026); luong poll khong doi (van backoff chung,
        # consec_err tang nhu tren).
        self.assertEqual(state["last_error_class"], "RETRYABLE_NETWORK")

    def test_no_message_content_in_logs(self):
        secret_text = "NOI DUNG BI MAT XYZ 98765"
        poll_fn = Scripted([_ok(_event(text=secret_text))])
        poller, _, _, _ = self._start_ok(poll_fn)
        poller.run_once()
        for line in self.logs:
            self.assertNotIn(secret_text, line)
            self.assertNotIn("zgr-abcdefgh", line)
        queued = [l for l in self.logs if l.startswith("queued")]
        self.assertEqual(len(queued), 1)
        self.assertIn("chat=zgr-abcd", queued[0])

    def test_token_reloaded_each_poll(self):
        seen_tokens = []

        def poll_fn(token, timeout):
            seen_tokens.append(token)
            return _err(408)

        poller, _, _, _ = self._start_ok(poll_fn)
        poller.run_once()
        with open(self.token_path, "w", encoding="utf-8") as handle:
            handle.write(TOKEN_2 + "\n")
        poller.run_once()
        self.assertEqual(seen_tokens, [TOKEN_1, TOKEN_2])

    def test_heartbeat_every_3_minutes(self):
        poll_fn = Scripted([_err(408)])
        poller, _, _, _ = self._start_ok(poll_fn)
        poller.run_once()
        self.assertFalse(any("heartbeat" in l for l in self.logs))
        self.clock.advance(181)
        poller.run_once()
        self.assertTrue(any("heartbeat" in l for l in self.logs))

    def test_capability_refresh_after_24h(self):
        poll_fn = Scripted([_err(408)])
        get_me = Scripted([_getme()])
        poller, _, _, _ = self._make(poll_fn, get_me)
        poller.run_once()
        self.assertEqual(len(get_me.calls), 1)
        self.clock.advance(86399)
        poller.run_once()
        self.assertEqual(len(get_me.calls), 1)
        self.clock.advance(2)
        poller.run_once()
        self.assertEqual(len(get_me.calls), 2)

    def test_dm_only_flag_on_lost_permission(self):
        get_me = Scripted([_getme(can_join_groups=False)])
        poller, _, _, _ = self._make(Scripted([_err(408)]), get_me)
        poller.run_once()
        flag_path = os.path.join(self.data_dir, "dm_only.json")
        self.assertTrue(os.path.exists(flag_path))
        with open(flag_path, encoding="utf-8") as handle:
            flag = json.load(handle)
        self.assertTrue(flag["dm_only"])
        # Quyền trở lại -> gỡ cờ.
        get_me.responses = [_getme(can_join_groups=True)]
        self.clock.advance(86401)
        poller.run_once()
        self.assertFalse(os.path.exists(flag_path))


class TestBadEventIsolation(PollerTestCase):
    """2.1 (21/11): 1 event hong chi mat event do, khong sap ca dot."""

    def _bad_event(self, event_id):
        # "message" khong phai dict -> parse_event raise AttributeError
        # trong ids.event_id (build_record goi no); day la duong hong
        # that cua code hien tai — parse_zalo ep kieu phong thu het cac
        # truong con lai nen ValueError tu build_record khong toi duoc
        # qua parse_event (xem bien ban 2.1).
        return {"event_id": event_id, "message": "khong-phai-dict"}

    def _process(self, poller, events):
        return poller._process_events(
            {"body": {"ok": True, "result": events}})

    def test_one_bad_event_does_not_kill_batch(self):
        poller, qs, _ss, _sw = self._make(Scripted([_err(408)]),
                                          Scripted([_getme()]))
        events = [_event("mid-1"), self._bad_event("evt-xau-giua"),
                  _event("mid-3")]
        queued = self._process(poller, events)
        self.assertEqual(queued, 2)
        self.assertEqual(qs.total, 2)
        rows, _, _ = qs.read_since(0)
        self.assertEqual([r["record"]["platform_event_id"]
                          for r in rows], ["mid-1", "mid-3"])
        self.assertTrue(any("evt-xau-giua" in l and "bo event loi" in l
                            for l in self.logs),
                        self.logs)

    def test_bad_event_first_and_last(self):
        poller, qs, _ss, _sw = self._make(Scripted([_err(408)]),
                                          Scripted([_getme()]))
        events = [self._bad_event("evt-xau-dau"), _event("mid-2"),
                  self._bad_event("evt-xau-cuoi")]
        queued = self._process(poller, events)
        self.assertEqual(queued, 1)
        self.assertEqual(qs.total, 1)
        rows, _, _ = qs.read_since(0)
        self.assertEqual(rows[0]["record"]["platform_event_id"], "mid-2")
        self.assertTrue(any("evt-xau-dau" in l for l in self.logs),
                        self.logs)
        self.assertTrue(any("evt-xau-cuoi" in l for l in self.logs),
                        self.logs)
        self.assertTrue(any("bo 2 event loi trong dot nay" in l
                            for l in self.logs),
                        self.logs)


if __name__ == "__main__":
    unittest.main()
