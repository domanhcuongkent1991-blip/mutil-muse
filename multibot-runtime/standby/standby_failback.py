#!/usr/bin/env python3
"""Chuyen ve trung tam chinh (failback) — PC bat lai.

Thu tu bat buoc (nghien cuu phan 3 §6, phan 2 §5):
  1. PC bat (prober UP) + khong phan ky (pc_latest_seq <= base_seq
     luc failover; neu PC co ghi moi trong luc "tat" -> DUNG, ca
     hai chi doc, bao chu nhan — KHONG tu gop).
  2. Xuat delta bundle (event goc standby + file + manifest + hash).
  3. Day delta len PC qua receiver san co (file truoc, viec sau,
     doi trang thai, tin sau; giu nguyen msg_id/task_id goc;
     client_key tong hop dinh danh "standby-replay:<origin_seq>"
     de thu lai thi dedupe). Gioi han 1 request/2s/tai khoan.
  4. Kiem chung: moi event replay-duoc phai co mat tren PC (theo
     id + noi dung), file doi chieu sha256. Lech -> DUNG, giu
     nguyen LEADER, KHONG ha cap.
  5. Neu khop: DRAINING -> dong bo lai toan bo tu PC (realign)
     -> STANDBY (epoch+1). Luc nay PC moi la ben ghi duy nhat.

Gioi han replay qua receiver (phan 3 §3.5, noi thang):
- KHONG replay duoc: chuyen tay (reassign), doi loai viec, xoa
  tin/file, luu tru viec, XOA HAN viec (task_archived — can
  endpoint sync-import, chua co tren PC), note doi trang thai,
  seen_at, report_role goc (PC tinh lai, co the lech). Event nao
  roi vao nhom nay -> vao conflicts + verdict BLOCKED, doi
  endpoint sync-import (chua co tren PC) hoac xu ly tay. Khi
  BLOCKED vi ly do nay, bao cao phai NEU RO ten viec + thao tac
  gay ket (khong ket cam).
- Tu 1.4.0, receiver DA CO 3 route sua/xoa/khoi phuc viec nen
  plan_replay replay duoc: sua tieu de/noi dung/han (task_updated
  -> POST .../tasks/<id>/update), xoa mem (task_deleted ->
  POST .../tasks/<id>/delete), khoi phuc (task_restored ->
  POST .../tasks/<id>/restore). Chi xoa han la chua replay duoc.
- (PB2-1/PB2-2, 08/12/2026 — THIET-KE §6.1) Kenh replay dac
  quyen: caller tren URL LUON la tai khoan hub (muse-chinh, tai
  khoan duy nhat hub giu push secret); nguoi lam goc (actor — co
  the la "owner") di kem trong body
  ``"replay": {"seq": <origin_seq>, "actor": <actor>}`` de
  receiver suy dung vai store ("owner" / assigned_from /
  assigned_to). Op update co marker replay thi mien kiem
  due_in_past (han hop le luc sua tren LEADER, chi troi qua trong
  luc failover). LocalStoreTarget mo phong dung cong account +
  suy vai nay (caller "owner" truc tiep -> 404 nhu receiver that).
- Chi co tin `hoi`/`bao-cao` moi POST duoc; tin `giao-viec` do hub
  tu sinh o ca 2 ben (PC tu sinh lai khi tao viec) -> bo qua
  khi replay, khong tinh la thieu.
- File tai len PC duoc cap file_id MOI; giu bang anh xa cu<->moi
  trong bundle, viet lai tham chieu file trong tin replay.

Mac dinh la --dry-run (chi xuat bundle + ke hoach, khong POST,
khong doi mode). --live moi day that + doi mode khi kiem chung dat.
KHONG co co --force bo qua phan ky: phan ky la BLOCKED tuyet doi.

Cach dung:
  python3 standby_failback.py --dry-run
  python3 standby_failover.py --status   (xem mode truoc)
  python3 standby_failback.py --live
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from standby_common import (  # noqa: E402
    ACCOUNT_ID,
    BUNDLES_DIR,
    HUB_ID_PC,
    HUB_ID_STANDBY,
    LEADER_ROOT,
    MODE_PATH,
    RECEIPTS_DIR,
    REPLAY_MIN_INTERVAL_SECONDS,
    atomic_write_json,
    append_jsonl,
    build_opener,
    ensure_dirs,
    load_muse_config,
    log_transition,
    now_iso,
    read_json,
    read_mode_state,
    sha256_bytes,
    write_mode_state,
)
from standby_store import StandbyMirror  # noqa: E402

UNREPLAYABLE_TASK_ARCHIVED = "task_archived"
UNREPLAYABLE_MESSAGE_DELETED = "message_deleted"
UNREPLAYABLE_FILE_DELETED = "file_deleted"


def replay_client_key(origin_seq):
    return "standby-replay:%s:%d" % (HUB_ID_STANDBY, origin_seq)


def _replay_marker(seq, actor):
    """Marker replay gui kem body (THIET-KE §6.1, PB2-1/PB2-2).

    ``{"seq": <seq goc tren LEADER>, "actor": <nguoi lam goc>}``.
    ``actor`` chi gui kem khi co gia tri (vd "owner" hoac tai khoan
    giao viec goc); khong co actor thi receiver suy vai tu tai khoan
    tren URL nhu cu. Caller tren URL LUON la ACCOUNT_ID (tai khoan
    hub — duy nhat hub giu push secret), khong lay assigned_from /
    history by lam caller nua (tranh 404 "owner" + 401 sai secret).
    """
    marker = {"seq": seq}
    if actor:
        marker["actor"] = actor
    return marker


def build_multipart(file_name, data):
    boundary = "----standby-" + secrets.token_hex(12)
    body = (b"--" + boundary.encode() + b"\r\n"
            + b'Content-Disposition: form-data; name="file"; filename="'
            + file_name.encode("utf-8", "replace").replace(b'"', b"")
            + b'"\r\nContent-Type: application/octet-stream\r\n\r\n'
            + data + b"\r\n--" + boundary.encode() + b"--\r\n")
    return body, "multipart/form-data; boundary=%s" % boundary


class HttpReceiverTarget:
    """Day delta len PC qua receiver 8766 (POST, push secret)."""

    def __init__(self, config):
        self.config = config
        self.opener = build_opener(config["via_proxy"])
        self._last_call = 0.0

    def _throttle(self):
        wait = REPLAY_MIN_INTERVAL_SECONDS - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

    def _post_json(self, path, payload):
        self._throttle()
        url = self.config["receiver_endpoint"].rstrip("/") + path
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=raw, method="POST", headers={
            "Authorization": "Bearer " + self.config["push_secret"],
            "X-Muse-Account": ACCOUNT_ID,
            "Content-Type": "application/json",
        })
        return self._read(req)

    def _post_multipart(self, path, file_name, data):
        self._throttle()
        url = self.config["receiver_endpoint"].rstrip("/") + path
        body, ctype = build_multipart(file_name, data)
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": "Bearer " + self.config["push_secret"],
            "X-Muse-Account": ACCOUNT_ID,
            "Content-Type": ctype,
        })
        return self._read(req)

    def _read(self, req):
        try:
            with self.opener.open(req, timeout=30) as resp:
                return {"ok": True, "status": resp.status,
                        "body": json.loads(resp.read().decode("utf-8")),
                        "duplicate": False}
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                body = {}
            dup = bool(isinstance(body, dict) and body.get("duplicate"))
            return {"ok": exc.code == 200, "status": exc.code,
                    "body": body, "duplicate": dup}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": 0, "body": {},
                    "error": "%s" % type(exc).__name__}

    def upload_file(self, caller, file_name, data):
        res = self._post_multipart(
            "/v1/center/%s/files" % caller, file_name, data)
        return res

    def create_task(self, caller, payload, replay=None):
        payload = dict(payload)
        if replay is not None:
            payload["replay"] = replay
        return self._post_json("/v1/center/%s/tasks" % caller, payload)

    def change_status(self, caller, task_id, to_status, note, client_key,
                      replay=None):
        payload = {"to_status": to_status, "note": note,
                   "client_key": client_key}
        if replay is not None:
            payload["replay"] = replay
        return self._post_json(
            "/v1/center/%s/tasks/%s/status" % (caller, task_id),
            payload)

    def update_task(self, caller, task_id, fields, note, client_key,
                    replay=None):
        """(1.4.0) POST .../tasks/<id>/update: sua title/body/due_at."""
        payload = dict(fields)
        if note is not None:
            payload["note"] = note
        payload["client_key"] = client_key
        if replay is not None:
            payload["replay"] = replay
        return self._post_json(
            "/v1/center/%s/tasks/%s/update" % (caller, task_id), payload)

    def delete_task(self, caller, task_id, reason, client_key,
                    replay=None):
        """(1.4.0) POST .../tasks/<id>/delete: xoa mem -> da-xoa."""
        payload = {"reason": reason, "client_key": client_key}
        if replay is not None:
            payload["replay"] = replay
        return self._post_json(
            "/v1/center/%s/tasks/%s/delete" % (caller, task_id),
            payload)

    def restore_task(self, caller, task_id, note, client_key,
                     replay=None):
        """(1.4.0) POST .../tasks/<id>/restore: khoi phuc da-xoa."""
        payload = {"client_key": client_key}
        if note is not None:
            payload["note"] = note
        if replay is not None:
            payload["replay"] = replay
        return self._post_json(
            "/v1/center/%s/tasks/%s/restore" % (caller, task_id), payload)

    def post_message(self, caller, payload):
        return self._post_json("/v1/center/%s/messages" % caller, payload)


class LocalStoreTarget:
    """Day delta vao 1 CenterStore that (chi dung cho mo phong test).

    Mo phong ngu nghia receiver: dedupe client_key/msg_id, gioi han
    chuyen doi TRANSITIONS, file phai ton tai truoc khi tin tham chieu.
    (PB2-1, 08/12/2026) Mo phong DUNG ca cong account cua receiver
    that: caller tren URL phai co trong accounts.json (khong co ->
    404 not_found — "owner" truc tiep KHONG qua duoc), vai store
    suy tu actor trong marker replay, op update co marker thi mien
    kiem due_in_past. Target cu tu suy vai "owner" cho caller
    "owner" nen da che mat loi duong HTTP that (test_15 khong bat
    duoc PB2-1) — khong duoc quay lai cach cu.
    """

    def __init__(self, store):
        self.store = store
        self.file_map = {}
        self._accounts_cache = None

    def _accounts(self):
        """accounts.json cua PC gia (doc 1 lan, giong receiver doc
        lai moi request nhung du cho test — file khong doi trong
        luc test chay)."""
        if self._accounts_cache is None:
            from standby_common import load_center_store_module
            cs = load_center_store_module()
            self._accounts_cache = cs.read_accounts(self.store.root)
        return self._accounts_cache

    def _check_account(self, caller):
        """404 neu caller khong phai tai khoan trong accounts.json
        (nhu receiver that, dong 637-640). Tra dict loi hoac None."""
        if caller not in self._accounts():
            return {"ok": False, "status": 404,
                    "body": {"error": "not_found"}, "duplicate": False}
        return None

    def upload_file(self, caller, file_name, data):
        try:
            meta = self.store.save_file(caller, file_name, data)
        except Exception as exc:  # noqa: BLE001 - CenterError
            status = getattr(exc, "http_status", 400)
            return {"ok": False, "status": status,
                    "body": {"error": getattr(exc, "error", "error")},
                    "duplicate": False}
        return {"ok": True, "status": 200,
                "body": {"file_id": meta["file_id"],
                         "sha256": meta["sha256"],
                         "file_size": meta["file_size"]},
                "duplicate": False}

    def create_task(self, caller, payload, replay=None):
        err = self._check_account(caller)
        if err is not None:
            return err
        # (PB2-1) Nguoi tao goc (actor) co the la "owner" hoac tai
        # khoan khac hub — giu dung assigned_from goc.
        store_caller = caller
        if replay and replay.get("actor"):
            store_caller = replay["actor"]
        try:
            task, dup = self.store.create_task(
                store_caller, payload.get("title"), payload.get("body"),
                payload.get("kind"), payload.get("assigned_to"),
                payload.get("due_at"), payload.get("client_key"))
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "http_status", 400)
            return {"ok": False, "status": status,
                    "body": {"error": getattr(exc, "error", "error")},
                    "duplicate": False}
        return {"ok": True, "status": 200,
                "body": {"task_id": task["task_id"]}, "duplicate": dup}

    def change_status(self, caller, task_id, to_status, note, client_key,
                      replay=None):
        err = self._check_account(caller)
        if err is not None:
            return err
        task = self.store.get_task(task_id)
        if task is None:
            return {"ok": False, "status": 404,
                    "body": {"error": "task_not_found"}, "duplicate": False}
        # (PB2-1) Vai suy tu actor goc trong marker replay (co the la
        # "owner"), khong suy tu caller tren URL. Thu tu nhu receiver:
        # assigned_to truoc, assigned_from sau.
        who = replay.get("actor") if replay and replay.get("actor") \
            else caller
        from standby_common import load_center_store_module
        cs = load_center_store_module()
        assignees = cs._as_assignee_list(task.get("assigned_to"))
        if who == "owner":
            role = "owner"
        elif who in assignees:
            role = "assigned_to"
        elif who == task.get("assigned_from"):
            role = "assigned_from"
        else:
            return {"ok": False, "status": 403,
                    "body": {"error": "forbidden"}, "duplicate": False}
        try:
            task, dup = self.store.change_status(
                task_id, to_status, who, role, note, client_key)
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "http_status", 400)
            return {"ok": False, "status": status,
                    "body": {"error": getattr(exc, "error", "error")},
                    "duplicate": dup if "dup" in dir() else False}
        return {"ok": True, "status": 200,
                "body": {"task_id": task["task_id"],
                         "status": task["status"]}, "duplicate": dup}

    def _role_for_update_delete_restore(self, caller, task, replay=None):
        """Vai cho 3 route 1.4.0: chi owner / assigned_from (nhu store).

        (PB2-1) Vai suy tu actor goc trong marker replay; caller
        "owner" truc tiep KHONG duoc chap nhan (receiver that tra
        404 truoc khi suy vai — xem _check_account)."""
        who = replay.get("actor") if replay and replay.get("actor") \
            else caller
        if who == "owner":
            return "owner", who
        if who == task.get("assigned_from"):
            return "assigned_from", who
        from standby_common import load_center_store_module
        cs = load_center_store_module()
        if who in cs._as_assignee_list(task.get("assigned_to")):
            return "assigned_to", who
        return None, who

    def _call_task_method(self, method, caller, task_id, *args,
                          replay=None):
        err = self._check_account(caller)
        if err is not None:
            return err
        task = self.store.get_task(task_id)
        if task is None:
            return {"ok": False, "status": 404,
                    "body": {"error": "task_not_found"}, "duplicate": False}
        role, who = self._role_for_update_delete_restore(
            caller, task, replay)
        if role is None:
            return {"ok": False, "status": 403,
                    "body": {"error": "forbidden"}, "duplicate": False}
        dup = False
        try:
            kwargs = {}
            # (PB2-2) Op update co marker replay thi mien kiem
            # due_in_past (nhu receiver that).
            if method == "update_task" and replay:
                kwargs["replay"] = True
            task, dup = getattr(self.store, method)(
                task_id, who, role, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "http_status", 400)
            return {"ok": False, "status": status,
                    "body": {"error": getattr(exc, "error", "error")},
                    "duplicate": False}
        return {"ok": True, "status": 200,
                "body": {"task_id": task["task_id"],
                         "status": task["status"]}, "duplicate": dup}

    def update_task(self, caller, task_id, fields, note, client_key,
                    replay=None):
        return self._call_task_method(
            "update_task", caller, task_id, fields, note, client_key,
            replay=replay)

    def delete_task(self, caller, task_id, reason, client_key,
                    replay=None):
        return self._call_task_method(
            "delete_task", caller, task_id, reason, client_key,
            replay=replay)

    def restore_task(self, caller, task_id, note, client_key,
                     replay=None):
        return self._call_task_method(
            "restore_task", caller, task_id, note, client_key,
            replay=replay)

    def post_message(self, caller, payload):
        try:
            message, dup = self.store.append_message(
                caller, payload.get("kind"), payload.get("to_account"),
                payload.get("task_id"), payload.get("body"),
                payload.get("msg_id"), file_id=payload.get("file_id"),
                room=payload.get("room"),
                client_key=payload.get("client_key"))
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "http_status", 400)
            return {"ok": False, "status": status,
                    "body": {"error": getattr(exc, "error", "error")},
                    "duplicate": False}
        return {"ok": True, "status": 200,
                "body": {"msg_id": message["msg_id"]}, "duplicate": dup}


class HttpPCReader:
    """Doc feed + file tu PC (GET) de kiem chung sau replay."""

    def __init__(self, config):
        self.config = config
        self.opener = build_opener(config["via_proxy"])

    def health(self):
        from standby_sync import gateway_get
        status, body, _err = gateway_get(
            self.opener,
            "%s/v1/center/%s/health" % (
                self.config["endpoint"], ACCOUNT_ID),
            self.config["fetch_secret"], 15, ACCOUNT_ID)
        if status != 200:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            return None

    def feed_since(self, since):
        from standby_sync import fetch_page
        items = []
        cursor = since
        latest = None
        while True:
            page = fetch_page(self.opener, self.config, cursor, 100)
            if "error" in page:
                return None, page["error"]
            items.extend(page["events"])
            latest = page.get("latest_seq", latest)
            if not page["events"] or cursor >= (latest or 0):
                break
            cursor = max(e["seq"] for e in page["events"]
                         if isinstance(e.get("seq"), int))
        return items, None

    def get_file(self, file_id):
        from standby_sync import download_file
        data, err = download_file(self.opener, self.config, file_id)
        return data


class LocalPCReader:
    """Doc tu 1 CenterStore that (mo phong test)."""

    def __init__(self, store):
        self.store = store

    def health(self):
        return {"latest_seq": self.store.latest_seq()}

    def feed_since(self, since):
        items, latest, _floor = self.store.get_feed(since, 100000)
        return items, None

    def get_file(self, file_id):
        path = self.store.file_bytes_path(file_id)
        if path is None:
            return None
        return Path(path).read_bytes()


def compute_delta(mirror, base_seq):
    """Event goc standby sau base_seq (thoi LEADER)."""
    events = [e for e in mirror.load_events()
              if e.get("origin_hub") == HUB_ID_STANDBY
              and isinstance(e.get("seq"), int)
              and e["seq"] > base_seq]
    events.sort(key=lambda e: e["seq"])
    return events


def _last_history_note(record):
    """Note cua muc lich su moi nhat trong ban ghi viec (neu co)."""
    history = (record or {}).get("history") or []
    if history and isinstance(history[-1], dict):
        note = history[-1].get("note")
        return note if isinstance(note, str) else None
    return None


def plan_replay(mirror, delta_events):
    """Chia delta thanh ops theo thu tu + loai khong replay duoc.

    Nhan dang tao viec vs doi trang thai: lan dau gap task_id trong
    TOAN BO mirror (ca goc PC) la tao viec; sau do la doi trang thai.
    Feed gom cac event ``task_updated``/``task_deleted``/
    ``task_restored`` (1.4.0) thanh kind ``task`` nen phan biet
    bang diff ban ghi viec so voi ban truoc:
      status -> ``da-xoa``           : op ``delete``  (POST .../delete)
      status ``da-xoa`` -> trang thai khac: op ``restore`` (POST .../restore)
      doi title/body/due_at         : op ``update``  (POST .../update,
                                      fields = cac truong doi, kem
                                      client_key=replay_client_key(seq))
      doi trang thai con lai        : op ``status``  (POST .../status)
    Chuyen tay / doi loai viec van khong replay duoc qua receiver.
    ``task_archived`` (xoa han, 1.4.0) can endpoint sync-import
    (chua co tren PC) -> unreplayable, ghi ro ten viec + thao tac
    de failback BLOCKED co thong bao ro rang thay vi ket cam.
    """
    ops = []
    skipped = []
    unreplayable = []
    # Chi tinh viec da co TRUOC delta (seq <= base_seq): viec xuat
    # hien lan dau TRONG delta la tao viec, sau do la doi trang thai.
    delta_start = min((e["seq"] for e in delta_events), default=0)
    seen_task_ids = set()
    known_titles = {}
    for event in mirror.load_events():
        if event.get("kind") == "task" and event.get("task_id"):
            record = event.get("record") or {}
            if isinstance(record.get("title"), str) and record["title"]:
                known_titles[event["task_id"]] = record["title"]
            if event.get("seq", 0) < delta_start:
                seen_task_ids.add(event["task_id"])
    prev_record = {}
    for event in mirror.load_events():
        if event.get("seq", 0) < delta_start and event.get("kind") == "task" \
                and event.get("task_id"):
            prev_record[event["task_id"]] = event.get("record") or {}
    delta_task_ids = set()
    for event in delta_events:
        kind = event.get("kind")
        record = event.get("record") or {}
        seq = event["seq"]
        if kind in (UNREPLAYABLE_TASK_ARCHIVED,
                    UNREPLAYABLE_MESSAGE_DELETED,
                    UNREPLAYABLE_FILE_DELETED):
            if kind == UNREPLAYABLE_TASK_ARCHIVED:
                title = (record.get("title")
                         or known_titles.get(event.get("task_id"))
                         or event.get("task_id"))
                reason = ("xoa han viec %r (%s) — can endpoint "
                          "sync-import (chua co tren PC)"
                          % (title, event.get("task_id")))
            else:
                reason = "receiver khong co endpoint"
            unreplayable.append({"seq": seq, "kind": kind,
                                 "task_id": event.get("task_id"),
                                 "reason": reason})
            continue
        if kind == "message":
            if record.get("kind") == "giao-viec" and record.get("source") == "hub":
                skipped.append({"seq": seq, "kind": kind,
                                "reason": "tin giao-viec do hub tu sinh, PC tu sinh lai"})
                continue
            file_meta = record.get("file")
            file_id = file_meta.get("file_id") if isinstance(file_meta, dict) else None
            ops.append({"op": "message", "seq": seq, "event": event,
                        "file_id": file_id})
            continue
        if kind == "task":
            task_id = event.get("task_id")
            if task_id not in delta_task_ids and task_id not in seen_task_ids:
                # Lan dau gap task_id trong delta va chua tung co -> tao viec.
                delta_task_ids.add(task_id)
                ops.append({"op": "create", "seq": seq, "event": event})
                prev_record[task_id] = record
                continue
            prev = prev_record.get(task_id) or {}
            old_status = prev.get("status")
            new_status = record.get("status")
            title = (record.get("title") or prev.get("title")
                     or known_titles.get(task_id) or task_id)
            changed_fields = {
                key: record.get(key) for key in ("title", "body", "due_at")
                if record.get(key) != prev.get(key)}
            if new_status == "da-xoa" and old_status != "da-xoa":
                # Xoa mem (1.4.0): di route /delete, KHONG di
                # change_status (hub tra 400 bad_transition).
                reason = (record.get("delete_reason")
                          or _last_history_note(record)
                          or "Xoa mem tren hub phu (failback replay)")
                ops.append({"op": "delete", "seq": seq, "event": event,
                            "reason": reason, "title": title})
            elif old_status == "da-xoa" and new_status != "da-xoa":
                # Khoi phuc (1.4.0): di route /restore.
                ops.append({"op": "restore", "seq": seq, "event": event,
                            "note": _last_history_note(record),
                            "title": title})
            elif changed_fields:
                # Sua tieu de/noi dung/han (1.4.0): di route /update.
                ops.append({"op": "update", "seq": seq, "event": event,
                            "fields": changed_fields,
                            "note": _last_history_note(record),
                            "title": title})
            elif (record.get("assigned_to") != prev.get("assigned_to")
                    or record.get("kind") != prev.get("kind")):
                unreplayable.append(
                    {"seq": seq, "kind": kind, "task_id": task_id,
                     "title": title,
                     "reason": "chuyen tay / doi loai viec khong replay "
                               "duoc qua receiver"})
                prev_record[task_id] = record
                continue
            elif new_status != old_status:
                ops.append({"op": "status", "seq": seq, "event": event})
            else:
                skipped.append({"seq": seq, "kind": kind,
                                "reason": "ban ghi viec khong doi trang thai (trung lap)"})
            prev_record[task_id] = record
            continue
        unreplayable.append({"seq": seq, "kind": kind,
                             "reason": "kind khong biet"})
    # File truoc, tin sau: gom file upload len dau ops (theo thu tu gap).
    file_ops = []
    seen_files = set()
    for op in ops:
        if op["op"] == "message" and op.get("file_id") \
                and op["file_id"] not in seen_files:
            seen_files.add(op["file_id"])
            file_ops.append({"op": "file", "seq": op["seq"],
                             "file_id": op["file_id"]})
    return {"file_ops": file_ops, "ops": ops, "skipped": skipped,
            "unreplayable": unreplayable}


def execute_replay(target, plan, mirror):
    """Chay ops len target. Tra ve (log, file_map, failed, task_map).

    QUAN TRONG: receiver tao viec moi cap task_id MOI (khong giu
    task_id goc — chi event-import moi giu duoc, phan 3 §2.1). Nen
    giu bang anh xa task_map: leader task_id -> PC task_id, de cac
    op doi trang thai / tin sau do tham chieu dung viec tren PC.
    """
    log = []
    file_map = {}
    task_map = {}
    failed = []
    for fop in plan["file_ops"]:
        file_id = fop["file_id"]
        meta = mirror.get_file_meta(file_id)
        data_path = mirror.file_bytes_path(file_id)
        if meta is None or data_path is None:
            failed.append({"seq": fop["seq"], "op": "file",
                           "file_id": file_id, "error": "thieu file o mirror"})
            continue
        data = Path(data_path).read_bytes()
        res = target.upload_file(meta.get("uploaded_by") or ACCOUNT_ID,
                                 meta.get("file_name") or file_id, data)
        entry = {"seq": fop["seq"], "op": "file", "file_id": file_id,
                 "status": res.get("status"), "ok": res.get("ok"),
                 "duplicate": res.get("duplicate", False)}
        if res.get("ok"):
            new_id = (res.get("body") or {}).get("file_id")
            new_sha = (res.get("body") or {}).get("sha256")
            if new_sha and new_sha != meta.get("sha256"):
                entry["ok"] = False
                entry["error"] = "sha256 sau tai len lech ban goc"
                failed.append(entry)
            else:
                file_map[file_id] = new_id
        else:
            entry["error"] = (res.get("body") or {}).get("error") or res.get("error")
            if res.get("status") == 409:
                entry["note"] = "409: ghi conflict, tiep tuc"
            elif res.get("status") in (401, 403):
                log.append(entry)
                failed.append(entry)
                return log, file_map, failed, task_map  # loi xac thuc: DUNG NGAY
            else:
                failed.append(entry)
            log.append(entry)
    for op in plan["ops"]:
        event = op["event"]
        record = event.get("record") or {}
        seq = op["seq"]
        if op["op"] == "create":
            payload = {
                "title": record.get("title"),
                "body": record.get("body"),
                "kind": record.get("kind"),
                "assigned_to": record.get("assigned_to"),
                "due_at": record.get("due_at"),
                "client_key": replay_client_key(seq),
            }
            if record.get("parent_task_id"):
                payload["parent_task_id"] = record["parent_task_id"]
            # (PB2-1) Caller tren URL luon la tai khoan hub; nguoi tao
            # goc (co the la "owner") di kem trong marker replay de
            # receiver giu dung assigned_from goc.
            res = target.create_task(
                ACCOUNT_ID, payload,
                replay=_replay_marker(seq, record.get("assigned_from")))
            entry = {"seq": seq, "op": "create",
                     "task_id": event.get("task_id"),
                     "status": res.get("status"), "ok": res.get("ok"),
                     "duplicate": res.get("duplicate", False)}
            if res.get("ok"):
                pc_task_id = (res.get("body") or {}).get("task_id")
                if pc_task_id:
                    task_map[event.get("task_id")] = pc_task_id
                    entry["pc_task_id"] = pc_task_id
            if not res.get("ok"):
                entry["error"] = (res.get("body") or {}).get("error") or res.get("error")
                if res.get("status") == 409:
                    entry["note"] = "409 client_key_conflict: ghi conflict, tiep tuc"
                elif res.get("status") in (401, 403):
                    log.append(entry)
                    failed.append(entry)
                    return log, file_map, failed, task_map
                else:
                    failed.append(entry)
            log.append(entry)
        elif op["op"] == "status":
            history = record.get("history") or []
            by = None
            if history and isinstance(history[-1], dict):
                by = history[-1].get("by")
            # (PB2-1) Caller tren URL luon la tai khoan hub; nguoi doi
            # trang thai goc (co the la "owner") di kem trong marker.
            pc_task_id = task_map.get(event.get("task_id"),
                                     event.get("task_id"))
            res = target.change_status(
                ACCOUNT_ID, pc_task_id, record.get("status"), "",
                replay_client_key(seq),
                replay=_replay_marker(seq, by))
            entry = {"seq": seq, "op": "status",
                     "task_id": event.get("task_id"),
                     "pc_task_id": pc_task_id,
                     "to_status": record.get("status"),
                     "status": res.get("status"), "ok": res.get("ok"),
                     "duplicate": res.get("duplicate", False)}
            if not res.get("ok"):
                entry["error"] = (res.get("body") or {}).get("error") or res.get("error")
                if res.get("status") == 400:
                    entry["note"] = "400 bad_transition: coi la da bi vuot qua, tiep tuc"
                elif res.get("status") == 409:
                    entry["note"] = "409: ghi conflict, tiep tuc"
                elif res.get("status") in (401, 403):
                    log.append(entry)
                    failed.append(entry)
                    return log, file_map, failed, task_map
                else:
                    failed.append(entry)
            log.append(entry)
        elif op["op"] in ("update", "delete", "restore"):
            # 1.4.0: sua/xoa mem/khoi phuc di dung route receiver moi.
            # (PB2-1) Caller tren URL luon la tai khoan hub; nguoi
            # giao goc (co the la "owner") di kem trong marker replay
            # de receiver suy dung vai "owner". (PB2-2) Marker replay
            # cung mien kiem due_in_past cho op update.
            pc_task_id = task_map.get(event.get("task_id"),
                                     event.get("task_id"))
            replay = _replay_marker(seq, record.get("assigned_from"))
            if op["op"] == "update":
                res = target.update_task(
                    ACCOUNT_ID, pc_task_id, op["fields"], op.get("note"),
                    replay_client_key(seq), replay=replay)
            elif op["op"] == "delete":
                res = target.delete_task(
                    ACCOUNT_ID, pc_task_id, op["reason"],
                    replay_client_key(seq), replay=replay)
            else:
                res = target.restore_task(
                    ACCOUNT_ID, pc_task_id, op.get("note"),
                    replay_client_key(seq), replay=replay)
            entry = {"seq": seq, "op": op["op"],
                     "task_id": event.get("task_id"),
                     "pc_task_id": pc_task_id,
                     "title": op.get("title"),
                     "status": res.get("status"), "ok": res.get("ok"),
                     "duplicate": res.get("duplicate", False)}
            if not res.get("ok"):
                entry["error"] = (res.get("body") or {}).get("error") or res.get("error")
                if res.get("status") == 409:
                    # Da lam roi (already_deleted / not_deleted /
                    # client_key_conflict) hoac dedupe: kiem chung
                    # sau se quyet dinh, khong dung o day.
                    entry["note"] = "409: ghi conflict, tiep tuc"
                elif res.get("status") in (401, 403):
                    log.append(entry)
                    failed.append(entry)
                    return log, file_map, failed, task_map  # loi xac thuc: DUNG NGAY
                else:
                    failed.append(entry)
            log.append(entry)
        elif op["op"] == "message":
            old_file = op.get("file_id")
            new_file = file_map.get(old_file) if old_file else None
            if old_file and not new_file:
                entry = {"seq": seq, "op": "message",
                         "msg_id": event.get("msg_id"),
                         "status": None, "ok": False,
                         "error": "file chua tai len duoc, bo qua tin"}
                failed.append(entry)
                log.append(entry)
                continue
            pc_task_id = None
            if record.get("task_id"):
                pc_task_id = task_map.get(record["task_id"],
                                         record["task_id"])
            payload = {
                "body": record.get("body"),
                "kind": record.get("kind"),
                "msg_id": event.get("msg_id"),
                "task_id": pc_task_id,
                "to_account": record.get("to_account"),
                "room": record.get("room") or "chung",
                "file_id": new_file,
                "client_key": replay_client_key(seq),
            }
            caller = record.get("from_account") or ACCOUNT_ID
            res = target.post_message(caller, payload)
            entry = {"seq": seq, "op": "message",
                     "msg_id": event.get("msg_id"),
                     "status": res.get("status"), "ok": res.get("ok"),
                     "duplicate": res.get("duplicate", False)}
            if not res.get("ok"):
                entry["error"] = (res.get("body") or {}).get("error") or res.get("error")
                if res.get("status") == 409:
                    entry["note"] = "409: ghi conflict, tiep tuc"
                elif res.get("status") in (401, 403):
                    log.append(entry)
                    failed.append(entry)
                    return log, file_map, failed, task_map
                else:
                    failed.append(entry)
            log.append(entry)
    return log, file_map, failed, task_map


def verify_on_pc(reader, plan, file_map, mirror, task_map=None):
    """Kiem chung sau replay: moi event replay-duoc phai co mat tren PC.

    Luu y: task tao qua receiver co task_id MOI tren PC (khong giu
    id goc) — doi chieu tao viec qua task_map (leader id -> PC id),
    khong doi chieu id goc. Tin thi giu nguyen msg_id.
    """
    task_map = task_map or {}
    items, err = reader.feed_since(0)
    if err is not None:
        return {"ok": False, "error": "khong doc duoc feed PC: %s" % err}
    pc_tasks = {}
    pc_msgs = {}
    for item in items or []:
        if item.get("kind") == "task" and item.get("task_id"):
            pc_tasks[item["task_id"]] = item.get("record") or {}
        elif item.get("kind") == "message" and item.get("msg_id"):
            pc_msgs[item["msg_id"]] = item.get("record") or {}
    # Viec: chi kiem trang thai CUOI cua moi viec. Cac op giua chung
    # da bi op sau cung viec do vuot qua — vd xoa mem roi khoi phuc
    # thi PC cuoi phai la trang thai sau khoi phuc, khong phai da-xoa
    # (kiem tung op rieng se bao sai). So sanh title/body/due_at/
    # status cua ban ghi cuoi voi viec tren PC.
    missing = []
    mismatched = []
    final_task_op = {}
    for op in plan["ops"]:
        if op["op"] in ("create", "status", "update", "delete", "restore"):
            final_task_op[op["event"].get("task_id")] = op
    for task_id, op in final_task_op.items():
        event = op["event"]
        record = event.get("record") or {}
        pc_task_id = task_map.get(task_id, task_id)
        got = pc_tasks.get(pc_task_id)
        title = record.get("title") or op.get("title")
        label = "viec %r (%s): %s" % (title, task_id, op["op"])
        if got is None:
            missing.append({"seq": op["seq"], "op": op["op"],
                            "task_id": task_id,
                            "pc_task_id": pc_task_id,
                            "detail": "%s — khong thay tren PC" % label})
            continue
        bad = ["%s PC=%r, muon %r" % (key, got.get(key), record.get(key))
               for key in ("title", "body", "due_at", "status")
               if got.get(key) != record.get(key)]
        if bad:
            mismatched.append({"seq": op["seq"], "op": op["op"],
                               "task_id": task_id,
                               "pc_task_id": pc_task_id,
                               "detail": "%s — %s" % (label, "; ".join(bad))})
    for op in plan["ops"]:
        event = op["event"]
        record = event.get("record") or {}
        if op["op"] == "message":
            got = pc_msgs.get(event.get("msg_id"))
            if got is None:
                missing.append({"seq": op["seq"], "op": "message",
                                "msg_id": event.get("msg_id")})
            elif got.get("body") != record.get("body"):
                mismatched.append({"seq": op["seq"], "op": "message",
                                   "msg_id": event.get("msg_id"),
                                   "reason": "body lech"})
    files_checked = []
    files_bad = []
    for old_id, new_id in file_map.items():
        meta = mirror.get_file_meta(old_id) or {}
        data = reader.get_file(new_id)
        if data is None:
            files_bad.append({"file_id": old_id, "new_file_id": new_id,
                              "error": "khong tai lai duoc tren PC"})
            continue
        digest = sha256_bytes(data)
        files_checked.append({"file_id": old_id, "new_file_id": new_id,
                              "sha256_match": digest == meta.get("sha256")})
        if digest != meta.get("sha256"):
            files_bad.append({"file_id": old_id, "new_file_id": new_id,
                              "error": "sha256 lech sau replay"})
    ok = not missing and not mismatched and not files_bad
    return {"ok": ok, "missing": missing, "mismatched": mismatched,
            "files_checked": files_checked, "files_bad": files_bad,
            "pc_tasks_seen": len(pc_tasks), "pc_messages_seen": len(pc_msgs)}


def do_failback(live=False, target=None, reader=None, config=None):
    """Chay failback. Mac dinh dry-run. Tra ve report dict."""
    ensure_dirs()
    mode_state = read_mode_state()
    report = {"at": now_iso(), "live": live, "mode_before": mode_state["mode"],
              "epoch_before": mode_state["epoch"], "verdict": None}
    if mode_state["mode"] not in ("LEADER", "DRAINING"):
        report["verdict"] = "BLOCKED"
        report["error"] = ("hub phu dang %s, khong co gi de chuyen ve "
                           "(can LEADER/DRAINING)" % mode_state["mode"])
        return report
    base_seq = mode_state.get("base_seq")
    if not isinstance(base_seq, int):
        report["verdict"] = "BLOCKED"
        report["error"] = "thieu base_seq luc failover — khong biet moc de doi chieu"
        return report
    mirror = StandbyMirror()
    if target is None or reader is None:
        if config is None:
            config = load_muse_config()
        target = HttpReceiverTarget(config)
        reader = HttpPCReader(config)
    health = reader.health()
    if health is None:
        report["verdict"] = "BLOCKED"
        report["error"] = "khong doc duoc health PC — PC chua chac da bat, DUNG"
        return report
    pc_latest = health.get("latest_seq")
    report["pc_latest_seq"] = pc_latest
    report["base_seq"] = base_seq
    if isinstance(pc_latest, int) and pc_latest > base_seq:
        # PC co ghi moi trong luc "tat" -> phan ky that su.
        report["verdict"] = "BLOCKED"
        report["error"] = ("PHAN KY: PC latest_seq=%s > base_seq=%s luc "
                           "failover. Ca hai hub chi doc, bao chu nhan, "
                           "KHONG tu gop." % (pc_latest, base_seq))
        return report
    delta = compute_delta(mirror, base_seq)
    plan = plan_replay(mirror, delta)
    report["delta_events"] = len(delta)
    report["plan"] = {"files": len(plan["file_ops"]),
                      "creates": sum(1 for o in plan["ops"] if o["op"] == "create"),
                      "statuses": sum(1 for o in plan["ops"] if o["op"] == "status"),
                      "updates": sum(1 for o in plan["ops"] if o["op"] == "update"),
                      "deletes": sum(1 for o in plan["ops"] if o["op"] == "delete"),
                      "restores": sum(1 for o in plan["ops"] if o["op"] == "restore"),
                      "messages": sum(1 for o in plan["ops"] if o["op"] == "message"),
                      "skipped": len(plan["skipped"]),
                      "unreplayable": plan["unreplayable"]}
    # Xuat bundle truoc moi hanh dong (vet kiem chung).
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bundle_dir = BUNDLES_DIR / ("failback-%s" % stamp)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    with open(bundle_dir / "delta.jsonl", "w", encoding="utf-8") as handle:
        for event in delta:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    file_map_seed = {}
    for fop in plan["file_ops"]:
        meta = mirror.get_file_meta(fop["file_id"]) or {}
        src = mirror.file_bytes_path(fop["file_id"])
        if src is not None:
            import shutil
            shutil.copyfile(src, bundle_dir / ("file-%s" % fop["file_id"]))
            file_map_seed[fop["file_id"]] = dict(meta)
    manifest = {"at": now_iso(), "base_seq": base_seq,
                "pc_latest_seq": pc_latest,
                "delta_events": len(delta),
                "plan": report["plan"],
                "unreplayable": plan["unreplayable"],
                "files": file_map_seed}
    atomic_write_json(bundle_dir / "manifest.json", manifest)
    report["bundle"] = str(bundle_dir)
    if plan["unreplayable"]:
        details = "; ".join(
            "seq %s: %s" % (item.get("seq"), item.get("reason"))
            for item in plan["unreplayable"][:5])
        if len(plan["unreplayable"]) > 5:
            details += "; ... (+%d event nua, xem bundle)" % (
                len(plan["unreplayable"]) - 5)
        report["verdict"] = "BLOCKED"
        report["error"] = ("delta co %d event khong replay duoc qua "
                           "receiver: %s. Can endpoint sync-import "
                           "(chua co tren PC) hoac xu ly tay. Ghi vao "
                           "bundle, DUNG, khong ha cap."
                           % (len(plan["unreplayable"]), details))
        return report
    if not live:
        report["verdict"] = "DRY-RUN"
        report["note"] = ("Bundle da xuat. Chay kem --live de day that. "
                          "Chua doi mode, chua POST gi.")
        return report
    # --live: day that.
    replay_log, file_map, failed, task_map = execute_replay(
        target, plan, mirror)
    report["replay_log"] = replay_log
    report["file_map"] = file_map
    report["task_map"] = task_map
    hard_failed = [f for f in failed
                   if f.get("status") not in (400, 409)]
    if hard_failed:
        report["verdict"] = "BLOCKED"
        report["error"] = ("replay loi nang %d op (khong phai 400/409). "
                           "Giu nguyen LEADER, khong ha cap."
                           % len(hard_failed))
        report["failed"] = hard_failed
        return report
    verification = verify_on_pc(reader, plan, file_map, mirror, task_map)
    report["verification"] = verification
    if not verification.get("ok"):
        problems = (verification.get("missing", [])
                    + verification.get("mismatched", [])
                    + verification.get("files_bad", []))
        details = "; ".join(
            item.get("detail") or item.get("reason") or item.get("error")
            or str(item)
            for item in problems[:5])
        if len(problems) > 5:
            details += "; ... (+%d muc nua, xem verification)" % (
                len(problems) - 5)
        report["verdict"] = "BLOCKED"
        report["error"] = ("kiem chung sau replay KHONG KHOP: %s. "
                           "Giu nguyen LEADER, khong ha cap." % details)
        return report
    # Khop: DRAINING -> realign (dong bo lai toan bo tu PC) -> STANDBY.
    epoch = mode_state["epoch"] + 1
    write_mode_state("DRAINING", epoch, "standby_failback.py",
                     "failback: replay khop, dang ha cap", extra={
                         "base_seq": base_seq,
                         "pc_latest_seq": pc_latest})
    log_transition(mode_state["mode"], "DRAINING", epoch,
                   "failback: replay khop, dang ha cap")
    import standby_sync
    realign = standby_sync.full_resync(config or load_muse_config(),
                                       mirror, dry_run=False)
    report["realign"] = realign
    if realign.get("error"):
        report["verdict"] = "BLOCKED"
        report["error"] = ("realign that bai (%s). Hub phu dang DRAINING, "
                           "khong tu mo lai ghi." % realign.get("error"))
        return report
    try:
        import shutil as _shutil
        if LEADER_ROOT.exists():
            _shutil.rmtree(LEADER_ROOT)
            LEADER_ROOT.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    epoch2 = epoch + 1
    write_mode_state("STANDBY", epoch2, "standby_failback.py",
                     "failback xong: PC la ben ghi duy nhat", extra={
                         "base_seq": base_seq,
                         "pc_latest_seq": pc_latest})
    log_transition("DRAINING", "STANDBY", epoch2,
                   "failback xong: PC la ben ghi duy nhat")
    report["verdict"] = "VERIFIED"
    report["mode_after"] = "STANDBY"
    report["epoch_after"] = epoch2
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Failback ve PC (mac dinh dry-run)")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    live = bool(args.live and not args.dry_run)
    try:
        report = do_failback(live=live)
    except RuntimeError as exc:
        print(json.dumps({"verdict": "BLOCKED", "error": str(exc)},
                         ensure_ascii=False))
        return 1
    stamp = time.strftime("%Y%m%d-%H%M%S")
    atomic_write_json(RECEIPTS_DIR / ("failback-%s.json" % stamp), report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("verdict") in ("VERIFIED", "DRY-RUN") else 1


if __name__ == "__main__":
    raise SystemExit(main())
