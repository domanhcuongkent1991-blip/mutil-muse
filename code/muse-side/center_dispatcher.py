"""Center dispatcher phía Muse — SPEC-TRUNG-TAM TT10/TN2, doc 10 §6.3.

Chạy 1 chu kỳ (token-free, 10s): đọc việc local đã kéo về -> chỉ
nhận việc có ``assigned_to`` đúng ``account_id`` của mình -> claim
-> kiểm tra worker cap riêng việc trung tâm -> gọi worker việc.

Luật lệ (ghi rõ số nào là SUY LUẬN):

- Chỉ claim việc ``assigned_to`` = mình. Thấy việc của tài khoản
  khác (C5: thấy hết) thì CHỈ ĐỌC: không claim, không đánh thức
  worker, không ghi ledger cho việc đó.
- 1 lần đánh thức = 1 việc; tối đa 1 việc được đánh thức mỗi chu kỳ
  hook (SUY LUẬN — TN2).
- Worker cap RIÊNG việc trung tâm: tối đa 2 việc đang xử lý đồng
  thời/tài khoản (SUY LUẬN — TN2, per-account per-process; KHÔNG cap
  toàn hệ xuyên tài khoản — C-4). Vượt thì việc chờ, không bỏ việc.
- Worker việc KHÔNG nạp prompt bot, KHÔNG đọc trí nhớ bot (doc 10
  §6.1): worker chỉ nhận bản ghi việc + tin nhắn gắn ``task_id``.
  Nạp sai là lỗi (như quy tắc "1 lượt = 1 bot" của bot).
- Trạng thái cuối do hub báo qua feed: việc local đã
  ``da-xac-nhan`` -> ledger ``confirmed``; ``huy`` -> ``cancelled``
  (phía Muse không tự ghi ``confirmed`` — chỉ ghi lại trạng thái
  hub đã báo).
- Boot-scan: marker boot mới -> claim hết hạn (cả claim + heartbeat
  cũ quá 15 phút) thành ``unknown``, không chạy lại mù. Claim phong
  chat (khoa ``chat__...``) KHONG phai viec nen boot-scan BO QUA
  (v0.6.0, T3h).
- Thư độc: 1 việc worker lỗi giống nhau >=3 lần -> ``unknown`` +
  báo, không thử lại mãi (theo mẫu dispatcher bot, POISON=3).

(Fix gộp 21/11, PHUONG-AN-FIX-GOP-21-11.md §4.2 mục 1–3 — S1/S1c):
việc mà tài khoản đã báo xong (``account_id ∈ reported_by``) thì
KHÔNG còn là ứng viên "own", và claim đang giữ trên việc đó được
gỡ vô điều kiện trong bước đồng bộ (như ``_sync_terminal_states``);
``TERMINAL_STATUSES`` giữ nguyên (KHÔNG thêm ``da-bao-xong`` —
Q-FIX-01). Cap kẹt ≥3 chu kỳ liên tiếp (~55s) hoặc assignee chậm
>5 phút trên việc đang mở -> alert (file ``center/cap_alerts.jsonl``
+ DM kind="hoi" qua outbox trực tiếp, dedup 30 phút/đợt; hết kẹt
thì re-arm); trạng thái bền ``center/cap_stuck_state.json``.
Việc mẹ có việc con mới cập nhật trong 60 phút (hoặc báo cáo
bao-cao gắn việc mẹ trong 60 phút) được miễn cảnh báo chậm
(07/12/2026): assignee của việc mẹ báo tiến triển qua việc con,
không qua reported_by của việc mẹ.

Nhanh chat (v0.6.0, T3h — DESIGN §3.9, doc 10 §6.6): ``plan_chat_
for_account`` lap ke hoach tra loi tin ``hoi`` theo 10 dieu kien
W1–W10 (xem ``check_chat_wake``); toi da 1 phong/chu ky — phong co
tin cu nhat len dau. ``detect_stuck_chats`` + ``record_chat_stuck_
alerts`` san xuat dong "chat tac" (D4 — QUYET-DINH-QUA-DEM-20-11):
tin cho >3 phut HOAC >=3 tin/phong -> 1 dong muc "can xem" (ghi
dedup vao ``center/chat_stuck_alerts.jsonl``; hien thi tren tab
Canh bao thuoc T3i). Dispatcher CHI DOC file moc
``center_chat_state/<account_id>.json`` — KHONG BAO GIO tu ghi moc
(moc do worker chat ghi sau khi cau tra loi vao outbox — xem
``center_chat_brief.mark_chat_replied``).

Ngoai le duy nhat (v0.6.0, T3l — DESIGN §3.10): moi chu ky lap ke
hoach, dispatcher TINH LAI khoa ``discussion_rounds`` trong cung
file trang thai tu ``center_messages.jsonl``
(``center_discussion.refresh_discussion_rounds`` — idempotent, chi
ghi khi khac ban da luu, khong cham khoa ``rooms``). Vong thao luan
la bo dem suy ra tu tin nhan, khong phai moc "da tra loi" — tinh
lai khong danh dau tin nao la da tra loi, nen khong pha luat
"dispatcher khong tu ghi moc".

Hàm chạy 1 chu kỳ nhận thư mục gốc + các hàm tiêm vào (``deps``) để
test được không cần hook thật::

    deps = {
      "worker_fn": fn(account_id, task, ctx),
      "log_fn": ..., "alert_fn": ...,
      "boot_id_fn": fn() -> str|None,
      "running_counts_fn": fn(account_id) -> int,
      "worker_cap": 2,
    }

``task`` truyền cho worker là bản ghi việc (dict, như hub trả);
``ctx`` = {"root", "account_id", "task", "messages", "now"} —
``messages`` là các tin local gắn ``task_id`` này, theo seq tăng dần.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import accounting
import center_claims
import center_discussion
import center_ledger
import center_state_lock
from muse_common import (
    append_jsonl,
    atomic_write_json,
    ensure_dir,
    epoch_to_iso,
    iso_to_epoch,
    now_epoch,
    now_iso,
    read_json,
    read_jsonl,
)
from shared import ids

# --- Hằng số (ghi rõ nguồn) ---
WORKER_CAP_PER_ACCOUNT = 2  # tối đa 2 việc/tài khoản (SUY LUẬN — TN2)
# (S2 — thi diem tren muse-1992-a, Chu tich duyet 22/11/2026) Tach
# lan: worker CHAT co cap rieng, khong tranh cho voi worker VIEC.
# Tran tong worker trung tam/tai khoan = cap viec + cap chat = 3.
CHAT_WORKER_CAP = 1  # toi da 1 worker chat dong thoi/tai khoan (S2)
MAX_WAKES_PER_CYCLE = 1  # tối đa 1 việc/chu kỳ hook (SUY LUẬN — TN2)
LEADER_ACCOUNT_ID = "muse-chinh"  # truong nhom (chu nhan chot 28/11)


def _unique_wake_id(prefix, now):
    """Ma luot danh thuc duy nhat ke ca khi claim lai trong cung
    mot giay: mili-giay + pid + hau to ngau nhien."""
    return "%s-%d-%d-%s" % (
        prefix, int(now * 1000), os.getpid(), secrets.token_hex(4))


def _is_owner_task(record, account_id):
    sender = (record or {}).get("assigned_from")
    if sender == "owner":
        return True
    return account_id != LEADER_ACCOUNT_ID and sender == LEADER_ACCOUNT_ID


def sort_wake_candidates(candidates, wake_fail_counts, account_id):
    """Sap ung vien: viec chu nhan/truong nhom truoc, han gan truoc,
    it that bai truoc, cu nhat truoc (sua 28/11)."""
    def key(item):
        record = item.get("record") or {}
        priority = 0 if _is_owner_task(record, account_id) else 1
        due_raw = record.get("due_at")
        due_epoch = iso_to_epoch(due_raw) if isinstance(due_raw, str) else None
        due_key = (0, due_epoch) if due_epoch is not None else (1, 0)
        return (priority, due_key,
                wake_fail_counts.get(item["task_id"], 0),
                record.get("created_at") or "")

    return sorted(candidates, key=key)
POISON_MAX_FAILURES = 3  # worker lỗi giống nhau >=3 lần -> unknown
TERMINAL_STATUSES = ("da-xac-nhan", "huy", "da-xoa")


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, account_id, detail):
    print("ALERT kind=%s account=%s detail=%s"
          % (kind, account_id, detail), flush=True)


def _state_dir(root, name):
    return ensure_dir(Path(root) / "center_dispatcher_state" / name)


def _read_boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id", "r",
                   encoding="utf-8") as handle:
            value = handle.read().strip()
            return value or None
    except OSError:
        return None


# --- Đọc việc + tin local ---

def _assignee_list(value):
    """Chuan hoa assigned_to (chuoi v1 / danh sach v2) -> danh sach."""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [item for item in value
                if isinstance(item, str) and item]
    return []


def _reported_by_list(value):
    """Chuan hoa reported_by (danh sach cac tai khoan da bao xong)
    -> danh sach. Thieu/khong phai danh sach -> []."""
    if isinstance(value, list):
        return [item for item in value
                if isinstance(item, str) and item]
    return []


def read_local_tasks(root):
    """Đọc mọi việc local trong center_tasks/, sắp xếp theo
    (created_at, task_id) tăng dần. Trả về list dict::

        {"task_id", "seq", "record", "path"}
    """
    directory = Path(root) / "center_tasks"
    items = []
    if not directory.is_dir():
        return items
    for path in sorted(directory.glob("*.json")):
        data = read_json(path)
        if not isinstance(data, dict):
            continue
        record = data.get("record")
        if not isinstance(record, dict):
            continue
        task_id = record.get("task_id") or data.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            continue
        items.append({
            "path": path,
            "seq": data.get("seq"),
            "task_id": task_id,
            "record": record,
        })
    items.sort(key=lambda it: (
        str(it["record"].get("created_at") or ""), it["task_id"]))
    return items


def read_messages_for_task(root, task_id):
    """Tin local gắn 1 việc, theo seq tăng dần (chỉ metadata + bản
    ghi tin; caller — worker — mới đọc nội dung để làm việc)."""
    path = Path(root) / "center_messages.jsonl"
    entries, _skipped = read_jsonl(path)
    deleted_seqs = {
        (e.get("record") or {}).get("deleted_seq") for e in entries
        if isinstance(e, dict) and e.get("kind") == "message_deleted"}
    deleted_files = {
        (e.get("record") or {}).get("deleted_file_id") for e in entries
        if isinstance(e, dict) and e.get("kind") == "file_deleted"}
    out = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("kind") in (
                "message_deleted", "file_deleted"):
            continue
        if isinstance(entry, dict) and entry.get("seq") in deleted_seqs:
            continue
        if not isinstance(entry, dict):
            continue
        record = entry.get("record")
        if not isinstance(record, dict):
            continue
        if record.get("task_id") != task_id:
            continue
        out.append(entry)
    out.sort(key=lambda e: (
        e.get("seq") if isinstance(e.get("seq"), int) else 0))
    return out


# --- Đồng bộ trạng thái cuối từ hub ---

def _sync_terminal_states(root, account_id, tasks, log_fn):
    """Việc local đã ở trạng thái cuối theo hub -> ghi ledger
    confirmed/cancelled (chỉ ghi lại trạng thái hub đã báo) + bỏ
    giữ claim nếu còn. Trả về số việc đã đồng bộ."""
    synced = 0
    for item in tasks:
        record = item["record"]
        if account_id not in _assignee_list(record.get("assigned_to")):
            continue
        status = record.get("status")
        if status == "da-xac-nhan":
            stage = "confirmed"
        elif status in ("huy", "da-xoa"):
            stage = "cancelled"
        else:
            continue
        if center_ledger.record_once(
                root, account_id, item["task_id"], stage,
                detail={"status": status}):
            synced += 1
        center_claims.release(root, account_id, item["task_id"])
    if synced:
        log_fn("center_dispatcher account=%s: dong bo %d viec ve "
               "trang thai cuoi" % (account_id, synced))
    return synced


def _sync_reported_done(root, account_id, tasks, log_fn):
    """(Fix gộp 21/11, §4.2 mục 2 — S1-A) Việc mà tài khoản đã báo
    xong (``account_id ∈ reported_by``) -> gỡ claim đang giữ trên
    việc đó, VÔ ĐIỀU KIỆN (không kiểm tiền tố holder — tiền lệ
    ``_sync_terminal_states`` gỡ vô điều kiện; holder không phân
    biệt được claim dispatcher với claim worker vì worker kế thừa
    holder không đổi; an toàn vì claim đó, theo định nghĩa, thuộc
    về worker của chính tài khoản đã báo xong). Trả về số claim đã
    gỡ. Không ghi ledger (trạng thái hub ``da-bao-xong`` chưa phải
    trạng thái cuối toàn cục — Q-FIX-01, TERMINAL_STATUSES giữ
    nguyên)."""
    released = 0
    for item in tasks:
        record = item["record"]
        if account_id not in _assignee_list(record.get("assigned_to")):
            continue
        if account_id not in _reported_by_list(record.get("reported_by")):
            continue
        if center_claims.release(root, account_id, item["task_id"]):
            released += 1
    if released:
        log_fn("center_dispatcher account=%s: go %d claim tren viec "
               "tai khoan da bao xong" % (account_id, released))
    return released


# --- Boot-scan ---

def _boot_scan(root, account_id, now, log_fn, alert_fn):
    """Quét sau thay máy: claim hết hạn -> unknown (không chạy lại mù)."""
    unknown_keys = []
    for info in center_claims.list_claims(
            root, account_id=account_id, now=now):
        if not info["expired"]:
            continue
        task_id = info["task_id"]
        if info.get("reserved_expired"):
            # (Cai tien 28/11) Giu cho chua ack: worker chua tung
            # bat dau nen chi giai phong, khong ghi unknown (viec
            # se duoc danh thuc lai binh thuong).
            center_claims.release(root, account_id, task_id)
            continue
        if center_claims.is_chat_room_claim(task_id):
            # Claim phong chat (T3h) khong phai viec: het han thi tu
            # het hieu luc, khong ghi ledger "unknown" cho khoa
            # "chat__..." (chi bo giu de chu ky sau dung lai duoc).
            center_claims.release(root, account_id, task_id)
            continue
        center_ledger.record(
            root, account_id, task_id, "unknown",
            detail={"reason": "boot_scan_stale_claim"},
        )
        center_claims.release(root, account_id, task_id)
        unknown_keys.append(task_id)
    if unknown_keys:
        alert_fn("center_boot_scan_unknown", account_id,
                 {"count": len(unknown_keys)})
        log_fn("center_dispatcher account=%s: boot-scan danh dau %d "
               "viec unknown" % (account_id, len(unknown_keys)))
    return unknown_keys


def _check_boot(root, account_id, deps, now, log_fn, alert_fn):
    boot_id_fn = deps.get("boot_id_fn") or _read_boot_id
    try:
        boot_id = boot_id_fn()
    except Exception:  # noqa: BLE001 - không đọc được boot_id thì bỏ qua
        boot_id = None
    if not boot_id:
        return []
    marker_path = ensure_dir(
        Path(root) / "center_dispatcher_state") / "boot_marker.json"
    marker = read_json(marker_path)
    if isinstance(marker, dict) and marker.get("boot_id") == boot_id:
        return []
    is_first = not isinstance(marker, dict)
    atomic_write_json(marker_path, {"boot_id": boot_id, "at": now_iso()})
    # (05/12) Nhip tim ben: ghi boot moi + khoang trong ke tu
    # plan_done cuoi cua boot truoc; khoang trong vuot nguong thi
    # canh bao qua duong chung (ton trong muc canh bao + cooldown).
    try:
        import center_heartbeat
        transition = center_heartbeat.record_boot(
            root, account_id, boot_id, now=now)
        gap = (transition or {}).get("gap_seconds")
        if gap is not None and gap > center_heartbeat.STALE_AFTER_SECONDS:
            _fire_alert(
                root, account_id, "heartbeat_gap",
                "heartbeat-gap:%s:%s" % (account_id, boot_id),
                "Cảnh báo: hệ thống vừa khởi động lại sau khoảng "
                "trống vận hành %d giây (plan_done cuối của lần "
                "khởi động trước: %s)."
                % (int(gap), epoch_to_iso(
                    transition.get("previous_boot_last_plan_done_at"))),
                detail={"gap_seconds": int(gap), "boot_id": boot_id})
    except Exception:  # noqa: BLE001 - nhip tim la phu, chu ky la chinh
        pass
    if is_first:
        return []
    log_fn("center_dispatcher: phat hien boot moi, chay boot-scan")
    return _boot_scan(root, account_id, now, log_fn, alert_fn)


# --- Đếm lỗi worker (thư độc) ---

def _fail_counts_path(root, account_id):
    ids.validate_bot_id(account_id)
    return ensure_dir(
        Path(root) / "center_dispatcher_state" / "fail_counts"
    ) / ("%s.json" % account_id)


def _bump_failure(root, account_id, task_id):
    path = _fail_counts_path(root, account_id)
    data = read_json(path)
    if not isinstance(data, dict):
        data = {}
    entry = data.get(task_id)
    count = (int(entry.get("count") or 0) + 1) if isinstance(entry, dict) else 1
    data[task_id] = {"count": count, "last_at": now_iso()}
    atomic_write_json(path, data)
    return count


def _clear_failure(root, account_id, task_id):
    path = _fail_counts_path(root, account_id)
    data = read_json(path)
    if isinstance(data, dict) and task_id in data:
        del data[task_id]
        atomic_write_json(path, data)


# --- Danh thuc khong ack + tam lui viec (cai tien 28/11) -----------
# Claim "reserved" qua han cho ack (worker khong xac nhan bat dau)
# bi giai phong trong buoc don truoc khi tinh cap; moi lan nhu vay
# ghi 1 "wake_no_ack" cho viec. Sau WAKE_NO_ACK_MAX lan lien tiep,
# viec tam lui DEFER_SECONDS de viec khac di tiep (khong doi trang
# thai tren hub, khong unknown). Worker ack thanh cong (claim
# running hoac viec da qua trang thai Moi) thi xoa bo dem.
WAKE_NO_ACK_MAX = 3
WAKE_DEFER_SECONDS = 900  # tam lui 15 phut sau 3 lan khong ack


def _wake_state_path(root, account_id):
    ids.validate_bot_id(account_id)
    return ensure_dir(
        Path(root) / "center_dispatcher_state" / "wake_no_ack"
    ) / ("%s.json" % account_id)


def _load_wake_state(root, account_id):
    data = read_json(_wake_state_path(root, account_id))
    return data if isinstance(data, dict) else {}


def _save_wake_state(root, account_id, state):
    atomic_write_json(_wake_state_path(root, account_id), state)


def _wakes_in_window(info, now, window=900):
    attempts = info.get("wake_attempts") if isinstance(info, dict) else None
    if not isinstance(attempts, list):
        emitted = info.get("wake_emitted_at") if isinstance(info, dict) else None
        attempts = [emitted] if isinstance(emitted, (int, float)) else []
    return [t for t in attempts
            if isinstance(t, (int, float)) and now - t <= window]


def _sweep_progress_expired(root, account_id, now, log_fn, alert_fn):
    """Claim running khong doi tien do qua han: giai phong suat,
    viec ghi unknown + canh bao; phong chat chi giai phong."""
    released = 0
    for info in center_claims.list_claims(root, account_id=account_id, now=now):
        if not info.get("progress_expired"):
            continue
        task_id = info["task_id"]
        center_claims.release(root, account_id, task_id)
        released += 1
        if center_claims.is_chat_room_claim(task_id):
            continue
        center_ledger.record(root, account_id, task_id, "unknown",
                             detail={"reason": "progress_lease_expired"})
        alert_fn("center_progress_expired", account_id,
                 {"task_id": task_id})
        log_fn("center_dispatcher account=%s viec=%s: het han tien "
               "do, da giai phong suat" % (account_id, task_id))
    return released


def _sweep_reserved_claims(root, account_id, tasks, now, log_fn):
    """Don claim reserved cua VIEC theo wake da phat that (sua 28/11).

    Chi dem wake_no_ack khi wake da phat du 3 lan trong 900s ma
    van chua ack; chua du thi giu claim de re-wake cung wake_id.
    Viec chu nhan/truong nhom mien tam lui. Tra ve
    (so claim da giai phong, tap task_id dang tam lui, fail_counts)."""
    state = _load_wake_state(root, account_id)
    record_by_task = {}
    for item in tasks:
        record_by_task[item.get("task_id")] = item.get("record") or {}
    released = 0
    changed = False
    for info in center_claims.list_claims(root, account_id=account_id, now=now):
        task_id = info["task_id"]
        if center_claims.is_chat_room_claim(task_id):
            # Claim chat do plan_chat_for_account quan ly tran
            # rewake/tam lui rieng; sweep viec khong duoc go claim
            # phong chu nhan dang gian nhip rewake.
            continue
        if info.get("phase") == center_claims.PHASE_RUNNING:
            if task_id in state:
                del state[task_id]
                changed = True
            continue
        if not info.get("reserved_expired"):
            continue
        record = record_by_task.get(task_id) or {}
        if record.get("status") not in (None, "moi"):
            center_claims.release(root, account_id, task_id)
            if task_id in state:
                del state[task_id]
                changed = True
            continue
        wakes = _wakes_in_window(info, now)
        if len(wakes) < WAKE_NO_ACK_MAX:
            # Wake chua phat du 3 lan (hoac chua phat): giu claim,
            # chu ky sau re-wake cung wake_id; khong dem oan.
            continue
        center_claims.release(root, account_id, task_id)
        released += 1
        # (Sua 28/11) Dem theo so wake DA PHAT trong cua so: du 3
        # wake khong ack thi tam lui ngay lan giai phong nay.
        entry = state.get(task_id)
        prev = int(entry.get("count") or 0) if isinstance(entry, dict) else 0
        count = max(prev, len(wakes))
        entry = {"count": count, "last_at": now,
                 "classification": "no_session",
                 "wake_id": info.get("wake_id")}
        if count >= WAKE_NO_ACK_MAX and not _is_owner_task(record, account_id):
            entry["deferred_until"] = now + WAKE_DEFER_SECONDS
        state[task_id] = entry
        changed = True
        log_fn("center_dispatcher account=%s viec=%s: danh thuc "
               "khong ack lan %d (no_session), da giai phong giu cho"
               % (account_id, task_id, count))
        # (Sua 02/12) Việc trưởng nhóm/chủ nhân được miễn tạm lui
        # nhưng không được im lặng quay vòng đánh thức vô hạn khi
        # làn worker chết: đủ số lần không ack thì phát cảnh báo
        # để lộ điểm chết (sự cố t-e98484568257: 161 lượt wake
        # pending, không worker nào chạy).
        if count >= WAKE_NO_ACK_MAX:
            _fire_alert(
                root, account_id, "wake_no_ack",
                "wake_no_ack|%s|%s" % (account_id, task_id),
                "Cảnh báo việc không có worker nhận: việc %s của "
                "tài khoản %s đã được đánh thức %d lần mà không "
                "worker nào xác nhận bắt đầu. Kiểm tra làn đánh "
                "thức việc (hook multibot-incoming) và phiên trực "
                "của tài khoản." % (task_id, account_id, count),
                detail={"task_id": task_id, "wake_no_ack_count": count,
                        "classification": "no_session"},
                fingerprint="wake_no_ack|%s|%d" % (
                    task_id, WAKE_NO_ACK_MAX))
    deferred = set()
    fail_counts = {}
    for task_id, entry in list(state.items()):
        if not isinstance(entry, dict):
            continue
        fail_counts[task_id] = int(entry.get("count") or 0)
        until = entry.get("deferred_until")
        record = record_by_task.get(task_id) or {}
        if isinstance(until, (int, float)) and until > now \
                and not _is_owner_task(record, account_id):
            deferred.add(task_id)
        elif record.get("status") not in (None, "moi"):
            del state[task_id]
            fail_counts.pop(task_id, None)
            changed = True
    if changed:
        _save_wake_state(root, account_id, state)
    return released, deferred, fail_counts


# --- Nhanh chat (v0.6.0, T3h — DESIGN §3.9, doc 10 §6.6) -----------

CHAT_STATE_DIRNAME = "center_chat_state"
CHAT_STUCK_WAIT_SECONDS = 180  # D4: tin cho >3 phut
CHAT_STUCK_MIN_COUNT = 3  # D4: >=3 tin/phong
CHAT_STUCK_LEVEL = "cần xem"  # D4: muc "can xem" trong tab Canh bao
CHAT_STUCK_CLAIM_GRACE_SECONDS = 60  # G-H5: claim phong moi hon
# thi coi nhu vua lap ke hoach trong chu ky nay (worker chua kip
# chay) — van bao tac; claim da giu qua grace thi coi nhu worker
# dang lam (vd doc file lau) — khong bao tac oan.
DISCUSSION_ROUND_LIMIT = 5  # W7: vong thao luan cham 5 luot thi dung


def chat_state_path(root, account_id):
    ids.validate_bot_id(account_id)
    return Path(root) / CHAT_STATE_DIRNAME / ("%s.json" % account_id)


def read_chat_state(root, account_id):
    """Doc file moc da tra loi theo phong (CHI DOC — dispatcher
    khong bao gio tu ghi moc, khong tao thu muc; GC-13). File
    thieu/hong -> {"rooms": {}, "discussion_rounds": {}}."""
    data = read_json(chat_state_path(root, account_id))
    if not isinstance(data, dict):
        return {"rooms": {}, "discussion_rounds": {}}
    rooms = data.get("rooms")
    rounds = data.get("discussion_rounds")
    return {
        "rooms": rooms if isinstance(rooms, dict) else {},
        "discussion_rounds": rounds if isinstance(rounds, dict) else {},
    }


def replied_up_to_seq(state, room):
    """Moc da tra loi cua 1 phong (mac dinh 0). Tin co seq <= moc
    thi coi la da tra loi (W2)."""
    rooms = state.get("rooms") or {}
    entry = rooms.get(room)
    if isinstance(entry, dict):
        value = entry.get("replied_up_to_seq")
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return 0


def handled_seqs(state, room):
    """Seq da xu ly xong bang duong khac (viec/bao cao) ma moc
    replied_up_to_seq khong dong duoc. Cau hinh rieng tung tai
    khoan ghi danh sach nay trong rooms.<room>.handled_seqs."""
    rooms = state.get("rooms") or {}
    entry = rooms.get(room)
    if not isinstance(entry, dict):
        return set()
    values = entry.get("handled_seqs")
    if not isinstance(values, list):
        return set()
    return {
        value for value in values
        if isinstance(value, int) and not isinstance(value, bool)
    }


def _is_loop_rereply(record):
    """Tin bao lai cua vong danh thuc cu: khong danh thuc lai."""
    body = record.get("body")
    if not isinstance(body, str):
        return False
    text = body.lower()
    markers = (
        "trả lời lại seq", "tra loi lai seq",
        "báo lại ở seq", "bao lai o seq",
        "đã nhận báo lại", "da nhan bao lai",
        "đã ghi nhận báo lại", "da ghi nhan bao lai",
        "đã ghi nhận seq", "da ghi nhan seq",
    )
    if any(marker in text for marker in markers):
        return True
    return (
        ("không có bằng chứng mới" in text
         or "khong co bang chung moi" in text)
        and ("báo lại" in text or "bao lai" in text)
    )


def _task_handled_evidence(root, account_id, messages):
    """Seq da xu ly qua lan viec, kem ma viec lam bang chung."""
    by_msg_id = {
        entry.get("msg_id"): entry for entry in messages
        if isinstance(entry.get("msg_id"), str)
    }
    by_task = {}
    for entry in messages:
        task_id = (entry.get("record") or {}).get("task_id")
        if isinstance(task_id, str) and task_id:
            by_task.setdefault(task_id, []).append(entry)
    evidence = {}
    for item in read_local_tasks(root):
        record = item["record"]
        task_id = item["task_id"]
        reported = account_id in _reported_by_list(
            record.get("reported_by"))
        terminal = record.get("status") in TERMINAL_STATUSES
        assigned = account_id in _assignee_list(
            record.get("assigned_to"))
        if not reported and not (terminal and assigned):
            continue
        seqs = []
        if isinstance(item.get("seq"), int):
            seqs.append(item["seq"])
        source = by_msg_id.get(record.get("source_msg_id"))
        if source is not None:
            seqs.append(source["seq"])
        seqs.extend(entry["seq"] for entry in by_task.get(task_id, []))
        for seq in seqs:
            entry = next(
                (e for e in messages if e["seq"] == seq), None)
            room = ((entry or {}).get("record") or {}).get("room") \
                or "chung"
            evidence.setdefault(room, {})[int(seq)] = task_id
    return evidence


def _record_task_handled_seqs(root, account_id, evidence):
    """Ghi handled_seqs tu lan viec, giu nguyen moc da tra loi."""
    if not evidence:
        return
    with center_state_lock.chat_state_lock(root, account_id):
        state = read_chat_state(root, account_id)
        rooms = dict(state.get("rooms") or {})
        changed = False
        for room, seq_map in evidence.items():
            entry = dict(rooms.get(room) or {})
            handled = handled_seqs(state, room) | set(seq_map)
            old_evidence = entry.get("handled_evidence")
            merged_evidence = dict(old_evidence) \
                if isinstance(old_evidence, dict) else {}
            for seq, task_id in seq_map.items():
                merged_evidence[str(seq)] = task_id
            if sorted(handled) != entry.get("handled_seqs") \
                    or merged_evidence != old_evidence:
                entry["handled_seqs"] = sorted(handled)
                entry["handled_evidence"] = merged_evidence
                rooms[room] = entry
                changed = True
        if changed:
            ensure_dir(Path(root) / CHAT_STATE_DIRNAME)
            atomic_write_json(
                chat_state_path(root, account_id),
                {
                    "account_id": account_id,
                    "rooms": rooms,
                    "discussion_rounds":
                        state.get("discussion_rounds") or {},
                },
            )


def read_local_messages(root):
    """Moi tin local trong center_messages.jsonl, theo seq tang dan.
    Tra ve list {"seq", "at", "msg_id", "record"} (chi entry hop le)."""
    path = Path(root) / "center_messages.jsonl"
    entries, _skipped = read_jsonl(path)
    deleted_seqs = {
        (e.get("record") or {}).get("deleted_seq") for e in entries
        if isinstance(e, dict) and e.get("kind") == "message_deleted"}
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") in ("message_deleted", "file_deleted"):
            continue
        if entry.get("seq") in deleted_seqs:
            continue
        record = entry.get("record")
        if not isinstance(record, dict):
            continue
        seq = entry.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            continue
        out.append({"seq": seq, "at": entry.get("at"),
                    "msg_id": entry.get("msg_id"), "record": record})
    out.sort(key=lambda e: e["seq"])
    return out


def read_task_source_msg_ids(root):
    """Tap msg_id da sinh viec (W6) — lay tu source_msg_id cua moi
    viec local."""
    out = set()
    for item in read_local_tasks(root):
        value = item["record"].get("source_msg_id")
        if isinstance(value, str) and value:
            out.add(value)
    return out


def _as_account_list(value):
    """Chuan hoa to_account/mentions (chuoi v3 / danh sach v4) -> list."""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [item for item in value
                if isinstance(item, str) and item]
    return []


def _is_discussion_message(record, account_id):
    """Tin thao luan (T3l — DESIGN §3.10): tai khoan khac gui, ghi ro
    to_account chua minh. Tin cua chu nhan (from_account="owner")
    khong phai tin thao luan."""
    sender = record.get("from_account")
    if not isinstance(sender, str) or sender in (account_id, "owner"):
        return False
    return account_id in _as_account_list(record.get("to_account"))


def _discussion_round_blocked(rounds, room, record):
    """W7 (T3l — D9, Q-V060-31 ĐÃ CHỐT): vòng của CHÍNH tin này đã
    đóng ở 5 lượt thì chặn. Chỉ xét vòng mà tin thuộc về (khóa theo
    (phòng, người mở vòng, tập người tham gia)); vòng khác trong
    cùng phòng — dù đã đóng — không chặn tin này. Tin chưa thuộc
    vòng nào (vòng mới, lượt 1) thì không chặn."""
    if not isinstance(rounds, dict) or not rounds:
        return False
    sender = record.get("from_account")
    to_accounts = _as_account_list(record.get("to_account"))
    if not isinstance(sender, str) or not sender or not to_accounts:
        return False
    if not center_discussion.is_round_closed_for_message(
            rounds, room, sender, to_accounts):
        return False
    if len(to_accounts) == 1:
        # Sua 28/11: tin truc tiep 1-1 khong bi vong NHOM da dong
        # chan; vong dung cap doi (2 nguoi) thi van chan nhu cu.
        found = center_discussion.round_for_message(
            rounds, room, sender, to_accounts)
        if found is not None:
            parsed = center_discussion.parse_discussion_key(found[0])
            if parsed is not None and len(parsed[2]) > 2:
                return False
    return True


def check_chat_wake(record, seq, account_id, ctx):
    """Kiem tra W1–W7 + W10 cho 1 tin. W8 (claim phong) + W9 (cap
    worker) KHONG kiem o day — 2 dieu kien nay phu thuoc phong/tai
    khoan, kiem o tang chon phong (plan_chat_for_account).

    ctx = {"replied_up_to_seq": int, "source_msg_ids": set,
           "discussion_rounds": dict, "participating": bool,
           "discussion_enabled": bool}
    Tra ve list cac ma W khong dat (rong = dat het).

    - W4: phong rieng cua minh (room == "dm:<minh>") thi dat; khung
      chung thi phai tag ro minh — tag = to_account chua minh, HOAC
      @mention trong body chua minh NHUNG CHI khi tin do chu nhan
      gui (from_account == "owner") VA to_account rong/khong co
      (D16, AUDIT-V060-LAN2): tin cua chu nhan qua UI mang
      to_account=None nen chi co mentions moi goi duoc ten — xem
      ui_app._handle_center_message; chu nhan da ghi ro to_account
      thi chi nguoi trong to_account duoc wake (quyet §5b, y do D8).
      Tin tu tai khoan Muse thi CHI to_account moi tinh (NS-H1,
      AUDIT-V060: mentions cua tai khoan khac khong duoc danh thuc
      them tai khoan bi @).
    - W5 (D3 — QUYET-DINH-QUA-DEM-20-11): tin hub tu sinh nhan bang
      truong record["source"] == "hub"; THIEU truong source = KHONG
      phai tin hub.
    - W7/W10 (thao luan): chi ap cho tin thao luan (xem
      _is_discussion_message); tin thuong luon dat 2 dieu kien nay.
    """
    failed = []
    if record.get("kind") != "hoi":
        failed.append("W1")
    if not (isinstance(seq, int) and not isinstance(seq, bool)
            and seq > int(ctx.get("replied_up_to_seq") or 0)):
        failed.append("W2")
    if record.get("from_account") == account_id:
        failed.append("W3")
    if seq in (ctx.get("handled_seqs") or set()) \
            or _is_loop_rereply(record):
        failed.append("W11")
    room = record.get("room")
    if room == "dm:%s" % account_id:
        pass
    elif room in (None, "chung"):
        # NS-H1 + D16: mentions chi tinh khi tin do chu nhan gui
        # (from_account == "owner") VA to_account rong/khong co;
        # chu nhan da ghi ro to_account thi chi nguoi trong do duoc
        # wake (quyet §5b, y do D8). Tin tu tai khoan Muse thi chi
        # to_account moi tinh — tranh 1 tin danh thuc them tai khoan
        # chi bi @ trong body.
        tagged = account_id in _as_account_list(
            record.get("to_account"))
        if (not tagged
                and not _as_account_list(record.get("to_account"))):
            # Sua 28/11 (chu nhan duyet): tin khong ghi to_account
            # ma nhac ten dich danh trong mentions thi danh thuc,
            # ke ca tin tu tai khoan Muse — bao cao chi @ten ma
            # khong ghi nguoi nhan tung bi bo sot ca hai chieu.
            # Tin da ghi to_account thi chi nguoi trong do duoc
            # wake (giu nguyen chong nhieu NS-H1 o truong hop nay).
            tagged = account_id in _as_account_list(
                record.get("mentions"))
        if not tagged:
            failed.append("W4")
    else:
        failed.append("W4")
    if record.get("source") == "hub":
        failed.append("W5")
    msg_id = record.get("msg_id")
    if isinstance(msg_id, str) and msg_id \
            and msg_id in (ctx.get("source_msg_ids") or set()):
        failed.append("W6")
    is_discussion = _is_discussion_message(record, account_id)
    if is_discussion and _discussion_round_blocked(
            ctx.get("discussion_rounds") or {}, room, record):
        failed.append("W7")
    if not ctx.get("participating", True):
        failed.append("W10")
    elif is_discussion and not ctx.get("discussion_enabled", True):
        failed.append("W10")
    return failed


def _wake_eligible_by_room(root, account_id, deps, now):
    """Tin du dieu kien wake (W1–W7 + W10), gom theo phong.
    Tra ve {room: [entry, ...]} (moi list theo seq tang dan).

    T3l: tinh lai vong thao luan tu tin nhan truoc khi xet W7
    (``center_discussion.refresh_discussion_rounds`` — idempotent;
    chi ghi khoa ``discussion_rounds``, khong cham moc ``rooms``).
    Tin nhieu nguoi nhan (``to_account`` 2+ tai khoan) thi moi tai
    khoan duoc tag deu thay tin nay trong ke hoach cua rieng minh
    (moi tai khoan 1 plan rieng, chung 1 bo dem — 1 tin = 1 luot)."""
    state = read_chat_state(root, account_id)
    refreshed = center_discussion.refresh_discussion_rounds(
        root, account_id)
    state = {"rooms": state.get("rooms") or {},
             "discussion_rounds": refreshed}
    source_ids = read_task_source_msg_ids(root)
    participating_fn = (deps or {}).get("participating_fn")
    discussion_fn = (deps or {}).get("discussion_enabled_fn")
    participating = True if participating_fn is None \
        else bool(participating_fn(account_id))
    discussion_enabled = True if discussion_fn is None \
        else bool(discussion_fn(account_id))
    messages = read_local_messages(root)
    evidence = _task_handled_evidence(root, account_id, messages)
    _record_task_handled_seqs(root, account_id, evidence)
    by_room = {}
    for entry in messages:
        record = entry["record"]
        room = record.get("room") or "chung"
        if not isinstance(room, str):
            continue
        ctx = {
            "replied_up_to_seq": replied_up_to_seq(state, room),
            "handled_seqs": handled_seqs(state, room)
            | set((evidence.get(room) or {}).keys()),
            "source_msg_ids": source_ids,
            "discussion_rounds": state.get("discussion_rounds") or {},
            "participating": participating,
            "discussion_enabled": discussion_enabled,
        }
        if check_chat_wake(record, entry["seq"], account_id, ctx):
            continue
        by_room.setdefault(room, []).append(entry)
    return by_room


BLOCKED_RECEIPT_TEXT = "Đã nhận tin của anh, em đang kiểm tra và sẽ trả lời tiếp."
BLOCKED_AFTER_SECONDS = 120
PARK_SECONDS = 900
# Tran rewake chat (02/12): sau WAKE_NO_ACK_MAX lan phat wake khong
# ack, phong thao luan tam lui PARK_SECONDS nhu duong viec; phong
# chu nhan khong tam lui han ma chi rewake moi 900 giay kem canh bao.
CHAT_OWNER_REWAKE_INTERVAL_SECONDS = 900


def _chat_parked_path(root, account_id):
    ids.validate_bot_id(account_id)
    return ensure_dir(Path(root) / "center_dispatcher_state" / "chat_parked") / ("%s.json" % account_id)


def _load_chat_parked(root, account_id):
    data = read_json(_chat_parked_path(root, account_id))
    return data if isinstance(data, dict) else {}


def _park_chat(root, account_id, room, seqs, reason, now):
    parked = _load_chat_parked(root, account_id)
    seq_set = {seq for seq in seqs
               if isinstance(seq, int) and not isinstance(seq, bool)}
    until = now + PARK_SECONDS
    existing = parked.get(room)
    if isinstance(existing, dict) \
            and isinstance(existing.get("until"), (int, float)) \
            and existing["until"] > now:
        existing_seqs = existing.get("seqs")
        if isinstance(existing_seqs, list):
            seq_set.update(
                seq for seq in existing_seqs
                if isinstance(seq, int) and not isinstance(seq, bool))
        until = max(until, existing["until"])
    parked[room] = {"seqs": sorted(seq_set),
                    "reason": str(reason)[:200],
                    "at": now, "until": until}
    atomic_write_json(_chat_parked_path(root, account_id), parked)


def _parked_seqs(root, account_id, room, now):
    entry = _load_chat_parked(root, account_id).get(room)
    if isinstance(entry, dict) and isinstance(entry.get("until"), (int, float)) \
            and entry["until"] > now:
        seqs = entry.get("seqs")
        return set(seqs) if isinstance(seqs, list) else set()
    return set()


def _chat_wake_attempts(info):
    """(so lan wake da phat, moc phat gan nhat) cua 1 claim chat."""
    attempts = []
    raw_attempts = info.get("wake_attempts") if isinstance(info, dict) else None
    if isinstance(raw_attempts, list):
        attempts = [value for value in raw_attempts
                    if isinstance(value, (int, float))
                    and not isinstance(value, bool)]
    emitted = info.get("wake_emitted_at") if isinstance(info, dict) else None
    if not isinstance(emitted, (int, float)) or isinstance(emitted, bool):
        emitted = None
    if attempts:
        return len(attempts), max(attempts)
    if emitted is not None:
        return 1, emitted
    return 0, None


def _chat_cap_blocked(root, account_id, now, total_cap,
                      exclude_task_id=None):
    """Kiem tra cap lan chat. ``exclude_task_id`` bo qua chinh claim
    dang rewake: claim do da giu cho tu truoc, cap chi chan khi mot
    worker khac da chiem het suat chat/tong."""
    total_running = center_claims.count_running(
        root, account_id, now=now, exclude_task_id=exclude_task_id)
    _task_running, chat_running = center_claims.count_running_by_kind(
        root, account_id, now=now, exclude_task_id=exclude_task_id)
    blocked = chat_running >= CHAT_WORKER_CAP or total_running >= total_cap
    return blocked, chat_running, total_running


def _log_chat_cap_blocked(log_fn, account_id, chat_running,
                          total_running, total_cap):
    log_fn("center_dispatcher account=%s: worker cap lan chat "
           "(chat dang chay=%d, cap chat=%d, tong dang chay=%d, "
           "tran tong=%d), chat cho"
           % (account_id, chat_running, CHAT_WORKER_CAP,
              total_running, total_cap))


def _blocked_digest(seqs):
    clean = sorted(seq for seq in seqs
                   if isinstance(seq, int) and not isinstance(seq, bool))
    return hashlib.sha256(
        ",".join(str(seq) for seq in clean).encode()).hexdigest()[:16]


def _blocked_state_key(account_id, room, digest):
    return "%s|%s|%s" % (account_id, room, digest)


def _blocked_dedup_key(account_id, room, digest):
    return "blocked|%s|%s|%s" % (account_id, room, digest)


def _blocked_bucket(count, age_seconds):
    if count >= 10:
        bucket = 10
    elif count >= 5:
        bucket = 5
    elif count >= 3:
        bucket = 3
    else:
        bucket = 1
    if age_seconds > 3600:
        bucket = max(bucket, 3)
    return bucket


def _blocked_state(root):
    state = _load_cap_state(root)
    blocked = state.get("blocked")
    return blocked if isinstance(blocked, dict) else {}


def _save_blocked_state(root, blocked):
    state = _load_cap_state(root)
    state["blocked"] = blocked
    _save_cap_state(root, state)


def _rearm_blocked(root, account_id, room, digest):
    blocked = _blocked_state(root)
    key = _blocked_state_key(account_id, room, digest)
    if key in blocked:
        del blocked[key]
        _save_blocked_state(root, blocked)
    _clear_alert_dedup(root, "cap_stuck",
                       _blocked_dedup_key(account_id, room, digest))
    # Khóa dedup cũ theo phòng (trước bản sửa fingerprint) cũng
    # phải được gỡ để đợt blocked mới không bị entry cũ chặn.
    _clear_alert_dedup(root, "cap_stuck",
                       "blocked|%s|%s" % (account_id, room))


def _rearm_replied_blocked(root, account_id):
    blocked = _blocked_state(root)
    if not blocked:
        return
    chat_state = read_chat_state(root, account_id)
    for key, entry in list(blocked.items()):
        if not isinstance(entry, dict):
            continue
        room = entry.get("room")
        digest = entry.get("digest")
        seqs = entry.get("seqs")
        if not isinstance(room, str) or not isinstance(digest, str) \
                or not isinstance(seqs, list) or not seqs:
            continue
        clean = [seq for seq in seqs
                 if isinstance(seq, int) and not isinstance(seq, bool)]
        if not clean:
            continue
        if replied_up_to_seq(chat_state, room) >= max(clean) \
                or set(clean).issubset(handled_seqs(chat_state, room)):
            _rearm_blocked(root, account_id, room, digest)


def _note_blocked(root, account_id, room, seqs, now):
    clean = sorted(seq for seq in seqs
                   if isinstance(seq, int) and not isinstance(seq, bool))
    digest = _blocked_digest(clean)
    blocked = _blocked_state(root)
    key = _blocked_state_key(account_id, room, digest)
    entry = blocked.get(key)
    count = 1
    first_seen = now
    if isinstance(entry, dict):
        old_count = entry.get("count")
        if isinstance(old_count, int) and not isinstance(old_count, bool):
            count = old_count + 1
        old_first = entry.get("first_seen")
        if isinstance(old_first, (int, float)) \
                and not isinstance(old_first, bool):
            first_seen = old_first
    age = max(0.0, now - first_seen)
    entry = {
        "room": room, "digest": digest, "seqs": clean,
        "count": count, "first_seen": first_seen, "last_seen": now,
        "age_seconds": int(age),
        "bucket": _blocked_bucket(count, age),
    }
    blocked[key] = entry
    _save_blocked_state(root, blocked)
    return entry


def _alert_chat_rewake_no_ack(root, account_id, room, seqs, info,
                              attempts):
    seq_key = ",".join(str(seq) for seq in seqs)
    return _fire_alert(
        root, account_id, "cap_stuck",
        "chat_rewake|%s|%s" % (account_id, room),
        "Cảnh báo: phòng %s của tài khoản %s đã được đánh thức %d "
        "lần nhưng worker chưa xác nhận bắt đầu; hệ thống sẽ đánh "
        "thức lại chậm hơn." % (room, account_id, attempts),
        detail={"room": room, "seqs": list(seqs),
                "wake_attempts": attempts,
                "wake_id": info.get("wake_id")},
        fingerprint="chat-rewake|%s|%s|%s" % (account_id, room, seq_key))


def _sweep_blocked_chats(root, account_id, now, log_fn):
    """Worker chat da ack nhung khong tien trien (brief bi chan):
    gui bien nhan co dinh 1 lan/tap seq, park seq kem ly do, ghi
    alert theo bucket so lan blocked lien tiep cua cung tap seq.
    Seq da tra loi xong thi re-arm trang thai blocked + dedup.
    Khong ghi moc da tra loi."""
    _rearm_replied_blocked(root, account_id)
    sent = 0
    for info in center_claims.list_claims(root, account_id=account_id, now=now):
        task_id = info["task_id"]
        if not center_claims.is_chat_room_claim(task_id):
            continue
        if info.get("phase") != center_claims.PHASE_RUNNING:
            continue
        acked_at = info.get("acked_at")
        if not isinstance(acked_at, (int, float)):
            continue
        if now - acked_at < BLOCKED_AFTER_SECONDS:
            continue
        if info.get("progress") not in (None, "acked", "blocked"):
            continue
        room = task_id[len(center_claims.CHAT_CLAIM_PREFIX):].replace("-", ":", 1) \
            if task_id.startswith(center_claims.CHAT_CLAIM_PREFIX + "dm-") else "chung"
        seqs = sorted(seq for seq in (info.get("seqs") or [])
                      if isinstance(seq, int)
                      and not isinstance(seq, bool))
        if not seqs:
            continue
        digest = _blocked_digest(seqs)
        state = read_chat_state(root, account_id)
        if replied_up_to_seq(state, room) >= max(seqs) \
                or set(seqs).issubset(handled_seqs(state, room)):
            _rearm_blocked(root, account_id, room, digest)
            continue
        center_claims.mark_blocked(root, account_id, task_id,
                                   "brief_blocked_or_no_progress",
                                   wake_id=info.get("wake_id"), now=now)
        try:
            import center_outbox
            center_outbox.enqueue_message(
                root, account_id, "hoi", BLOCKED_RECEIPT_TEXT,
                room=room,
                dedupe_key="receipt:%s:%s:%s" % (account_id, room, digest),
                snapshot_seqs=seqs, wake_id=info.get("wake_id"))
            sent += 1
        except Exception:  # noqa: BLE001 - bien nhan la du phong
            pass
        _park_chat(root, account_id, room, seqs,
                   "started_blocked", now)
        blocked = _note_blocked(root, account_id, room, seqs, now)
        if blocked["count"] >= 3 or blocked["age_seconds"] > 3600:
            alert_text = (
                "Cảnh báo: phòng %s của tài khoản %s đã bị chặn %d "
                "lần từ %s, lần cuối %s; đã gửi biên nhận và tạm "
                "park để thử lại."
                % (room, account_id, blocked["count"],
                   epoch_to_iso(blocked["first_seen"]),
                   epoch_to_iso(blocked["last_seen"])))
        else:
            alert_text = (
                "Cảnh báo: lượt trả lời phòng %s của tài khoản %s "
                "đã bắt đầu nhưng bị chặn; đã gửi biên nhận và "
                "tạm park để thử lại." % (room, account_id))
        _fire_alert(root, account_id, "cap_stuck",
                    _blocked_dedup_key(account_id, room, digest),
                    alert_text,
                    detail={"room": room, "seqs": list(seqs),
                            "seq_digest": digest,
                            "blocked_count": blocked["count"],
                            "blocked_first_seen": blocked["first_seen"],
                            "blocked_last_seen": blocked["last_seen"],
                            "blocked_age_seconds": blocked["age_seconds"]},
                    fingerprint="blocked|%s|%s|%s|b%d" % (
                        account_id, room, digest, blocked["bucket"]))
        center_claims.release(root, account_id, task_id,
                             wake_id=info.get("wake_id"))
        log_fn("center_dispatcher account=%s phong=%s: started_blocked, "
               "da gui bien nhan + park" % (account_id, room))
    return sent


def _room_is_owner(room, entries, account_id):
    if room == "dm:%s" % account_id:
        return True
    return any((e.get("record") or {}).get("from_account") == "owner"
               for e in entries)


def _enqueue_early_typing(root, account_id, room, seqs, log_fn):
    try:
        import center_outbox
        center_outbox.enqueue_typing(
            root, account_id, room,
            dedupe_key="typing:%s:%s:%d" % (account_id, room, max(seqs)))
    except Exception:  # noqa: BLE001 - typing la best-effort
        log_fn("center_dispatcher account=%s: typing som loi, bo qua"
               % account_id)


def _chat_seqs_still_needed(root, account_id, room, seqs):
    """Loc lai seqs bang trang thai MOI NHAT (moc/handled/loop).

    Brief loc seqs theo moc ``replied_up_to_seq``, ``handled_seqs``
    va tin vong lap tai thoi diem worker mo brief. Neu planner chi
    dua vao snapshot cu trong claim thi co the phat wake cho seqs
    ma brief se loc thanh rong (muse-1992-a: [1432, 1442, 1477]).
    Ham nay la diem kiem chung chung: chi seq con ton tai trong
    phong, lon hon moc, chua handled va khong phai tin vong lap
    moi con can tra loi."""
    state = read_chat_state(root, account_id)
    marker = replied_up_to_seq(state, room)
    handled = handled_seqs(state, room)
    by_seq = {
        entry["seq"]: entry
        for entry in read_local_messages(root)
        if (entry["record"].get("room") or "chung") == room
    }
    out = []
    for seq in seqs or []:
        if not isinstance(seq, int) or isinstance(seq, bool):
            continue
        entry = by_seq.get(seq)
        if entry is None:
            continue
        if seq <= marker or seq in handled:
            continue
        if _is_loop_rereply(entry["record"]):
            continue
        out.append(seq)
    return out


def _release_stale_chat_claims(root, account_id, now):
    """Go claim chat ma toan bo seqs da khong con can tra loi.

    Chay TRUOC ca khi khong con phong du dieu kien wake: truoc day
    plan tra None som khi by_room rong nen claim running/reserved
    voi seqs cu van nam lai, worker mo brief thay snapshot rong
    roi ket thuc im lang ma claim khong duoc go, chu ky sau lai
    co the danh thuc lai cung danh sach cu."""
    for info in center_claims.list_claims(
            root, account_id=account_id, now=now):
        task_id = info.get("task_id") or ""
        if not center_claims.is_chat_room_claim(task_id):
            continue
        seqs = info.get("seqs") or []
        if not seqs:
            continue
        room = ("dm:%s" % account_id
                if task_id.startswith(center_claims.CHAT_CLAIM_PREFIX + "dm-")
                else "chung")
        if _chat_seqs_still_needed(root, account_id, room, seqs):
            continue
        center_claims.release(root, account_id, task_id,
                              wake_id=info.get("wake_id"))


def _record_account_wake_budget(root, account_id, wake_id, lane, now,
                                log_fn):
    """Ghi lượt thức tài khoản + cảnh báo ngân sách (bậc 0 mở
    rộng, 04/12/2026): đếm theo wake_id (re-wake không đếm 2
    lần), vượt ngân sách ngày đã đặt thì ghi cảnh báo
    token_budget 1 lần/ngày qua đường cảnh báo chung, không chặn
    lượt thức. Lỗi ghi sổ không được hỏng chu kỳ."""
    try:
        from datetime import datetime

        from muse_common import SAIGON_TZ

        moment = datetime.fromtimestamp(now, tz=SAIGON_TZ)
        accounting.record_account_wake(
            root, account_id, wake_id, lane, moment=moment)
        result = accounting.check_account_budget(
            root, account_id, moment=moment)
        if not (result["over_wakes"] or result["over_tokens"]):
            return
        if not accounting.claim_budget_warning(
                root, "account:%s" % account_id, moment=moment):
            return
        _fire_alert(
            root, account_id, "token_budget",
            "token_budget|%s|%s" % (account_id, result["date"]),
            "Cảnh báo ngân sách: tài khoản %s đã dùng %d lượt đánh "
            "thức và khoảng %s token ước tính trong ngày %s, vượt "
            "ngân sách đã đặt (lượt: %s, token: %s). Hệ thống vẫn "
            "tiếp tục làm việc, không chặn." % (
                account_id, result["wakes"], result["est_tokens"],
                result["date"], result["wakes_limit"],
                result["tokens_limit"]),
            detail=result)
        log_fn("center_dispatcher account=%s: vuot ngan sach ngay "
               "%s (wakes=%d est_tokens=%s)"
               % (account_id, result["date"], result["wakes"],
                  result["est_tokens"]))
    except Exception as exc:  # noqa: BLE001 - ghi so la phu
        log_fn("center_dispatcher account=%s: ghi ngan sach loi "
               "class=%s" % (account_id, type(exc).__name__))


def plan_chat_for_account(root, account_id, deps=None, now=None):
    """Lập kế hoạch chat + ghi lượt thức vào sổ ngân sách tài
    khoản khi có quyết định đánh thức (bậc 0 mở rộng)."""
    plan = _plan_chat_for_account_inner(root, account_id, deps=deps,
                                        now=now)
    if isinstance(plan, dict) and plan.get("wake_id"):
        deps = deps or {}
        log_fn = deps.get("log_fn") or _default_log
        _record_account_wake_budget(
            root, account_id, plan["wake_id"], "chat",
            now if now is not None else now_epoch(), log_fn)
    return plan


def _plan_chat_for_account_inner(root, account_id, deps=None, now=None):
    """Lap ke hoach tra loi chat (sua 28/11): phong chu nhan truoc;
    claim reserved cung phong duoc re-wake cung wake_id; typing som
    ngay khi chon phong. Tra ve dict plan hoac None."""
    deps = deps or {}
    log_fn = deps.get("log_fn") or _default_log
    if now is None:
        now = now_epoch()
    cap = deps.get("worker_cap", WORKER_CAP_PER_ACCOUNT)
    total_cap = cap + CHAT_WORKER_CAP
    by_room = _wake_eligible_by_room(root, account_id, deps, now)
    # Loai seq dang park (started_blocked) cho toi khi het park.
    for room in list(by_room):
        parked = _parked_seqs(root, account_id, room, now)
        if parked:
            by_room[room] = [e for e in by_room[room]
                             if e["seq"] not in parked]
            if not by_room[room]:
                del by_room[room]
    # Don claim chat cu ngay ca khi khong con phong nao du dieu
    # kien: claim voi seqs da qua moc/handled khong duoc nam lai
    # de phat wake thua o chu ky sau.
    _release_stale_chat_claims(root, account_id, now)
    if not by_room:
        return None
    try:
        import center_wake_log as _wlog
        for _room in by_room:
            _wlog.record(root, account_id, _room, "eligible")
    except Exception:
        pass
    rooms = sorted(by_room, key=lambda r: (
        0 if _room_is_owner(r, by_room[r], account_id) else 1,
        by_room[r][0]["seq"]))
    for room in rooms:
        seqs = _chat_seqs_still_needed(
            root, account_id, room,
            [entry["seq"] for entry in by_room[room]])
        if not seqs:
            continue
        key = center_claims.chat_room_key(room)
        preserved_attempts = None
        info = center_claims.holder_of(root, account_id, key)
        if isinstance(info, dict):
            phase = center_claims.claim_phase(root, account_id, key)
            if phase == center_claims.PHASE_RUNNING:
                if center_claims.progress_expired(
                        root, account_id, key, now=now):
                    center_claims.release(root, account_id, key)
                else:
                    continue
            elif phase == center_claims.PHASE_RESERVED:
                # Wake da phat that thi cho worker ack trong han;
                # khong phat wake lap moi chu ky (test that 01/12:
                # lan nhanh 5 giay phat 4 wake cho cung mot tin).
                _emitted = info.get("wake_emitted_at")
                if isinstance(_emitted, (int, float)) \
                        and not isinstance(_emitted, bool) \
                        and now - _emitted < center_claims.ACK_WAIT_SECONDS:
                    continue
                attempts, last_emitted = _chat_wake_attempts(info)
                same_snapshot = list(info.get("seqs") or []) == seqs
                if attempts >= WAKE_NO_ACK_MAX:
                    if not _room_is_owner(room, by_room[room], account_id):
                        # Phong thao luan: tam lui nhu duong viec —
                        # park cac seq hien tai va go claim de phong
                        # khac di tiep.
                        _park_chat(root, account_id, room, seqs,
                                   "wake_no_ack", now)
                        center_claims.release(
                            root, account_id, key,
                            wake_id=info.get("wake_id"))
                        log_fn("center_dispatcher account=%s phong=%s: "
                               "danh thuc khong ack %d lan, tam lui "
                               "%d giay"
                               % (account_id, room, attempts,
                                  PARK_SECONDS))
                        continue
                    # Phong chu nhan: canh bao 1 lan cho moi snapshot
                    # (dedup theo van tay) va gian nhip rewake thay
                    # vi tam lui han.
                    _alert_chat_rewake_no_ack(
                        root, account_id, room, seqs, info, attempts)
                    if last_emitted is not None \
                            and now - last_emitted \
                            < CHAT_OWNER_REWAKE_INTERVAL_SECONDS:
                        continue
                    blocked, chat_running, total_running = \
                        _chat_cap_blocked(root, account_id, now,
                                          total_cap, exclude_task_id=key)
                    if blocked:
                        _log_chat_cap_blocked(
                            log_fn, account_id, chat_running,
                            total_running, total_cap)
                        return None
                    if same_snapshot:
                        _enqueue_early_typing(
                            root, account_id, room, seqs, log_fn)
                        return {"account_id": account_id, "room": room,
                                "seqs": seqs, "kind": "center_chat",
                                "holder": info.get("holder"),
                                "wake_id": info.get("wake_id"),
                                "rewake": True}
                    center_claims.release(
                        root, account_id, key,
                        wake_id=info.get("wake_id"))
                    holder = "center_dispatcher:%d" % int(now)
                    wake_id = _unique_wake_id(
                        "w-chat-%s" % room.replace(":", "-"), now)
                    if not center_claims.claim_room(
                            root, account_id, room, holder, now=now,
                            wake_id=wake_id, seqs=seqs,
                            wake_attempts=info.get("wake_attempts")):
                        continue
                    _enqueue_early_typing(
                        root, account_id, room, seqs, log_fn)
                    return {"account_id": account_id, "room": room,
                            "seqs": seqs, "kind": "center_chat",
                            "holder": holder, "wake_id": wake_id}
                # Claim reserved mang snapshot cu (seqs da qua moc/
                # handled hoac thieu seq moi) thi khong re-wake
                # nguyen danh sach cu: go claim cu va lap claim moi
                # voi seqs da loc lai o duoi.
                if not same_snapshot:
                    preserved_attempts = info.get("wake_attempts")
                    center_claims.release(
                        root, account_id, key,
                        wake_id=info.get("wake_id"))
                else:
                    # Cap kiem tra TRUOC rewake (bo qua chinh claim
                    # dang cho ack): worker khac da chiem het suat
                    # thi rewake cung phai cho, khong vuot cap.
                    blocked, chat_running, total_running = \
                        _chat_cap_blocked(root, account_id, now,
                                          total_cap, exclude_task_id=key)
                    if blocked:
                        _log_chat_cap_blocked(
                            log_fn, account_id, chat_running,
                            total_running, total_cap)
                        return None
                    _enqueue_early_typing(
                        root, account_id, room, seqs, log_fn)
                    return {"account_id": account_id, "room": room,
                            "seqs": seqs, "kind": "center_chat",
                            "holder": info.get("holder"),
                            "wake_id": info.get("wake_id"),
                            "rewake": True}
        blocked, chat_running, total_running = _chat_cap_blocked(
            root, account_id, now, total_cap)
        if blocked:
            _log_chat_cap_blocked(log_fn, account_id, chat_running,
                                  total_running, total_cap)
            return None
        holder = "center_dispatcher:%d" % int(now)
        wake_id = _unique_wake_id(
            "w-chat-%s" % room.replace(":", "-"), now)
        if not center_claims.claim_room(
                root, account_id, room, holder, now=now,
                wake_id=wake_id, seqs=seqs,
                wake_attempts=preserved_attempts):
            continue
        _enqueue_early_typing(root, account_id, room, seqs, log_fn)
        return {"account_id": account_id, "room": room,
                "seqs": seqs, "kind": "center_chat",
                "holder": holder, "wake_id": wake_id}
    return None


def _message_age_seconds(entry, now):
    """So giay tin da cho (tu created_at), khong parse duoc -> None."""
    record = entry["record"]
    created = record.get("created_at") or entry.get("at")
    epoch = iso_to_epoch(created) if isinstance(created, str) else None
    if epoch is None:
        return None
    return now - epoch


def _room_held_by_working_worker(root, account_id, room, now):
    """True khi phong dang co claim CON HAN va da giu qua grace
    (G-H5): worker presumably dang tra loi (vd doc file lau) nen
    khong bao "tac". Claim moi hon grace la claim vua lap ke hoach
    trong chu ky nay — worker chua chay (hook wake sau ~10 giay),
    van bao tac; neu khong thi ``run_planning`` (lap ke hoach roi
    moi kiem tra tac trong cung chu ky) se khong bao gio bao tac
    duoc, va trieu chung [CHẶN] (plan giu claim nhung hook khong
    wake) cung bi che mat. Moc giu lay tu ``claimed_at`` trong file
    claim; khong doc duoc moc thi ap dung luat G-H5 goc (co claim
    la loai)."""
    if not center_claims.is_room_claimed(root, account_id, room, now=now):
        return False
    info = center_claims.holder_of(
        root, account_id, center_claims.chat_room_key(room))
    claimed_at = info.get("claimed_at") if isinstance(info, dict) \
        else None
    if not isinstance(claimed_at, (int, float)) \
            or isinstance(claimed_at, bool):
        return True
    return now - claimed_at >= CHAT_STUCK_CLAIM_GRACE_SECONDS


def detect_stuck_chats(root, account_id, deps=None, now=None):
    """Chat tac (D4 — QUYET-DINH-QUA-DEM-20-11): phong co tin cho
    tra loi (du W1–W7 + W10, chua tinh W9 — cap chi lam cham, khong
    phai tac) ma tin cu nhat cho >3 phut HOAC >=3 tin/phong. Phong
    dang co claim da giu qua grace (G-H5 — worker dang tra loi)
    thi LOAI KHOI danh sach tac. Tra ve list {"account_id", "room",
    "waiting_count", "oldest_seq", "oldest_wait_seconds", "level":
    "cần xem"} — chi metadata, khong mang noi dung tin. Phong xep
    theo tin cu nhat."""
    if now is None:
        now = now_epoch()
    by_room = _wake_eligible_by_room(root, account_id, deps or {}, now)
    out = []
    for room, entries in by_room.items():
        # G-H5: phong dang co claim cu (worker dang tra loi) thi
        # khong phai tac — tin cho trong luc worker dang lam (vd
        # doc file lau) khong sinh canh bao "tac" oan.
        if _room_held_by_working_worker(root, account_id, room, now):
            continue
        oldest = entries[0]
        age = _message_age_seconds(oldest, now)
        waiting = len(entries)
        if not ((age is not None and age > CHAT_STUCK_WAIT_SECONDS)
                or waiting >= CHAT_STUCK_MIN_COUNT):
            continue
        out.append({
            "account_id": account_id,
            "room": room,
            "waiting_count": waiting,
            "oldest_seq": oldest["seq"],
            "oldest_wait_seconds": int(age) if age is not None else None,
            "level": CHAT_STUCK_LEVEL,
        })
    out.sort(key=lambda item: item["oldest_seq"])
    return out


def _chat_stuck_reported_path(root):
    return Path(root) / "center" / "chat_stuck_reported.json"


def _chat_stuck_alerts_path(root):
    return Path(root) / "center" / "chat_stuck_alerts.jsonl"


def _wait_text(wait_seconds):
    if wait_seconds is None:
        return "không rõ bao lâu"
    minutes = int(wait_seconds) // 60
    if minutes < 1:
        return "%d giây" % int(wait_seconds)
    return "%d phút" % minutes


def record_chat_stuck_alerts(root, stuck, now=None, notify_fn=None):
    """Ghi dong canh bao chat tac (dedup theo (tai khoan, phong) +
    seq cu nhat — 1 dot tac chi ghi 1 dong; dot moi (seq cu nhat
    doi) thi ghi tiep). Mac dinh ghi vao
    center/chat_stuck_alerts.jsonl (hang cho K4/UI doc — cung mau
    center_overdue). Tra ve so dong vua ghi."""
    if now is None:
        now = now_epoch()
    reported = read_json(_chat_stuck_reported_path(root))
    if not isinstance(reported, dict):
        reported = {}
    written = 0
    changed = False
    for item in stuck or []:
        key = "%s|%s" % (item["account_id"], item["room"])
        fingerprint = "%s|b%d" % (
            item["oldest_seq"], _wait_bucket(item.get("oldest_wait_seconds")))
        if reported.get(key) in (item["oldest_seq"], fingerprint):
            continue
        alert = {
            "at": epoch_to_iso(now),
            "account_id": item["account_id"],
            "room": item["room"],
            "level": CHAT_STUCK_LEVEL,
            "waiting_count": item["waiting_count"],
            "oldest_seq": item["oldest_seq"],
            "oldest_wait_seconds": item.get("oldest_wait_seconds"),
            "text": ("Chat tắc: phòng %s có %d tin chờ trả lời, tin cũ "
                     "nhất chờ %s (mức cần xem)"
                     % (item["room"], item["waiting_count"],
                        _wait_text(item.get("oldest_wait_seconds")))),
        }
        if notify_fn is not None:
            notify_fn(alert)
        else:
            append_jsonl(_chat_stuck_alerts_path(root), alert)
        reported[key] = fingerprint
        changed = True
        written += 1
    if changed:
        atomic_write_json(_chat_stuck_reported_path(root), reported)
    return written


# --- Cảnh báo cap kẹt + assignee chậm (Fix gộp 21/11, §4.2 mục 3)
# Ngưỡng đã chốt (§4.3, giữ đúng số): cap kẹt bắn alert khi ≥3 chu
# kỳ liên tiếp (~55s; chu kỳ hook thực đo trung vị 18,4s); assignee
# chậm >5 phút chưa báo; cooldown DM 30 phút/đợt/loại/tài khoản;
# file alert là kênh chính, DM qua outbox trực tiếp (không cần
# worker). Trạng thái bền theo mẫu record_chat_stuck_alerts:
# center/cap_stuck_state.json (đếm chu kỳ kẹt liên tiếp + mốc
# first-seen assignee chậm) + center/cap_alerts_reported.json
# (dedup DM) — auth dùng file dedup riêng
# center/auth_alerts_reported.json (xem center_outbox.record_alert
# + center_fetcher._note_auth_failure). Luật re-arm: hết kẹt thì
# xóa entry dedup để đợt mới lại báo.

CAP_STUCK_ALERT_AFTER_CYCLES = 3  # ≥3 chu kỳ liên tiếp thì bắn alert
SLOW_ASSIGNEE_SECONDS = 300  # assignee >5 phút chưa báo thì chậm
# (07/12/2026) Việc mẹ được miễn cảnh báo chậm khi còn tiến triển:
# việc con mới cập nhật (không tính việc con đã hủy) hoặc báo cáo
# bao-cao gắn việc mẹ trong 60 phút gần nhất thì chưa coi là chậm.
PARENT_PROGRESS_WINDOW_SECONDS = 3600


def _cap_state_path(root):
    return Path(root) / "center" / "cap_stuck_state.json"


def _load_cap_state(root):
    """Trạng thái bền cho cap/slow/blocked trong cap_stuck_state.

    File thiếu/hỏng -> trạng thái rỗng. Khóa lạ trong file cũ bị
    bỏ; ``blocked`` giữ số lần blocked liên tiếp theo tập seq.
    """
    data = read_json(_cap_state_path(root))
    if not isinstance(data, dict):
        return {"cap_consec": 0, "cap_first_seen": 0,
                "slow_first_seen": {}, "blocked": {}}
    consec = data.get("cap_consec")
    cap_first_seen = data.get("cap_first_seen")
    first_seen = data.get("slow_first_seen")
    blocked = data.get("blocked")
    return {
        "cap_consec": consec if isinstance(consec, int)
        and not isinstance(consec, bool) else 0,
        "cap_first_seen": cap_first_seen
        if isinstance(cap_first_seen, (int, float))
        and not isinstance(cap_first_seen, bool) else 0,
        "slow_first_seen": first_seen if isinstance(first_seen, dict)
        else {},
        "blocked": blocked if isinstance(blocked, dict) else {},
    }


def _save_cap_state(root, state):
    atomic_write_json(_cap_state_path(root), state)


def _wait_bucket(wait_seconds):
    if wait_seconds is None:
        return 0
    if wait_seconds >= 7200:
        return 4
    if wait_seconds > 3600:
        return 3
    if wait_seconds >= 1800:
        return 2
    if wait_seconds >= 300:
        return 1
    return 0


def _fire_alert(root, account_id, alert_kind, dedup_key, text,
                detail=None, fingerprint=None):
    """Ghi alert qua đường cảnh báo chung (file luôn ghi; DM theo
    mức center_alert_level + cooldown/bucket + trần 6 giờ).
    Lỗi đường cảnh báo không được làm hỏng chu kỳ dispatcher."""
    try:
        import center_outbox  # noqa: PLC0415 - tránh import vòng
        return center_outbox.record_alert(
            root, account_id, alert_kind, dedup_key, text, detail=detail,
            fingerprint=fingerprint)
    except Exception:  # noqa: BLE001 - alert là phụ, chu kỳ là chính
        return False


def _clear_alert_dedup(root, alert_kind, dedup_key):
    """Xóa 1 entry dedup (luật re-arm)."""
    try:
        import center_outbox  # noqa: PLC0415 - tránh import vòng
        center_outbox.clear_alert_reported(root, alert_kind, dedup_key)
    except Exception:  # noqa: BLE001 - dedup chỉ là chống lặp
        pass


def _note_cap_blocked(root, account_id, now=None):
    """Tăng bộ đếm chu kỳ kẹt cap liên tiếp, trả về số mới."""
    if now is None:
        now = now_epoch()
    state = _load_cap_state(root)
    consec = int(state.get("cap_consec") or 0) + 1
    state["cap_consec"] = consec
    if consec == 1 or not state.get("cap_first_seen"):
        # File trang thai cu co the chi co cap_consec: uoc luong
        # moc bat dau tu so chu ky da dem de khong reset dong ho
        # cap_stuck >60 phut khi nang cap.
        state["cap_first_seen"] = now - max(0, (consec - 1) * 18)
    _save_cap_state(root, state)
    return consec


def _reset_cap_stuck(root, account_id):
    """Hết kẹt: bộ đếm về 0 + xóa entry dedup cap (re-arm) để đợt
    kẹt mới sau đó lại ghi file."""
    state = _load_cap_state(root)
    if int(state.get("cap_consec") or 0) or state.get("cap_first_seen"):
        state["cap_consec"] = 0
        state["cap_first_seen"] = 0
        _save_cap_state(root, state)
    _clear_alert_dedup(root, "cap_stuck", "cap_stuck|%s" % account_id)


def _latest_child_update_epoch(tasks, parent_task_id):
    """Mốc cập nhật mới nhất của các việc con (không tính việc con
    đã hủy — hủy không phải tiến triển). Trả về epoch hoặc None."""
    latest = None
    for item in tasks or []:
        record = item.get("record") or {}
        if record.get("parent_task_id") != parent_task_id:
            continue
        if record.get("status") in ("huy", "da-xoa"):
            continue
        updated = record.get("updated_at")
        epoch = iso_to_epoch(updated) if isinstance(updated, str) else None
        if epoch is not None and (latest is None or epoch > latest):
            latest = epoch
    return latest


def _latest_bao_cao_epoch(root, task_id):
    """Mốc bao-cao mới nhất gắn 1 việc (tin kind bao-cao trong
    center_messages.jsonl). Trả về epoch hoặc None."""
    latest = None
    for entry in read_messages_for_task(root, task_id):
        record = entry.get("record") or {}
        if record.get("kind") != "bao-cao":
            continue
        created = record.get("created_at") or entry.get("at")
        epoch = iso_to_epoch(created) if isinstance(created, str) else None
        if epoch is not None and (latest is None or epoch > latest):
            latest = epoch
    return latest


def _parent_has_recent_progress(root, tasks, parent_task_id, now,
                                window=PARENT_PROGRESS_WINDOW_SECONDS):
    """Việc mẹ còn tiến triển trong ``window`` giây gần nhất không?
    Tiến triển = việc con mới cập nhật, hoặc báo cáo bao-cao gắn
    việc mẹ. Chỉ đọc tin khi không có việc con mới cập nhật (đường
    tin là đường hiếm, tránh đọc center_messages.jsonl mỗi chu kỳ
    cho việc mẹ đang có con làm việc)."""
    latest_child = _latest_child_update_epoch(tasks, parent_task_id)
    if latest_child is not None and now - latest_child <= window:
        return True
    latest_report = _latest_bao_cao_epoch(root, parent_task_id)
    return latest_report is not None and now - latest_report <= window


def _check_slow_assignees(root, account_id, own, now, log_fn,
                          all_tasks=None):
    """Assignee chậm (S2-e phía Muse): trên mỗi việc đang mở của
    mình, assignee nào chưa báo xong quá 5 phút (tính từ lần đầu
    thấy việc đó mở + người đó chưa báo trong chu kỳ này — mốc
    first-seen lưu theo (việc, tài khoản) trong cap_stuck_state)
    thì bắn 1 alert (dedup 30 phút/đợt). Người đã báo / việc không
    còn mở thì dọn mốc + xóa dedup (re-arm). Không đổi luật P2:
    việc KHÔNG tự chốt khi thiếu người, chỉ cảnh báo.

    (07/12/2026) Việc mẹ được miễn: assignee của việc mẹ báo tiến
    triển qua việc con (hoặc qua báo cáo bao-cao gắn việc mẹ), không
    qua reported_by của việc mẹ — reported_by của việc mẹ chỉ có tên
    khi toàn bộ cây việc xong. Việc mẹ còn tiến triển trong 60 phút
    thì không đặt mốc chậm, không bắn alert; mốc chậm cũ (nếu có)
    được dọn như việc đã báo (vòng dọn cuối hàm). Hết 60 phút không
    tiến triển thì đồng hồ 5 phút chạy lại từ đầu và alert kêu như
    việc lá."""
    state = _load_cap_state(root)
    first_seen = state.get("slow_first_seen") or {}
    if not isinstance(first_seen, dict):
        first_seen = {}
    changed = False
    live_keys = set()
    visible = all_tasks if all_tasks is not None else own
    child_parents = set()
    for item in visible:
        parent_id = (item.get("record") or {}).get("parent_task_id")
        if isinstance(parent_id, str) and parent_id:
            child_parents.add(parent_id)
    for item in own:
        record = item["record"]
        if item["task_id"] in child_parents and \
                _parent_has_recent_progress(
                    root, visible, item["task_id"], now):
            # Việc mẹ còn tiến triển: bỏ qua, không đặt mốc chậm.
            # Khóa (việc, tài khoản) vắng khỏi live_keys nên vòng
            # dọn cuối hàm xóa mốc cũ + re-arm dedup.
            continue
        reported = set(_reported_by_list(record.get("reported_by")))
        for assignee in _assignee_list(record.get("assigned_to")):
            if assignee in reported:
                continue
            key = "%s|%s" % (item["task_id"], assignee)
            live_keys.add(key)
            seen = first_seen.get(key)
            if not isinstance(seen, (int, float)) \
                    or isinstance(seen, bool):
                first_seen[key] = now
                changed = True
                continue
            if now - seen > SLOW_ASSIGNEE_SECONDS:
                if _fire_alert(
                        root, account_id, "cap_stuck",
                        "slow|%s" % key,
                        "Cảnh báo chậm: tài khoản %s chưa báo xong "
                        "việc %s sau hơn 5 phút (việc đang mở, còn "
                        "chờ người này)." % (assignee, item["task_id"]),
                        detail={"task_id": item["task_id"],
                                "assignee": assignee,
                                "wait_seconds": int(now - seen)},
                        fingerprint="slow|%s|%s|b%d" % (
                            item["task_id"], assignee,
                            _wait_bucket(now - seen))):
                    log_fn("center_dispatcher account=%s: assignee "
                           "%s cham tren viec %s (>5 phut)"
                           % (account_id, assignee, item["task_id"]))
    for key in list(first_seen):
        if key not in live_keys:
            del first_seen[key]
            changed = True
            _clear_alert_dedup(root, "cap_stuck", "slow|%s" % key)
    if changed:
        state["slow_first_seen"] = first_seen
        _save_cap_state(root, state)


# --- Chu kỳ chính (1 tài khoản) ---

def _write_stuck_alerts(root, account_id, log_fn=None):
    """Ghi canh bao ket; loi cua checker phai hien ra log + file
    canh bao, khong nuot im lang (sua 29/11)."""
    try:
        import center_stuck_check as _stuck
        return _stuck.write_alerts(root, account_id)
    except Exception as exc:  # noqa: BLE001 - canh bao la phu, chu ky la chinh
        if callable(log_fn):
            log_fn("center_stuck_check account=%s loi: %s: %s"
                   % (account_id, type(exc).__name__, exc))
        result = {
            "account": account_id,
            "checked_at": now_epoch(),
            "alerts": [{"kind": "stuck_check_error",
                        "error": type(exc).__name__}],
        }
        try:
            atomic_write_json(Path(root) / "center_stuck_alerts.json",
                              result)
        except Exception:  # noqa: BLE001 - da ghi log o tren
            pass
        return result


def run_cycle_for_account(root, account_id, deps=None, now=None):
    """Chạy 1 chu kỳ dispatcher cho 1 tài khoản. Trả về dict thống kê
    (chỉ số đếm + task_id đã đánh thức + holder claim việc vừa giữ,
    không nội dung việc). ``woken_holder`` (D17, phuong an (A)) để
    planner mang holder vào plan ``center_tasks`` cho hook đối chiếu
    khi giải phóng claim việc của plan không được wake — đối xứng
    với ``holder`` trong plan ``center_chats`` (D15)."""
    deps = deps or {}
    root = Path(root)
    log_fn = deps.get("log_fn") or _default_log
    alert_fn = deps.get("alert_fn") or _default_alert
    # (Dot 4-7 tich hop 29/11) Canh bao ket + so danh thuc.
    _write_stuck_alerts(root, account_id, log_fn=log_fn)
    worker_fn = deps.get("worker_fn")
    if now is None:
        now_fn = deps.get("now_fn")
        now = now_fn() if callable(now_fn) else now_epoch()
    cap = deps.get("worker_cap", WORKER_CAP_PER_ACCOUNT)
    running_counts_fn = deps.get("running_counts_fn") or (
        lambda acc: center_claims.count_running(root, acc, now=now)
    )

    summary = {
        "account_id": account_id,
        "tasks_seen": 0,
        "own_tasks": 0,
        "other_tasks_read_only": 0,
        "woken": 0,
        "woken_task_id": None,
        "woken_holder": None,  # D17: holder claim viec vua giu
        "cap_blocked": False,
        "cap_consec": 0,  # chu kỳ kẹt cap liên tiếp (Fix 21/11)
        "terminal_synced": 0,
        "reported_synced": 0,  # claim đã gỡ trên việc đã báo xong
        "boot_unknown": 0,
        "poison_unknown": 0,
    }

    boot_unknown = _check_boot(root, account_id, deps, now, log_fn, alert_fn)
    summary["boot_unknown"] = len(boot_unknown)

    tasks = read_local_tasks(root)
    summary["tasks_seen"] = len(tasks)
    summary["terminal_synced"] = _sync_terminal_states(
        root, account_id, tasks, log_fn)
    # (Fix gộp 21/11, §4.2 mục 2) Gỡ claim trên việc tài khoản đã
    # báo xong — TRƯỚC khi tính danh sách ứng viên, để claim đó
    # không chiếm cap trong chính chu kỳ này.
    summary["reported_synced"] = _sync_reported_done(
        root, account_id, tasks, log_fn)
    # (Cai tien 28/11) Don giu cho reserved qua han ack TRUOC khi
    # tinh cap: giu cho khong ack khong con khoa suat cap 15 phut.
    summary["progress_swept"] = _sweep_progress_expired(
        root, account_id, now, log_fn, alert_fn)
    _sweep_blocked_chats(root, account_id, now, log_fn)
    swept, deferred_tasks, wake_fail_counts = _sweep_reserved_claims(
        root, account_id, tasks, now, log_fn)
    summary["reserved_swept"] = swept
    summary["deferred_tasks"] = sorted(deferred_tasks)

    own = []
    for item in tasks:
        record = item["record"]
        if account_id not in _assignee_list(record.get("assigned_to")):
            # Việc của tài khoản khác: CHỈ ĐỌC — không claim, không
            # đánh thức worker, không ghi ledger cho việc đó (TT10).
            summary["other_tasks_read_only"] += 1
            continue
        if record.get("status") in TERMINAL_STATUSES:
            continue
        # (Fix gộp 21/11, §4.2 mục 1 — S1-A) Việc mà tài khoản đã
        # báo xong thì KHÔNG còn là ứng viên "own" của tài khoản
        # đó nữa (dù trạng thái chung vẫn "da-bao-xong" vì còn
        # người khác chưa báo — Q-FIX-01: KHÔNG thêm da-bao-xong
        # vào TERMINAL_STATUSES toàn cục).
        if account_id in _reported_by_list(record.get("reported_by")):
            continue
        if center_ledger.is_terminal(root, account_id, item["task_id"]):
            continue
        if center_ledger.is_held(root, account_id, item["task_id"]):
            continue
        own.append(item)
        # Ghi received 1 lần khi thấy việc của mình lần đầu.
        center_ledger.record_once(
            root, account_id, item["task_id"], "received",
            detail={"status": record.get("status")})
    summary["own_tasks"] = len(own)
    if not own:
        # Không còn việc mở nào của mình: không thể kẹt cap vì
        # việc nữa — reset bộ đếm + re-arm dedup (đợt mới lại báo).
        _reset_cap_stuck(root, account_id)
        return summary

    # (Fix gộp 21/11, §4.2 mục 3) Assignee chậm >5 phút trên việc
    # đang mở -> alert (không đổi luật P2). Truyền toàn bộ việc
    # local để hàm miễn việc mẹ còn tiến triển qua việc con
    # (07/12/2026): việc con giao cho tài khoản khác vẫn thấy ở đây.
    _check_slow_assignees(root, account_id, own, now, log_fn, tasks)

    # Worker cap riêng việc trung tâm (per-account, KHÔNG cap xuyên
    # tài khoản): vượt thì việc chờ, không đánh thức thêm.
    # (S2 — tach lan): viec bi chan khi LAN VIEC da day
    # (task_running >= cap) HOAC tong worker trung tam da cham
    # tran tong (cap + CHAT_WORKER_CAP). Worker chat dang chay
    # khong chiem cho cua viec, va nguoc lai.
    running = running_counts_fn(account_id)
    task_running, _chat_running = \
        center_claims.count_running_by_kind(root, account_id, now=now)
    total_cap = cap + CHAT_WORKER_CAP
    def _is_rewake(item):
        info = center_claims.holder_of(root, account_id, item["task_id"])
        return (
            isinstance(info, dict)
            and center_claims.claim_phase(root, account_id, item["task_id"])
            == center_claims.PHASE_RESERVED
            and (item.get("record") or {}).get("status") not in (
                "dang-lam", "da-nhan", "da-bao-xong", "da-xac-nhan",
                "da-huy", "tam-ngung")
            and (info.get("wake_attempts")
                 or str(info.get("holder") or "").startswith(
                     "center_dispatcher")))
    def _rewake_due(item):
        """Re-wake việc chỉ đến hạn khi lượt wake trước đã quá hạn
        chờ ack (sua 02/12): claim reserved vừa phát wake thì chờ
        worker ack trong ACK_WAIT_SECONDS thay vì phát wake lặp
        mỗi chu kỳ hook (~10 giây) như sự cố t-e98484568257."""
        info = center_claims.holder_of(root, account_id, item["task_id"])
        _count, last_emitted = _chat_wake_attempts(info)
        if last_emitted is None:
            return True
        return now - last_emitted >= center_claims.ACK_WAIT_SECONDS
    _rewake_pending = any(
        _is_rewake(item) and _rewake_due(item)
        for item in own if item["task_id"] not in deferred_tasks)
    if (task_running >= cap or running >= total_cap) and not _rewake_pending:
        log_fn(
            "center_dispatcher account=%s: worker cap viec trung tam "
            "(viec dang chay=%d, cap viec=%d, tong dang chay=%d, "
            "tran tong=%d), viec cho"
            % (account_id, task_running, cap, running, total_cap)
        )
        summary["cap_blocked"] = True
        # (Fix gộp 21/11, §4.2 mục 3) Cap kẹt ≥3 chu kỳ liên tiếp
        # -> ghi alert file; DM do record_alert xét mức báo lỗi
        # (serious chỉ DM khi kẹt >60 phút) + trần 6 giờ.
        consec = _note_cap_blocked(root, account_id, now)
        summary["cap_consec"] = consec
        cap_first_seen = _load_cap_state(root).get("cap_first_seen")
        wait_seconds = int(now - cap_first_seen) \
            if isinstance(cap_first_seen, (int, float)) \
            and not isinstance(cap_first_seen, bool) \
            and cap_first_seen else consec * 18
        if consec >= CAP_STUCK_ALERT_AFTER_CYCLES:
            if _fire_alert(
                    root, account_id, "cap_stuck",
                    "cap_stuck|%s" % account_id,
                    "Cảnh báo cap kẹt: tài khoản %s đang kẹt cap "
                    "worker (việc %d/%d, chat %d/%d, tổng %d/%d) %d "
                    "chu kỳ liên tiếp, không đánh thức được worker "
                    "mới. Việc đã báo xong có thể đang chiếm chỗ; "
                    "kiểm tra tab Cảnh báo."
                    % (account_id, task_running, cap, _chat_running,
                       CHAT_WORKER_CAP, running, total_cap, consec),
                    detail={"running": running, "cap": total_cap,
                            "task_running": task_running,
                            "chat_running": _chat_running,
                            "consec_cycles": consec,
                            "wait_seconds": wait_seconds,
                            "cap_first_seen": cap_first_seen},
                    fingerprint="cap|%s|t%d|c%d|b%d" % (
                        account_id, task_running, _chat_running,
                        _wait_bucket(wait_seconds))):
                log_fn("center_dispatcher account=%s: cap ket %d chu "
                       "ky lien tiep, da ban alert"
                       % (account_id, consec))
        return summary
    # Không kẹt cap: reset bộ đếm + re-arm dedup.
    _reset_cap_stuck(root, account_id)

    # Chỉ claim việc cũ nhất chưa ai giữ; tối đa 1 việc/chu kỳ.
    # Viec dang tam lui vi danh thuc khong ack 3 lan lien tiep thi
    # bo qua trong vong nay de viec khac di tiep (cai tien 28/11).
    # Viec tung danh thuc khong ack xep sau viec chua tung that
    # bai (giu thu tu cu nhat trong cung so lan that bai) de mot
    # viec loi khong khoa hang doi.
    candidates = sort_wake_candidates(
        [item for item in own
         if item["task_id"] not in deferred_tasks],
        wake_fail_counts, account_id)
    # (Sua 28/11) Re-wake cung wake_id: viec dang co claim reserved
    # duoc phat lai dung luot cu thay vi bi claim chan replan.
    candidate = None
    holder = None
    wake_id = None
    for item in candidates:
        info = center_claims.holder_of(root, account_id, item["task_id"])
        if _is_rewake(item) and _rewake_due(item):
            candidate = item
            holder = info.get("holder")
            wake_id = info.get("wake_id")
            break
    if candidate is None:
        # Việc đang chờ ack trong hạn ACK_WAIT không được chọn lại
        # qua đường claim mới (claim reserved hết hạn bị coi là
        # chưa giữ) — giữ đúng nhịp giãn rewake ở trên.
        selectable = [
            item for item in candidates
            if not (_is_rewake(item) and not _rewake_due(item))]
        candidate = center_claims.select_oldest_unclaimed(
            selectable,
            lambda tid: center_claims.is_claimed(root, account_id, tid, now=now),
        )
        if candidate is None:
            return summary
        holder = "center_dispatcher:%d" % int(now)
        wake_id = _unique_wake_id("w-%s" % candidate["task_id"], now)
        if not center_claims.claim(root, account_id, candidate["task_id"],
                                   holder, now=now, wake_id=wake_id):
            return summary
    task_id = candidate["task_id"]
    if worker_fn is None:
        # Không có worker để giao: bỏ giữ ngay để chu kỳ sau xử lý
        # lại (không claim treo).
        center_claims.release(root, account_id, task_id)
        log_fn("center_dispatcher account=%s: thieu worker_fn, bo giu "
               "viec %s" % (account_id, task_id))
        return summary
    ctx = {
        "root": root,
        "account_id": account_id,
        "task": candidate["record"],
        "messages": read_messages_for_task(root, task_id),
        "now": now,
    }
    try:
        worker_fn(account_id, candidate, ctx)
        summary["woken"] = 1
        _record_account_wake_budget(
            root, account_id, wake_id, "task", now, log_fn)
        summary["woken_task_id"] = task_id
        summary["woken_holder"] = holder  # D17: de planner mang vao plan
        summary["woken_wake_id"] = wake_id  # worker ack dung luot nay
        _clear_failure(root, account_id, task_id)
    except Exception as exc:  # noqa: BLE001 - worker lỗi: đếm thư độc, không crash chu kỳ
        log_fn(
            "center_dispatcher account=%s viec=%s: worker loi class=%s"
            % (account_id, task_id, type(exc).__name__)
        )
        failures = _bump_failure(root, account_id, task_id)
        center_claims.release(root, account_id, task_id)
        if failures >= POISON_MAX_FAILURES:
            center_ledger.record(
                root, account_id, task_id, "unknown",
                detail={"reason": "poison_worker_failures",
                        "failures": failures},
            )
            alert_fn("center_poison_task", account_id,
                     {"task_id": task_id, "failures": failures})
            summary["poison_unknown"] = 1
    return summary


def run_cycle(root, deps=None, now=None):
    """Chạy 1 chu kỳ dispatcher cho mọi tài khoản có cấu hình trung
    tâm trên máy này (thường chỉ 1 tài khoản/VM). Tài khoản phát
    hiện CHỈ từ tên file trong ``center-config/`` — không đoán tài
    khoản từ việc local (tránh claim nhầm việc của tài khoản khác).

    Trả về {"accounts": {account_id: summary}}.
    """
    import center_fetcher

    deps = deps or {}
    log_fn = deps.get("log_fn") or _default_log
    account_ids = center_fetcher.discover_center_accounts(root)
    if not account_ids:
        log_fn("center_dispatcher: khong co tai khoan nao co cau hinh")
        return {"accounts": {}}
    # (Giai doan 1 lan nhanh, 01/12) Khoa lap ke hoach duy nhat:
    # hai duong chay (hook cu + lan nhanh) khong bao gio lap ke
    # hoach dong thoi. Khoa file flock bao tron chu trinh plan.
    import fcntl as _fcntl
    import time as _time
    lock_path = Path(root) / "center_planner.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    started = _time.time()
    with open(lock_path, "a+", encoding="utf-8") as lock_handle:
        _fcntl.flock(lock_handle.fileno(), _fcntl.LOCK_EX)
        results = {}
        for account_id in account_ids:
            results[account_id] = run_cycle_for_account(
                root, account_id, deps=deps, now=now)
    try:
        generation = None
        gen_path = Path(root) / "center_snapshot_gen.json"
        if gen_path.exists():
            generation = json.loads(
                gen_path.read_text(encoding="utf-8")).get("generation")
        with open(Path(root) / "center_metrics.jsonl", "a",
                  encoding="utf-8") as handle:
            handle.write(json.dumps({
                "ts": started, "event": "plan_done",
                "generation": generation,
                "duration_ms": int((_time.time() - started) * 1000),
            }) + "\n")
    except (OSError, ValueError):
        pass
    # (05/12) Nhip tim ben: ghi plan_done cho tung tai khoan de sau
    # khoi dong lai van do duoc may len -> plan_done dau.
    try:
        import center_heartbeat
        boot_id_fn = deps.get("boot_id_fn") or _read_boot_id
        try:
            boot_id = boot_id_fn()
        except Exception:  # noqa: BLE001
            boot_id = None
        for account_id in results:
            center_heartbeat.record_plan_done(
                root, account_id, now=started, boot_id=boot_id)
    except Exception:  # noqa: BLE001 - nhip tim la phu
        pass
    return {"accounts": results}
