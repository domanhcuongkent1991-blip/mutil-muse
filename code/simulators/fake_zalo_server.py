#!/usr/bin/env python3
"""May chu Zalo GIA — chi dung de test, chi nghe localhost.

Mo phong Zalo Bot Platform (`POST /bot<TOKEN>/<method>`) theo dung hanh vi
da kiem chung trong `~/workspace/zalo-ear-package/QUIRKS.md`. Khong bao gio
goi mang that, khong goi `bot-api.zaloplatforms.com`, khong dung token that.

Dung duoc 2 dang:
  - Import trong test: ``FakeZaloServer(tokens=[...]).start()`` -> cong.
  - CLI chay tay khi debug: ``python3 fake_zalo_server.py --port 8899``.

Hanh vi theo QUIRKS (nguon chan ly):
  - `result` cua getUpdates la MOT DICT event duy nhat, khong phai list
    (co co cau hinh tra list de kiem tra code chiu duoc ca 2 dang).
  - Event khong co `update_id`; dinh danh bang `message.message_id`.
  - Hang doi rong -> body `{"ok": false, "error_code": 408, ...}` (408 la
    binh thuong, khong phai loi). May chu gia chi cho toi da ~1s mo phong
    long-poll, KHONG cho du 50s nhu that.
  - `sendMessage` gioi han 2000 ky tu/tin (dem theo `len()` cua Python;
    viec dem than trong emoji = 2 la viec cua dau noi gui, khong phai cua
    may chu gia — xem thiet ke 02 §3).
  - `sendPhoto`: `photo` phai la URL dang string, neu khong -> 400.
  - `sendDocument`/`getFile` -> 404 (khong co API file).
  - `getMe` tra cac truong `id`/`account_name`/`account_type`/
    `can_join_groups` theo response that da quan sat 04/11/2026.

Diem CHUA KIEM CHUNG / gia dinh them (ghi ro de khoi hieu nham la that):
  - U1. Dang body loi 401/403/429/410/500: QUIRKS chi xac nhan Y NGHIA cua
    ma loi, khong ghi nguyen van body. May chu gia dung dang
    `{"ok": false, "error_code": <ma>, "description": "..."}` theo nguon
    thu cap; cau chu `description` la chu cua may chu gia.
  - U2. HTTP status mac dinh: voi moi loi TRU 408, may chu gia tra HTTP
    status = ma loi (vi du HTTP 401 + body error_code 401). Rieng 408 tra
    HTTP 200 + body error_code 408, vi helper production dung urllib gom
    moi HTTPError thanh `transport_error` — nhanh `error_code == 408` cua
    daemon chi chay duoc neu 408 ve bang HTTP 200 (suy luan tu hanh vi
    production, HTTP status tho chua bao gio duoc ghi log). Traffic
    that 15/11/2026 xac nhan loi 404 ve bang HTTP 200 + body
    (getWebhookInfo); gia dinh "status = ma loi" cho cac ma khac van
    CHUA KIEM CHUNG. Kich ban loi
    (`/__control/script`) va cau hinh (`/__control/config`) cho phep doi
    HTTP status de test ca bien the HTTP 200 + body — dung de kiem tra
    phan loai 2 kenh (thiet ke 02 §4).
  - U3. Response cua `sendMessage` that co tra `message_id` hay khong la
    CHUA KIEM CHUNG (thiet ke 02 §3). Co `send_returns_message_id`
    (mac dinh True): True -> `result: {"message_id": ...}`; False ->
    `result: true` (dang nay la PHONG DOAN cua may chu gia, chua kiem
    chung). `sendPhoto` dung cung quy uoc.
  - U4. Zalo 429 CHUA KIEM CHUNG (2 nguon thu cap mau thuan nhau): kich ban
    co 2 che do, kem `parameters.retry_after` va khong kem.
  - U5. `getWebhookInfo` DA KIEM CHUNG 15/11/2026 (bot thu nghiem):
    bot chua bao gio dat webhook tra HTTP 200 + body `{"ok": false,
    "error_code": 404, "description": "Not Found"}`; bot da tung dat +
    xoa webhook tra `ok: true`, `error_code: 0`, `result: {url: "",
    updated_at}`. May chu gia mo phong trang thai mac dinh (chua dat).
  - U6. Method khong duoc cai dat (ke ca method that co nhu
    `setWebhook`/`deleteWebhook`, nam ngoai pham vi vong 1) deu tra 404.
    Do la GIOI HAN cua may chu gia, khong phai hanh vi that.
  - U7. `message_id` trong response gui co dang `fake-msg-NNNNNN` do may
    chu gia tu sinh; id bot `getMe` la so gia. Tat ca deu la gia tri gia.

API DIEU KHIEN (tien to `/__control/`): CHI DUNG CHO TEST. KHONG TON TAI
o Zalo that — CAM code production goi cac endpoint nay. Tat ca chi nghe
localhost (cung bind voi may chu gia):
  - POST /__control/inject  — dua event vao hang doi tin cho.
  - POST /__control/script  — dat kich ban loi cho N lan goi toi.
  - GET  /__control/sent    — lay so da gui + da typing (test khang dinh).
  - POST /__control/reset   — xoa so + kich ban + dem + hang doi.
  - GET  /__control/calls   — dem so lan goi theo method.
  - GET/POST /__control/config — xem/doi co cau hinh test (mo rong them
    ngoai 5 endpoint bat buoc, van chi dung cho test).

Chi dung thu vien chuan Python. Thread-safe. Khong bao gio in token hay
noi dung tin ra log.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

HOST = "127.0.0.1"
DEFAULT_TOKEN = "TEST_TOKEN_DUMMY_A"
MAX_TEXT = 2000
MAX_BODY_BYTES = 5_000_000
# Id bot gia: co tinh khac xa id that, tang theo thu tu token.
_FAKE_BOT_ID_BASE = 900000000000000001

_ERROR_DESCRIPTIONS = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    408: "Request timeout",  # Cau chu that, quan sat 15/11/2026.
    410: "Gone",
    429: "Too Many Requests",
    500: "Internal Server Error",
}

_SCRIPT_MODES = {
    "429_with_retry_after",
    "429_no_retry_after",
    "429",  # bi danh: giong 429_no_retry_after
    "401",
    "403",
    "410",
    "500",
    "hang",
}


def _error_body(code, description=None):
    return {
        "ok": False,
        "error_code": code,
        "description": description or _ERROR_DESCRIPTIONS.get(code, "Error"),
    }


class _State:
    """Trang thai dung chung cua 1 may chu gia, bao ve boi 1 lock."""

    def __init__(self, tokens, send_returns_message_id=True,
                 get_updates_returns_list=False, empty_poll_wait_seconds=0.1,
                 empty_poll_http_status=200):
        self.lock = threading.RLock()
        self.tokens = list(tokens)
        # Id bot gia suy ra dinh nghia tu token (sha256): cung token thi
        # cung id qua moi lan khoi dong/may chu; token khac thi id khac
        # (tren thuc te voi token test). Id that khong bao gio xuat hien.
        self.token_ids = {
            tok: _FAKE_BOT_ID_BASE + (
                int(hashlib.sha256(tok.encode("utf-8")).hexdigest()[:12], 16)
                % 1_000_000_000)
            for tok in self.tokens
        }
        self.queue = []  # FIFO: moi getUpdates lay dung 1 event
        self.sent = []  # cac lan sendMessage/sendPhoto thanh cong
        self.actions = []  # cac lan sendChatAction
        self.calls = {}  # method -> so lan goi (ke ca loi/kich ban)
        self.seq = 0  # so thu tu tang dan cho so gui
        self.script = None  # None hoac dict kich ban loi dang hoat dong
        self.config = {
            "send_returns_message_id": bool(send_returns_message_id),
            "get_updates_returns_list": bool(get_updates_returns_list),
            "empty_poll_wait_seconds": float(empty_poll_wait_seconds),
            "empty_poll_http_status": int(empty_poll_http_status),
        }

    def count_call(self, method):
        with self.lock:
            self.calls[method] = self.calls.get(method, 0) + 1

    def consume_script(self, method):
        """Tra ve ban sao kich ban neu no kich hoat cho method nay.

        Chi tru so lan con lai khi kich ban that su kich hoat (dung method).
        Het so lan -> kich ban tu bien mat, may chu tro ve binh thuong.
        """
        with self.lock:
            script = self.script
            if script is None:
                return None
            if script["method"] not in ("*", method):
                return None
            script["remaining"] -= 1
            fired = dict(script)
            if script["remaining"] <= 0:
                self.script = None
            return fired


def _scripted_response(fired):
    """(http_status, body) cho 1 lan kich ban kich hoat; 'hang' neu treo."""
    mode = fired["mode"]
    if mode == "hang":
        return "hang"
    http_status = fired.get("http_status")
    if mode == "429_with_retry_after":
        body = _error_body(429)
        body["parameters"] = {"retry_after": fired.get("retry_after", 60)}
        return (http_status or 429, body)
    if mode in ("429_no_retry_after", "429"):
        return (http_status or 429, _error_body(429))
    code = int(mode)  # 401 / 403 / 410 / 500
    return (http_status or code, _error_body(code))


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # -- co so ---------------------------------------------------------
    @property
    def state(self):
        return self.server.state

    def log_message(self, fmt, *args):
        # Mac dinh im lang. Che do verbose (CLI --verbose) chi ghi method
        # + duong dan DA CHE token, khong bao gio ghi body/noi dung tin.
        if getattr(self.server, "verbose", False):
            import sys

            print("fake-zalo %s" % self._redacted_requestline(),
                  file=sys.stderr, flush=True)

    def _redacted_requestline(self):
        # /bot<TOKEN>/<method> -> /bot***/<method>; duong dan khac giu nguyen.
        parts = urlsplit(self.path).path.split("/")
        if len(parts) >= 3 and parts[1].startswith("bot"):
            return "%s /bot***/%s" % (self.command, parts[2])
        return "%s %s" % (self.command, urlsplit(self.path).path)

    def _send_json(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        if length > MAX_BODY_BYTES:
            return None  # qua lon
        return self.rfile.read(length)

    def _read_json(self):
        """Tra ve (obj, loi). Body rong -> {}. JSON sai -> loi 'bad json'."""
        raw = self._read_body()
        if raw is None:
            return None, "body too large"
        if not raw:
            return {}, None
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, "bad json"
        return obj, None

    # -- dinh tuyen ----------------------------------------------------
    def do_POST(self):
        path = urlsplit(self.path).path.rstrip("/") or "/"
        if path.startswith("/__control/"):
            self._handle_control(path)
        elif path.startswith("/bot"):
            self._handle_bot(path)
        else:
            self._send_json(404, _error_body(404))

    def do_GET(self):
        path = urlsplit(self.path).path.rstrip("/") or "/"
        if path.startswith("/__control/"):
            self._handle_control(path)
        else:
            self._send_json(404, _error_body(404))

    def do_PUT(self):
        self._send_json(405, {"ok": False, "error": "method not allowed"})

    do_DELETE = do_PUT
    do_PATCH = do_PUT

    # -- API dieu khien (chi cho test) ----------------------------------
    _CONTROL_GET = frozenset(
        ("/__control/sent", "/__control/calls", "/__control/config"))
    _CONTROL_POST = frozenset(
        ("/__control/inject", "/__control/script", "/__control/reset",
         "/__control/config"))

    def _handle_control(self, path):
        if path not in self._CONTROL_GET | self._CONTROL_POST:
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        if self.command == "GET" and path in self._CONTROL_GET:
            pass  # di tiep xuong dispatch GET ben duoi
        elif self.command == "POST" and path in self._CONTROL_POST:
            pass  # di tiep xuong dispatch POST ben duoi
        else:
            self._send_json(405, {"ok": False, "error": "method not allowed"})
            return
        if path == "/__control/inject":
            self._control_inject()
        elif path == "/__control/script":
            self._control_script()
        elif path == "/__control/reset":
            self._control_reset()
        elif path == "/__control/sent":
            with self.state.lock:
                self._send_json(200, {
                    "ok": True,
                    "sent": copy.deepcopy(self.state.sent),
                    "actions": copy.deepcopy(self.state.actions),
                })
        elif path == "/__control/calls":
            with self.state.lock:
                calls = dict(self.state.calls)
            self._send_json(200, {
                "ok": True, "calls": calls, "total": sum(calls.values()),
            })
        elif path == "/__control/config":
            if self.command == "GET":
                with self.state.lock:
                    self._send_json(200, {
                        "ok": True, "config": dict(self.state.config),
                    })
            else:
                self._control_config()

    def _control_inject(self):
        """Chap nhan: event dict | {"event": {...}} | {"events": [...]}
        | response getUpdates {"ok": true, "result": {...}|[...]}."""
        obj, err = self._read_json()
        if err is not None or not isinstance(obj, dict):
            self._send_json(400, {"ok": False, "error": err or "need object"})
            return
        if isinstance(obj.get("events"), list):
            events = obj["events"]
        elif isinstance(obj.get("event"), dict):
            events = [obj["event"]]
        elif "result" in obj:
            result = obj["result"]
            events = result if isinstance(result, list) else [result]
        else:
            events = [obj]
        if not events or not all(isinstance(e, dict) for e in events):
            self._send_json(400, {"ok": False, "error": "need event object(s)"})
            return
        with self.state.lock:
            for event in events:
                self.state.queue.append(copy.deepcopy(event))
            depth = len(self.state.queue)
        self._send_json(200, {
            "ok": True, "queued": len(events), "queue_depth": depth,
        })

    def _control_script(self):
        """Dat kich ban loi. Body: {"method": "<ten>|"*", "mode": ...,
        "count": N, "retry_after": s, "http_status": n}.

        `method` mac dinh "*" (ap cho moi method). `count` = so lan goi
        toi bi loi, het thi tu ve binh thuong. Dat count = 0 hoac mode
        "clear" de xoa kich ban dang co. `http_status` (tuy chon) cho
        phep mo phong bien the HTTP 200 + body loi.
        """
        obj, err = self._read_json()
        if err is not None or not isinstance(obj, dict):
            self._send_json(400, {"ok": False, "error": err or "need object"})
            return
        mode = obj.get("mode")
        count = obj.get("count", 1)
        if mode == "clear" or count == 0:
            with self.state.lock:
                self.state.script = None
            self._send_json(200, {"ok": True, "script": None})
            return
        if mode not in _SCRIPT_MODES:
            self._send_json(400, {
                "ok": False,
                "error": "unknown mode; use one of %s or 'clear'"
                       % sorted(_SCRIPT_MODES),
            })
            return
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            self._send_json(400, {"ok": False, "error": "count must be >= 1"})
            return
        method = obj.get("method", "*")
        if not isinstance(method, str) or not method:
            self._send_json(400, {"ok": False, "error": "bad method"})
            return
        script = {
            "method": method,
            "mode": "429_no_retry_after" if mode == "429" else mode,
            "remaining": count,
        }
        if obj.get("retry_after") is not None:
            if not isinstance(obj["retry_after"], int) or obj["retry_after"] < 0:
                self._send_json(400, {"ok": False, "error": "bad retry_after"})
                return
            script["retry_after"] = obj["retry_after"]
        if obj.get("http_status") is not None:
            status = obj["http_status"]
            if not isinstance(status, int) or not 100 <= status <= 599:
                self._send_json(400, {"ok": False, "error": "bad http_status"})
                return
            script["http_status"] = status
        with self.state.lock:
            self.state.script = script
        self._send_json(200, {"ok": True, "script": dict(script)})

    def _control_config(self):
        obj, err = self._read_json()
        if err is not None or not isinstance(obj, dict):
            self._send_json(400, {"ok": False, "error": err or "need object"})
            return
        allowed = set(self.state.config)
        unknown = sorted(set(obj) - allowed)
        if unknown:
            self._send_json(400, {
                "ok": False, "error": "unknown config keys: %s" % unknown,
            })
            return
        with self.state.lock:
            for key, value in obj.items():
                if key in ("send_returns_message_id",
                           "get_updates_returns_list"):
                    self.state.config[key] = bool(value)
                elif key == "empty_poll_wait_seconds":
                    self.state.config[key] = max(0.0, float(value))
                elif key == "empty_poll_http_status":
                    self.state.config[key] = int(value)
            config = dict(self.state.config)
        self._send_json(200, {"ok": True, "config": config})

    def _control_reset(self):
        # Reset xoa hang doi + so + dem + kich ban; cau hinh giu nguyen
        # (doi cau hinh bang /__control/config) de test khong bi mat co.
        self._read_body()  # doc het body neu co, tranh ket noi do
        with self.state.lock:
            self.state.queue.clear()
            self.state.sent.clear()
            self.state.actions.clear()
            self.state.calls.clear()
            self.state.seq = 0
            self.state.script = None
        self._send_json(200, {"ok": True})

    # -- API gia lap Zalo ----------------------------------------------
    def _handle_bot(self, path):
        # /bot<TOKEN>/<method> — method dung 1 doan, khong them doan thua.
        rest = path[len("/bot"):]
        segments = rest.split("/")
        if len(segments) != 2 or not segments[0] or not segments[1]:
            self._send_json(404, _error_body(404))
            return
        raw_token, method = segments
        # Dem moi lan goi toi method (ke ca token sai) de test khang dinh
        # duoc tan suat goi (vi du: WAIT_TOKEN khong goi don).
        self.state.count_call(method)
        token = self._match_token(raw_token)
        if token is None:
            # U1: dang body 401 theo nguon thu cap, CHUA KIEM CHUNG.
            self._send_json(401, _error_body(401))
            return
        body, err = self._read_json()
        if err is not None:
            self._send_json(400, _error_body(
                400, "Bad Request: invalid JSON"))
            return
        if not isinstance(body, dict):
            self._send_json(400, _error_body(
                400, "Bad Request: object expected"))
            return
        # Kich ban loi (neu co) thang truoc logic method, nhung chi ap
        # cho lan goi da qua xac thuc; API dieu khien khong bao gio bi
        # kich ban anh huong.
        fired = self.state.consume_script(method)
        if fired is not None:
            outcome = _scripted_response(fired)
            if outcome == "hang":
                self._hang_up()
                return
            status, resp = outcome
            self._send_json(status, resp)
            return
        handler = {
            "getMe": self._bot_get_me,
            "getUpdates": self._bot_get_updates,
            "sendMessage": self._bot_send_message,
            "sendChatAction": self._bot_send_chat_action,
            "sendPhoto": self._bot_send_photo,
            "sendDocument": self._bot_no_file_api,
            "getFile": self._bot_no_file_api,
            "getWebhookInfo": self._bot_get_webhook_info,
        }.get(method)
        if handler is None:
            # U6: method khong cai dat -> 404 (gioi han cua may chu gia).
            self._send_json(404, _error_body(404))
            return
        handler(token, body)

    def _match_token(self, raw_token):
        if raw_token in self.state.token_ids:
            return raw_token
        # Token that co dang `numeric:secret`; chap nhan ca dang %3A.
        try:
            decoded = unquote(raw_token)
        except Exception:  # noqa: BLE001 - token la coi nhu khong khop
            return None
        if decoded in self.state.token_ids:
            return decoded
        return None

    def _hang_up(self):
        """Dong ket noi ma khong tra loi — mo phong treo/timeout."""
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.connection.close()
        except OSError:
            pass

    def _send_result(self):
        """Response gui tin, ton trong co send_returns_message_id (U3)."""
        with self.state.lock:
            self.state.seq += 1
            message_id = "fake-msg-%06d" % self.state.seq
            returns_id = self.state.config["send_returns_message_id"]
        if returns_id:
            return {"ok": True, "result": {"message_id": message_id}}, message_id
        return {"ok": True, "result": True}, None

    def _bot_get_me(self, token, _body):
        # error_code 0: dung dang that (traffic that 15/11/2026).
        self._send_json(200, {"ok": True, "error_code": 0, "result": {
            "id": self.state.token_ids[token],
            "account_name": "Fake Bot",
            "account_type": "BASIC",
            "can_join_groups": True,
        }})

    def _bot_get_updates(self, _token, _body):
        # Cho ngan mo phong long-poll: kiem tra hang doi lien tuc trong
        # khoang cho, co event thi tra ngay; het cho thi tra 408.
        # KHONG giu lock trong luc cho (inject can lock de dua event vao).
        with self.state.lock:
            wait = self.state.config["empty_poll_wait_seconds"]
            list_mode = self.state.config["get_updates_returns_list"]
            empty_status = self.state.config["empty_poll_http_status"]
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            with self.state.lock:
                if self.state.queue:
                    event = self.state.queue.pop(0)
                    result = [event] if list_mode else event
                    self._send_json(200, {"ok": True, "result": result})
                    return
            if time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        # U2: 408 mac dinh ve bang HTTP 200 + body (xem docstring module).
        self._send_json(empty_status, _error_body(408))

    def _bot_send_message(self, _token, body):
        chat_id = body.get("chat_id")
        text = body.get("text")
        if chat_id is None or chat_id == "":
            self._send_json(400, _error_body(
                400, "Bad Request: chat_id is required"))
            return
        if not isinstance(text, str):
            self._send_json(400, _error_body(
                400, "Bad Request: text is required"))
            return
        if len(text) > MAX_TEXT:
            self._send_json(400, _error_body(
                400, "Bad Request: message text too long"))
            return
        resp, message_id = self._send_result()
        with self.state.lock:
            self.state.sent.append({
                "seq": self.state.seq,
                "method": "sendMessage",
                "chat_id": chat_id,
                "text": text,
                "message_id": message_id,
            })
        self._send_json(200, resp)

    def _bot_send_chat_action(self, _token, body):
        chat_id = body.get("chat_id")
        if chat_id is None or chat_id == "":
            self._send_json(400, _error_body(
                400, "Bad Request: chat_id is required"))
            return
        action = body.get("action", "typing")
        with self.state.lock:
            self.state.seq += 1
            self.state.actions.append({
                "seq": self.state.seq,
                "method": "sendChatAction",
                "chat_id": chat_id,
                "action": action,
            })
        self._send_json(200, {"ok": True, "result": True})

    def _bot_send_photo(self, _token, body):
        chat_id = body.get("chat_id")
        photo = body.get("photo")
        if chat_id is None or chat_id == "":
            self._send_json(400, _error_body(
                400, "Bad Request: chat_id is required"))
            return
        # QUIRKS: photo phai la URL cong khai dang string — gui file -> 400.
        if (not isinstance(photo, str)
                or not (photo.startswith("http://")
                        or photo.startswith("https://"))):
            self._send_json(400, _error_body(
                400, "Bad Request: photo must be a public URL string"))
            return
        resp, message_id = self._send_result()
        with self.state.lock:
            self.state.sent.append({
                "seq": self.state.seq,
                "method": "sendPhoto",
                "chat_id": chat_id,
                "photo": photo,
                "caption": body.get("caption"),
                "message_id": message_id,
            })
        self._send_json(200, resp)

    def _bot_no_file_api(self, _token, _body):
        # QUIRKS: sendDocument/getFile deu 404 — khong co API file.
        self._send_json(404, _error_body(404))

    def _bot_get_webhook_info(self, _token, _body):
        # U5 DA KIEM CHUNG 15/11/2026: bot chua bao gio dat webhook tra
        # HTTP 200 + body error_code 404 ("Not Found"). May chu gia
        # khong cai setWebhook (U6) nen luon o trang thai nay.
        self._send_json(200, _error_body(404))


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, state, verbose=False):
        self.state = state
        self.verbose = verbose
        super().__init__(address, handler)


class FakeZaloServer:
    """May chu Zalo gia, chi bind 127.0.0.1, dung trong test.

    ``tokens``: danh sach token GIA duoc chap nhan (vi du
    ``["TEST_TOKEN_DUMMY_A"]``). Token khac -> 401. CAM truyen token that.
    ``port``: 0 = chon cong ngau nhien (doc lai qua thuoc tinh ``port``).
    """

    def __init__(self, tokens=None, port=0, host="127.0.0.1",
                 send_returns_message_id=True,
                 get_updates_returns_list=False,
                 empty_poll_wait_seconds=0.1, empty_poll_http_status=200,
                 verbose=False):
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError(
                "FakeZaloServer chi duoc bind localhost, got %r" % (host,))
        tokens = [DEFAULT_TOKEN] if tokens is None else list(tokens)
        if not tokens or any(not t for t in tokens):
            raise ValueError("can it nhat 1 token gia khac rong")
        seen = set()
        unique_tokens = []
        for token in tokens:
            if token not in seen:
                seen.add(token)
                unique_tokens.append(token)
        self._state = _State(
            unique_tokens,
            send_returns_message_id=send_returns_message_id,
            get_updates_returns_list=get_updates_returns_list,
            empty_poll_wait_seconds=empty_poll_wait_seconds,
            empty_poll_http_status=empty_poll_http_status,
        )
        self._requested_port = port
        self._verbose = verbose
        self._httpd = None
        self._thread = None
        self._port = None

    @property
    def port(self):
        if self._port is None:
            raise RuntimeError("server chua start()")
        return self._port

    @property
    def base_url(self):
        return "http://%s:%d" % (HOST, self.port)

    @property
    def tokens(self):
        return list(self._state.tokens)

    def start(self):
        """Khoi dong server tren luong nen. Tra ve cong dang nghe."""
        if self._httpd is not None:
            return self._port
        self._httpd = _HTTPServer(
            (HOST, self._requested_port), _Handler, self._state,
            verbose=self._verbose,
        )
        self._port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="fake-zalo-server",
            daemon=True,
        )
        self._thread.start()
        return self._port

    def stop(self):
        """Tat sach: dung nhan request, dong cong, cho luong ket thuc."""
        httpd, thread = self._httpd, self._thread
        self._httpd = None
        self._thread = None
        self._port = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None:
            thread.join(timeout=5)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="May chu Zalo GIA (localhost, chi de test/debug).")
    parser.add_argument("--port", type=int, default=0,
                        help="cong nghe (0 = ngau nhien, mac dinh 0)")
    parser.add_argument("--token", action="append", default=None,
                        help="token GIA duoc chap nhan (lap lai neu nhieu; "
                             "mac dinh TEST_TOKEN_DUMMY_A)")
    parser.add_argument("--empty-wait", type=float, default=0.1,
                        help="so giay cho mo phong long-poll khi rong "
                             "(mac dinh 0.1)")
    parser.add_argument("--send-returns-message-id", action="store_true",
                        default=True,
                        help="response gui co message_id (mac dinh bat)")
    parser.add_argument("--no-send-returns-message-id", action="store_false",
                        dest="send_returns_message_id",
                        help="response gui KHONG co message_id")
    parser.add_argument("--get-updates-returns-list", action="store_true",
                        help="getUpdates tra result dang list")
    parser.add_argument("--verbose", action="store_true",
                        help="ghi log request (che token, khong ghi body)")
    args = parser.parse_args(argv)

    server = FakeZaloServer(
        tokens=args.token,
        port=args.port,
        send_returns_message_id=args.send_returns_message_id,
        get_updates_returns_list=args.get_updates_returns_list,
        empty_poll_wait_seconds=args.empty_wait,
        verbose=args.verbose,
    )
    port = server.start()
    print("Fake Zalo server listening on 127.0.0.1:%d" % port, flush=True)
    print("valid tokens: %d (values not printed)" % len(server.tokens),
          flush=True)
    print("control API: POST /__control/inject|script|reset, "
          "GET /__control/sent|calls|config (test only)", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        print("Fake Zalo server stopped", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
