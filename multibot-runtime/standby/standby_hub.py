#!/usr/bin/env python3
"""Hub phu (standby) — chi nghe localhost, khong mo ra ngoai.

RANH GIOI KIENT TRUC (noi thang, nghien cuu phan 1): may ao Muse
KHONG nhan ket noi vao (khong co Tailscale Serve, IP doi sau moi
lan thay VM). Hub nay bind 127.0.0.1:18765 CHI DE PHUC VU TAI
CHO TAI KHOAN muse-chinh TREN CHINH MAY NAY + de test. 3 tai
khoan kia va chu nhan KHONG goi duoc vao hub phu tren may nay.
Muon ho dung duoc thi can giai quyet duong vao truoc — diem chan
da neu trong nghien cuu, khong tu sua bang cach mo cong.

Che do:
- STANDBY / DRAINING: GET phuc vu tu mirror; moi POST tra 503
  {"error": "standby_read_only", "retry_after": 30}.
- LEADER: POST ghi qua store that (leader/), roi dong bo nguoc
  ve mirror (feed-shaped, origin standby) de failback lay delta.
Xac thuc: dung secret cua chinh muse-chinh trong center-config
tren may nay (fetch cho GET, push cho POST). Tai khoan khac
-> 404 (giong gateway). KHONG nhan secret cua 3 tai khoan kia.

Cach dung:
  python3 standby_hub.py [--port 18765]
"""

from __future__ import annotations

import argparse
import hmac
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from standby_common import (  # noqa: E402
    ACCOUNT_ID,
    HUB_ID_STANDBY,
    LEADER_ROOT,
    ensure_dirs,
    load_center_store_module,
    load_muse_config,
    now_iso,
    read_mode_state,
)
from standby_store import StandbyMirror  # noqa: E402

BIND = "127.0.0.1"
DEFAULT_PORT = 18765
MAX_BODY_BYTES = 202 * 1024 * 1024  # nhu receiver (200MB + mep)


def _load_multipart():
    sys.path.insert(0, str(Path.home() / "workspace" / "multibot-code" / "shared"))
    import multipart
    return multipart


class StandbyHub:
    def __init__(self):
        self.mirror = StandbyMirror()
        self.config = load_muse_config()

    def mode_state(self):
        return read_mode_state()

    def _authed(self, headers, secret):
        auth = headers.get("Authorization") or ""
        if not auth.startswith("Bearer "):
            return False
        return hmac.compare_digest(auth[7:], secret)

    def leader_store(self):
        """Mo store LEADER (da build + kiem 0-repair luc failover)."""
        center_store = load_center_store_module()
        return center_store.CenterStore(LEADER_ROOT)

    def sync_leader_to_mirror(self):
        """Keo event moi tu leader store ve mirror (origin standby)."""
        store = self.leader_store()
        since = self.mirror.max_seq()
        items, _latest, _floor = store.get_feed(since, 100)
        if not items:
            return 0
        result = self.mirror.apply_feed_page(
            items, store.latest_seq(), 0, origin_hub=HUB_ID_STANDBY)
        # Copy file moi tu leader store sang mirror.
        for item in items:
            record = item.get("record") or {}
            meta = record.get("file")
            if isinstance(meta, dict) and meta.get("file_id"):
                file_id = meta["file_id"]
                if self.mirror.get_file_meta(file_id) is None:
                    src = store.file_bytes_path(file_id)
                    if src is not None:
                        self.mirror.write_file(
                            file_id, meta, Path(src).read_bytes())
        return result["applied"]


def make_handler(hub):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send_json(self, code, obj, extra=None):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            if extra:
                for key, value in extra.items():
                    self.send_header(key, str(value))
            self.end_headers()
            self.wfile.write(raw)

        def _log(self, method, path, status):
            print("%s %s %s %s" % (now_iso(), method, path, status),
                  flush=True)

        def _read_json_body(self):
            if getattr(self, "_post_body", None) is None:
                return None
            try:
                data = json.loads(self._post_body.decode("utf-8"))
            except ValueError:
                return None
            return data if isinstance(data, dict) else None

        def _drain_json_body(self):
            """Doc (va bo) body JSON truoc moi tra loi som.

            Bat buoc voi HTTP/1.1 keep-alive: neu tra 401/403/503 ma
            khong doc het body thi request sau tren cung ket noi se
            doc nham body thua thanh request line -> 400 oan.
            File upload (multipart) khong di duong nay — nhanh
            /files tu doc raw o duoi.
            """
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > 1024 * 1024:
                self._post_body = None
                if length > 1024 * 1024:
                    self.close_connection = True
                return False
            try:
                self._post_body = self.rfile.read(length)
            except OSError:
                self._post_body = None
                return False
            return True

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            parts = parsed.path.split("/")
            query = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/":
                self._send_json(404, {"error": "not_found"})
                self._log("GET", "/", 404)
                return
            if parsed.path == "/health":
                state = hub.mode_state()
                counts = hub.mirror.counts()
                self._send_json(200, {
                    "hub": HUB_ID_STANDBY,
                    "mode": state["mode"],
                    "epoch": state["epoch"],
                    "latest_seq": counts["latest_seq"],
                    "open_tasks": None,
                    "counts": counts,
                    "reachable_from": "127.0.0.1 only — 3 tai khoan kia "
                                     "KHONG goi duoc vao (xem README)",
                })
                self._log("GET", "/health", 200)
                return
            if len(parts) < 5 or parts[1] != "v1" or parts[2] != "center":
                self._send_json(404, {"error": "not_found"})
                self._log("GET", parsed.path, 404)
                return
            account_id = parts[3]
            endpoint = parts[4]
            if account_id != ACCOUNT_ID:
                self._send_json(404, {"error": "not_found"})
                self._log("GET", parsed.path, 404)
                return
            if not hub._authed(self.headers, hub.config["fetch_secret"]):
                self._send_json(401, {"error": "unauthorized"})
                self._log("GET", parsed.path, 401)
                return
            if endpoint == "health":
                state = hub.mode_state()
                counts = hub.mirror.counts()
                tasks = hub.mirror.load_tasks()
                now_open = sum(1 for t in tasks.values()
                               if t.get("status") not in ("da-xac-nhan", "huy", "da-xoa"))
                self._send_json(200, {
                    "hub": HUB_ID_STANDBY,
                    "mode": state["mode"],
                    "epoch": state["epoch"],
                    "latest_seq": counts["latest_seq"],
                    "open_tasks": now_open,
                    "accounts": len(hub.mirror.learned_accounts()),
                })
                self._log("GET", parsed.path, 200)
                return
            if endpoint == "feed":
                try:
                    since = int(query.get("since", ["0"])[0])
                    limit = min(int(query.get("limit", ["100"])[0]), 100)
                except ValueError:
                    self._send_json(400, {"error": "bad_params"})
                    self._log("GET", parsed.path, 400)
                    return
                room = query.get("room", [None])[0]
                items, latest, floor = hub.mirror.serve_feed(
                    account_id, since, limit, room)
                self._send_json(200, {"events": items,
                                      "latest_seq": latest,
                                      "floor_seq": floor})
                self._log("GET", parsed.path, 200)
                return
            if endpoint == "tasks" and len(parts) == 5:
                # Danh sach viec (chi doc, tu mirror). Gateway PC
                # khong co route nay; hub phu them de doi chieu/kie
                # m tra nhanh, khong anh huong dong bo hay failover.
                tasks = hub.mirror.load_tasks()
                rows = [tasks[k] for k in sorted(tasks)]
                self._send_json(200, {"tasks": rows,
                                      "count": len(rows)})
                self._log("GET", parsed.path, 200)
                return
            if endpoint == "tasks" and len(parts) == 6:
                task = hub.mirror.get_task(parts[5])
                if task is None:
                    self._send_json(404, {"error": "not_found"})
                    self._log("GET", parsed.path, 404)
                    return
                self._send_json(200, {"task": task})
                self._log("GET", parsed.path, 200)
                return
            if endpoint == "files" and len(parts) == 6:
                meta = hub.mirror.get_file_meta(parts[5])
                path = hub.mirror.file_bytes_path(parts[5])
                if meta is None or path is None:
                    self._send_json(404, {"error": "not_found"})
                    self._log("GET", parsed.path, 404)
                    return
                data = Path(path).read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.send_header(
                    "Content-Disposition",
                    'attachment; filename="%s"' % meta.get("file_name", "file"))
                self.end_headers()
                self.wfile.write(data)
                self._log("GET", parsed.path, 200)
                return
            self._send_json(404, {"error": "not_found"})
            self._log("GET", parsed.path, 404)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            parts = parsed.path.split("/")
            state = hub.mode_state()
            if len(parts) < 5 or parts[1] != "v1" or parts[2] != "center":
                self._send_json(404, {"error": "not_found"})
                self._log("POST", parsed.path, 404)
                return
            account_id = parts[3]
            endpoint = parts[4]
            # Doc body JSON truoc moi cua tra loi som (ghi chu o
            # _drain_json_body); nhanh /files tu doc multipart sau.
            if endpoint != "files":
                self._drain_json_body()
            if account_id != ACCOUNT_ID:
                self._send_json(404, {"error": "not_found"})
                self._log("POST", parsed.path, 404)
                return
            if not hub._authed(self.headers, hub.config["push_secret"]):
                self._send_json(401, {"error": "unauthorized"})
                self._log("POST", parsed.path, 401)
                return
            # Cua che do: chi LEADER moi nhan ghi.
            if state["mode"] != "LEADER":
                if endpoint == "files":
                    # Multipart cung phai doc het truoc khi tra 503
                    # (khong thi keep-alive hong nhu _drain_json_body).
                    try:
                        length = int(self.headers.get("Content-Length") or 0)
                        if 0 < length <= MAX_BODY_BYTES:
                            self.rfile.read(length)
                        else:
                            self.close_connection = True
                    except (ValueError, OSError):
                        self.close_connection = True
                self._send_json(503, {
                    "error": "standby_read_only",
                    "mode": state["mode"],
                    "detail": "hub phu dang %s, khong nhan ghi"
                              % state["mode"],
                }, extra={"Retry-After": "30"})
                self._log("POST", parsed.path, 503)
                return
            if endpoint == "typing":
                self._send_json(501, {"error": "typing_not_supported_in_standby"})
                self._log("POST", parsed.path, 501)
                return
            try:
                store = hub.leader_store()
            except Exception as exc:  # noqa: BLE001
                self._send_json(503, {"error": "leader_not_ready",
                                      "detail": type(exc).__name__})
                self._log("POST", parsed.path, 503)
                return
            center_store = load_center_store_module()
            if endpoint == "files" and len(parts) == 5:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if length <= 0 or length > MAX_BODY_BYTES:
                    self._send_json(413, {"error": "file_too_large"})
                    self._log("POST", parsed.path, 413)
                    return
                try:
                    raw = self.rfile.read(length)
                except OSError:
                    self._send_json(400, {"error": "bad_body"})
                    self._log("POST", parsed.path, 400)
                    return
                multipart = _load_multipart()
                try:
                    _fields, files = multipart.parse_multipart(
                        raw, self.headers.get("Content-Type") or "")
                except ValueError:
                    self._send_json(400, {"error": "bad_multipart"})
                    self._log("POST", parsed.path, 400)
                    return
                if len(files) != 1 or files[0].get("name") != "file":
                    self._send_json(400, {"error": "bad_file_field"})
                    self._log("POST", parsed.path, 400)
                    return
                upload = files[0]
                try:
                    meta = store.save_file(
                        account_id, upload.get("filename") or "",
                        upload.get("data") or b"")
                except center_store.CenterError as exc:
                    self._send_json(exc.http_status,
                                    {"error": exc.error})
                    self._log("POST", parsed.path, exc.http_status)
                    return
                # Copy file sang mirror (giu nguyen file_id leader).
                hub.mirror.write_file(
                    meta["file_id"], meta, upload.get("data") or b"")
                self._send_json(200, {"file_id": meta["file_id"],
                                      "file_name": meta["file_name"],
                                      "file_size": meta["file_size"],
                                      "sha256": meta["sha256"]})
                self._log("POST", parsed.path, 200)
                return
            payload = self._read_json_body()
            if payload is None:
                self._send_json(400, {"error": "bad_body"})
                self._log("POST", parsed.path, 400)
                return
            if endpoint == "tasks" and len(parts) == 5:
                assigned_to = payload.get("assigned_to")
                assignees = (assigned_to if isinstance(assigned_to, list)
                             else [assigned_to])
                known = set(hub.mirror.learned_accounts())
                if not all(isinstance(a, str) and a in known
                           for a in assignees):
                    self._send_json(400, {"error": "bad_assigned_to",
                                          "detail": "nguoi nhan chua tung "
                                                    "xuat hien trong mirror"})
                    self._log("POST", parsed.path, 400)
                    return
                try:
                    task, dup = store.create_task(
                        account_id, payload.get("title"),
                        payload.get("body"), payload.get("kind"),
                        assignees, payload.get("due_at"),
                        payload.get("client_key"))
                except center_store.CenterError as exc:
                    self._send_json(exc.http_status, {"error": exc.error})
                    self._log("POST", parsed.path, exc.http_status)
                    return
                hub.sync_leader_to_mirror()
                self._send_json(200, {"task_id": task["task_id"],
                                      "duplicate": dup})
                self._log("POST", parsed.path, 200)
                return
            if endpoint == "tasks" and len(parts) == 7 and parts[6] == "status":
                task_id = parts[5]
                task = store.get_task(task_id)
                if task is None:
                    self._send_json(404, {"error": "task_not_found"})
                    self._log("POST", parsed.path, 404)
                    return
                assignees = center_store._as_assignee_list(task.get("assigned_to"))
                if account_id in assignees:
                    role = "assigned_to"
                elif account_id == task.get("assigned_from"):
                    role = "assigned_from"
                elif account_id == "owner":
                    role = "owner"
                else:
                    self._send_json(403, {"error": "forbidden",
                                          "code": "not_assignee"})
                    self._log("POST", parsed.path, 403)
                    return
                try:
                    task, dup = store.change_status(
                        task_id, payload.get("to_status"), account_id,
                        role, payload.get("note"),
                        payload.get("client_key"))
                except center_store.CenterError as exc:
                    self._send_json(exc.http_status, {"error": exc.error})
                    self._log("POST", parsed.path, exc.http_status)
                    return
                hub.sync_leader_to_mirror()
                self._send_json(200, {"task_id": task["task_id"],
                                      "status": task["status"],
                                      "duplicate": dup})
                self._log("POST", parsed.path, 200)
                return
            if endpoint == "messages" and len(parts) == 5:
                kind = payload.get("kind")
                if kind not in ("hoi", "bao-cao"):
                    self._send_json(400, {"error": "kind_not_allowed"})
                    self._log("POST", parsed.path, 400)
                    return
                try:
                    message, dup = store.append_message(
                        account_id, kind, payload.get("to_account"),
                        payload.get("task_id"), payload.get("body"),
                        payload.get("msg_id"),
                        file_id=payload.get("file_id"),
                        room=payload.get("room"),
                        client_key=payload.get("client_key"))
                except center_store.CenterError as exc:
                    self._send_json(exc.http_status, {"error": exc.error})
                    self._log("POST", parsed.path, exc.http_status)
                    return
                hub.sync_leader_to_mirror()
                self._send_json(200, {"msg_id": message["msg_id"],
                                      "duplicate": dup})
                self._log("POST", parsed.path, 200)
                return
            self._send_json(404, {"error": "not_found"})
            self._log("POST", parsed.path, 404)

        def do_PUT(self):
            self._send_json(501, {"error": "not_supported"})
            self._log("PUT", self.path, 501)

        def do_DELETE(self):
            self._send_json(501, {"error": "not_supported"})
            self._log("DELETE", self.path, 501)

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description="Hub phu standby (localhost only)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    ensure_dirs()
    hub = StandbyHub()
    server = ThreadingHTTPServer((BIND, args.port), make_handler(hub))
    print("standby hub: http://%s:%d (chi localhost; mode=%s)"
          % (BIND, args.port, hub.mode_state()["mode"]), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
