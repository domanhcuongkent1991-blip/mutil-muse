#!/usr/bin/env python3
"""Test nối đầu #5-local (doc 09 §13 #5, D1): gateway THẬT + 2 chu kỳ
fetcher THẬT khác nhãn + render dashboard THẬT.

unittest, stdlib-only, không mạng ngoài, không token thật. Secret
trong test CHỈ dùng chuỗi giả rõ ràng (TEST_QUEUE_SECRET_DUMMY_*).

Luồng: 2 "tài khoản Muse" (2 thư mục gốc fetcher riêng, 2 `account_id`
khác nhau, cùng 1 queue secret) mỗi bên chạy 2 chu kỳ fetch thật qua
gateway thật -> fetch-state thật ghi 2 nhãn -> render dashboard thật
qua UiApp.handle -> cảnh báo đỏ `dual-fetch` + sự kiện `raised`;
sau đó mô phỏng 1 bên dừng quá 5 phút (lùi mốc nhãn + `now` giả truyền
tường minh) -> hết báo + sự kiện `cleared`.

KHÔNG bao phủ: #4 (UC-47 — cần fetch thật qua proxy 3130, cổng triển
khai; CẤM tuyên bố đã đạt). Đây là #5-local, không phải #5 đầy đủ
trên PC thật với 2 tiến trình fetcher thật.
"""

import json
import re
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "muse-side"))
sys.path.insert(0, str(REPO_ROOT / "pc" / "gateway"))

import fetcher  # noqa: E402
import gateway_main  # noqa: E402
from pc.ui import ui_app, ui_auth, ui_pages, ui_store  # noqa: E402

SECRET_A = "TEST_QUEUE_SECRET_DUMMY_A"
PASSWORD = "mat-khau-gia-123"


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _iso_now(offset_seconds=0):
    moment = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return moment.isoformat()


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _queue_line(seq, bot_id):
    return {
        "seq": seq,
        "event_id": "m%d" % seq,
        "received_at": "2026-11-15T12:00:00+07:00",
        "record": {
            "schema_version": 1,
            "bot_id": bot_id,
            "platform": "zalo",
            "platform_event_id": str(seq),
            "event_id": "m%d" % seq,
            "kind": "message",
            "chat_id": "chat-1",
            "chat_title": None,
            "sender_id": "sender-1",
            "sender_name": "Nguoi Gia",
            "message_id": str(seq),
            "text": "tin gia %d" % seq,
            "caption": None,
            "entities": None,
            "caption_entities": None,
            "reply_to_message_id": None,
            "file_hint": None,
            "attachments": [],
            "from_bot": False,
            "platform_date": None,
            "received_at": "2026-11-15T12:00:00+07:00",
            "raw": {},
        },
    }


class DualFetchE2ELocalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dual-fetch-e2e-")
        self.pc_root = Path(self.tmp.name) / "pc"
        self.muse_a = Path(self.tmp.name) / "muse-chinh"
        self.muse_b = Path(self.tmp.name) / "muse-phu"
        for root in (self.pc_root, self.muse_a, self.muse_b):
            root.mkdir()
        self.logs = []
        self._build_pc_fixture()
        ctx = gateway_main.GatewayContext(
            self.pc_root,
            gateway_main.parse_cidrs(gateway_main.DEFAULT_ALLOW_CIDRS),
            log_fn=self.logs.append,
        )
        self.server = gateway_main.make_server(ctx, "127.0.0.1", 0)
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self._write_fetcher_configs()
        self.app = ui_app.UiApp(
            self.pc_root,
            unit_runner=lambda a, b: (0, "ok"),
            unit_status_fn=lambda bot_id: "active",
            tailscale_fn=lambda: {"up": True, "ip": "100.64.0.5"},
            log_fn=lambda bot_id, limit=50: [],
            verify_fn=lambda p, u, t: (True, {"id": "999"}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _build_pc_fixture(self):
        secrets_dir = self.pc_root / "secrets"
        secrets_dir.mkdir()
        (secrets_dir / "bot-a.queue_secret").write_text(
            SECRET_A, encoding="utf-8")
        _write_json(self.pc_root / "registry.json", {
            "version": 1,
            "bots": {"bot-a": {
                "bot_id": "bot-a", "platform": "zalo",
                "display_name": "Bot A", "enabled": True, "paused": False,
                "owner_account": "muse-chinh",
                "awaiting_muse_sync": False,
                "token_pending_verification": False,
            }},
        })
        _write_json(self.pc_root / "config" / "bot-a.json", {
            "bot_id": "bot-a", "platform": "zalo",
            "display_name": "Bot A", "bot_kind": "group",
        })
        _write_json(self.pc_root / "config" / "bot-a.allowlist.json", {
            "bot_id": "bot-a", "bot_kind": "group",
            "owner_sender_ids": ["sender-1"],
            "allowed_chats": ["chat-1"],
            "sender_roles": {},
            "default_sender_policy": "deny",
        })
        data_dir = self.pc_root / "data" / "bot-a"
        data_dir.mkdir(parents=True)
        with open(data_dir / "queue.jsonl", "w", encoding="utf-8") as handle:
            for seq in (1, 2, 3):
                handle.write(json.dumps(_queue_line(seq, "bot-a")) + "\n")
        _write_json(data_dir / "state.json", {
            "bot_id": "bot-a",
            "updated_at": _iso_now(),
            "last_poll_ok": True,
            "last_poll_at": _iso_now(),
            "consec_err": 0,
            "last_error_class": None,
            "last_error_at": None,
            "token_state": "ok",
            "queue_latest_seq": 3,
            "queue_floor_seq": 1,
            "started_at": _iso_now(-3600),
            "version": 1,
        })
        (data_dir / "replies.jsonl").write_text("", encoding="utf-8")
        ui_config = self.pc_root / "ui-config"
        ui_config.mkdir()
        hashed = ui_auth.hash_password(PASSWORD, n=2 ** 10, r=8, p=1)
        (ui_config / "password.hash").write_text(hashed + "\n")
        _write_json(ui_config / "accounts.json", {"accounts": {
            "muse-chinh": {"display_name": "Muse chính", "notes": "",
                           "created_at": ""},
            "muse-phu": {"display_name": "Muse phụ", "notes": "",
                         "created_at": ""},
        }})

    def _write_fetcher_configs(self):
        for root, label in ((self.muse_a, "muse-chinh"),
                            (self.muse_b, "muse-phu")):
            _write_json(root / "fetcher-config" / "bot-a.json", {
                "endpoint": self.base, "queue_secret": SECRET_A,
                "via_proxy": False, "account_id": label,
            })

    def _run_cycle(self, muse_root):
        return fetcher.run_cycle(
            muse_root, log_fn=self.logs.append,
            alert_fn=lambda kind, bot_id, detail: None)

    # -- HTTP helpers (qua UiApp.handle thật) ------------------------------
    def request(self, method, path, form=None, headers=None, query=None):
        body = b""
        hdrs = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        return ui_app.Request(method, path, query=query or {}, headers=hdrs,
                              body=body, client_ip="127.0.0.1")

    def login(self):
        resp = self.app.handle(self.request("GET", "/login"))
        csrf = re.search(rb'name="login_csrf" value="([^"]+)"',
                         resp.body).group(1).decode()
        cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "POST", "/login",
            form={"password": PASSWORD, "login_csrf": csrf},
            headers={"Cookie": cookie}))
        self.assertEqual(resp.status, 302, resp.body[:200])
        session_cookie = resp.headers["Set-Cookie"].split(";")[0]
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        csrf_token = re.search(
            rb'name="csrf_token" value="([^"]+)"', resp.body).group(1).decode()
        return session_cookie, csrf_token

    def alert_events(self):
        path = self.pc_root / "ui-config" / "alert_events.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in
                path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_two_real_fetchers_raise_red_alert_then_clears(self):
        # Đăng nhập trước (dashboard lúc này chưa có nhãn -> chưa báo).
        session_cookie, csrf_token = self.login()
        # Mỗi bên 2 chu kỳ thật: lượt tối thiểu/nhãn trong cửa sổ là 2
        # (doc 09 §7) nên 1 chu kỳ/bên chưa đủ nổ cảnh báo.
        for muse_root in (self.muse_a, self.muse_b):
            first = self._run_cycle(muse_root)
            self.assertFalse(first["skipped"])
            self.assertEqual(first["errors"], [])
            self.assertIsNone(first["bots"]["bot-a"]["error"])
            self.assertEqual(first["bots"]["bot-a"]["events"], 3)
            second = self._run_cycle(muse_root)
            self.assertFalse(second["skipped"])
            self.assertEqual(second["errors"], [])
            self.assertEqual(second["bots"]["bot-a"]["events"], 0)
        # Fetch-state THẬT do gateway ghi: đủ 2 nhãn, mỗi nhãn ≥2 mốc.
        state = json.loads(
            (self.pc_root / "gateway-fetch-state.json").read_text())
        labels = state["bots"]["bot-a"]["fetch_labels"]
        self.assertEqual(set(labels), {"muse-chinh", "muse-phu"})
        for label in ("muse-chinh", "muse-phu"):
            self.assertGreaterEqual(labels[label]["fetch_count"], 2)
            self.assertGreaterEqual(len(labels[label]["recent_seen_at"]), 2)
        # Render dashboard THẬT qua UiApp.handle -> chip đỏ + raised.
        resp = self.app.handle(self.request(
            "GET", "/", headers={"Cookie": session_cookie}))
        self.assertEqual(resp.status, 200)
        html = resp.body.decode()
        self.assertIn("Có thể 2 tài khoản đang cùng lấy tin", html)
        self.assertIn("muse-chinh", html)
        self.assertIn("muse-phu", html)
        raised = [e for e in self.alert_events()
                  if e["kind"] == "raised" and e["key"] == "dual-fetch"]
        self.assertEqual(len(raised), 1)
        self.assertEqual(raised[0]["level"], "red")
        # Thẻ bot render thật từ tóm tắt thật: chip đỏ, đủ 2 nhãn.
        entry = ui_store.load_registry(self.pc_root)["bots"]["bot-a"]
        summary = ui_store.bot_summary(
            self.pc_root, "bot-a", entry, unit_state="active")
        alerts = [a for a in summary["alerts"] if a["key"] == "dual-fetch"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["level"], "red")
        card = ui_pages.bot_card_html(summary, csrf_token)
        self.assertIn('class="chip red"', card)
        self.assertIn("Có thể 2 tài khoản đang cùng lấy tin", card)
        # Mô phỏng 1 bên dừng quá 5 phút: lùi mốc của muse-chinh ra
        # khỏi cửa sổ 5 phút, giữ nguyên mốc của muse-phu; đánh giá
        # bằng `now` giả tường minh.
        now0 = time.time()
        state["bots"]["bot-a"]["fetch_labels"]["muse-chinh"].update({
            "last_seen_at": _iso(now0 - 400),
            "recent_seen_at": [_iso(now0 - 400), _iso(now0 - 410)],
        })
        _write_json(self.pc_root / "gateway-fetch-state.json", state)
        summary2 = ui_store.bot_summary(
            self.pc_root, "bot-a", entry, now=now0, unit_state="active")
        keys = [a["key"] for a in summary2["alerts"]]
        self.assertNotIn("dual-fetch", keys)
        card2 = ui_pages.bot_card_html(summary2, csrf_token)
        self.assertNotIn("Có thể 2 tài khoản đang cùng lấy tin", card2)
        ui_store.update_alert_state(self.pc_root, [summary2], now0)
        cleared = [e for e in self.alert_events()
                   if e["kind"] == "cleared" and e["key"] == "dual-fetch"]
        self.assertEqual(len(cleared), 1)
        raised = [e for e in self.alert_events()
                  if e["kind"] == "raised" and e["key"] == "dual-fetch"]
        self.assertEqual(len(raised), 1, "không sinh raised trùng")


if __name__ == "__main__":
    unittest.main()
