"""Center outbox phía Muse — mở rộng K2, SPEC-TRUNG-TAM TT8, doc 10 §6.4.

POST đổi trạng thái + gửi tin qua receiver trung tâm (cổng 8766),
chờ hub 200 mới tiến con trỏ (như reply outbox + syncer). Dedupe
theo ``client_key`` (đổi trạng thái/tạo việc) và ``msg_id`` (gửi tin)
— gửi lại cùng khóa thì hub trả ``duplicate: true``, không ghi thêm.

- File: ``center_outbox.jsonl`` (append-only, 600) tại thư mục gốc
  phía Muse (1 tài khoản/VM — như DESIGN §6).
- Con trỏ riêng: ``center_outbox_cursors/<account_id>.json``
  (số dòng vật lý, như ``sync_cursors``) — chỉ tiến sau khi hub
  trả 200 (kể cả ``duplicate: true``).
- Mỗi lần flush gửi TỐI ĐA 1 dòng (giới hạn receiver 1 request/2
  giây/tài khoản; chu kỳ hook 10s nên hàng chờ xả dần, không dồn).
- Giãn nhịp gửi (bậc 0 mở rộng, 04/12/2026): trước mỗi POST, chờ
  đủ 2,1 giây kể từ POST gần nhất của tài khoản (mốc bền trong
  file trạng thái outbox) để không tự gây 429; 429 thì chờ đúng
  Retry-After của receiver, 5xx/lỗi mạng mới chờ lui leo thang
  10–60 giây. Dòng typing quá 10 giây thì bỏ, không chặn tin thật.
- 401/403: chỉ dừng đẩy trung tâm của tài khoản đó; 3 chu kỳ liên
  tiếp -> báo. 429/5xx/lỗi mạng: không tiến con trỏ, thử lại chu kỳ
  sau. 400/404/409: lỗi vĩnh viễn theo thao tác — ghi log + tiến
  con trỏ qua dòng đó (bỏ dòng, không kẹt hàng chờ mãi).
- ``report_done()``: báo xong thật = POST ``da-bao-xong`` + 1 tin
  ``bao-cao`` gắn ``task_id``, ghi LIỀN NHAU trong cùng lượt outbox
  (trạng thái trước, tin ngay sau) — tiêu chí ghép nối "cùng lượt
  outbox" (V3-GC-01): tin ``bao-cao`` đầu tiên có ``seq`` lớn hơn
  ``seq`` sự kiện ``da-bao-xong`` mới tính là báo xong; tin
  ``bao-cao`` thứ 2 trở đi sau đó là báo tiến độ bổ sung.
- CẤM gửi tin ``giao-viec`` tay (chỉ hub tự sinh — NS-18): hàm
  enqueue_message từ chối kind này ngay phía Muse.
- Schema tin nhắn v4 (v0.6.0, T3l — D1, quyết qua đêm 20/11):
  ``to_account`` là danh sách tối đa 5 người (chuỗi cũ vẫn chấp
  nhận như danh sách 1 người); bên ghi mới LUÔN ghi danh sách.
  THỨ TỰ TRIỂN KHAI BẮT BUỘC — PC-trước/Muse-sau: store +
  receiver trên PC nâng TRƯỚC, chỉ sau đó mới nâng outbox phía
  Muse và cho gửi tin v4 (hai lần triển khai riêng, không có tính
  nguyên tử). ROLLBACK: phía Muse về bản cũ TRƯỚC (outbox cũ
  không gửi tin v4 nữa), rồi mới rollback PC; KHÔNG rollback PC
  trong khi outbox mới vẫn đang gửi tin v4. Nếu PC bắt buộc
  rollback gấp trong khi phía Muse còn mới thì outbox GIỮ dòng v4
  lại theo D1(f) (xem flush) cho tới khi PC xong.
- Tín hiệu "đang trả lời" (v0.6.0, T3h): worker chat ghi 1 dòng
  ``kind=typing`` vào outbox (``enqueue_typing`` / CLI ``--typing``)
  rồi flush — flush POST ``/v1/center/<account>/typing`` {room,
  started_at} qua receiver (chung gioi han 1 request/2s/tai khoan).
  Worker KHONG goi HTTP truc tiep — chi qua outbox nhu moi dong
  khac (cho hub 200 moi tien con tro).
- CẤM in secret, CẤM log nội dung việc/tin. Log mỗi lần flush: số
  dòng đã gửi, con trỏ trước->sau (chỉ task_id/msg_id/client_key
  dạng rút gọn trong log chi tiết — xem ``short_id``).
"""

from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import center_fetcher
import fetcher
from muse_common import (
    append_jsonl,
    atomic_write_bytes,
    atomic_write_json,
    ensure_dir,
    epoch_to_iso,
    iso_to_epoch,
    now_epoch,
    now_iso,
    read_json,
    read_jsonl,
    short_id,
)
from shared import ids

OUTBOX_FILENAME = "center_outbox.jsonl"
FLUSH_TIMEOUT_SECONDS = 15  # như fetcher/syncer
AUTH_FAILURE_ALERT_AFTER = 3  # SUY LUẬN, theo mẫu fetcher bot
# (Fix gộp 21/11, §4.2 mục 7 — N-S1) Tin cảnh báo: TTL 30 phút
# (dòng alert quá 30 phút chưa đẩy thì flush bỏ, không gửi muộn);
# cooldown dedup DM 30 phút/đợt/loại alert/tài khoản.
ALERT_TTL_SECONDS = 1800
BACKOFF_START_SECONDS = 10  # cho lui khi 5xx/transport (goi giam tac 28/11)
BACKOFF_MAX_SECONDS = 60
# (Bac 0 mo rong, 04/12/2026) Gian nhip gui: receiver gioi han
# 1 request/2 giay/tai khoan; day lien tiep khong gian cach tu gay
# 429 (do that: 30 dong ton mat 435 giay, ~50% request tu gay 429).
# Gian 2,1 giay/dong (2 giay gioi han + 0,1 bien): 30 dong/45 giay,
# 0 lan 429. Moc POST gan nhat luu ben trong file trang thai outbox
# (truong last_post_epoch) de nhip gian dung ca khi nhieu duong goi
# flush xen ke.
PACE_SECONDS = 2.1
# Dong typing qua tuoi nay thi bo (tin hieu ephemereal, giao dien chi
# hien 90 giay): khong de dong typing ton chan tin that xep sau.
TYPING_TTL_SECONDS = 10
ALERT_COOLDOWN_SECONDS = 1800
ALERT_DM_CAP_SECONDS = 6 * 3600  # tran cung 1 DM/loai/tai khoan/6 gio
ALERT_LEVELS = ("serious", "all", "off")
DEFAULT_ALERT_LEVEL = "serious"
SERIOUS_CAP_STUCK_SECONDS = 3600  # muc serious: cap_stuck >60 phut moi DM
ALERT_KINDS = ("cap_stuck", "auth", "wake_no_ack", "token_budget",
               "heartbeat_stale", "heartbeat_gap")
MAX_BODY_LEN = 5000  # tin nhắn ≤ 5.000 ký tự Unicode (GC-19)
MAX_NOTE_LEN = 5000  # note ≤ 5.000 ký tự Unicode (GC-19)
# (FIXL giai doan 1, 22/11 — Q-FIXL-06/Q-FIXL-13)
# Dead-letter: 1 file chung, giu 30 ngay, toi da 1000 dong.
DEAD_LETTER_FILENAME = "center_outbox_dead.jsonl"
DEAD_LETTER_MAX_LINES = 1000
DEAD_LETTER_KEEP_SECONDS = 30 * 24 * 3600
# (C-7, 22/11) Ma 403 vinh vien tren dong TIN NHAN: hub tra cac ma
# nay khi tin khong the gui duoc voi trang thai hien tai (phong cam,
# tat thao luan, nguoi nhan khong tham gia). Flush bo dong + ghi
# dead-letter thay vi giu lai thu vo han. KHONG gom
# "not_participating" (FIXL §6.1 giu lai vi tai khoan co the tham
# gia lai).
C7_DROP_MESSAGE_ERRORS = ("room_forbidden", "discussion_disabled",
                         "to_account_not_participating")
# Bo dem A2: N=3 dong cung viec bi bo trong X=60 phut thi bao 1 lan.
TRANSITION_DROP_ALERT_AFTER = 3
TRANSITION_DROP_WINDOW_SECONDS = 3600
FILE_ID_RE = re.compile(r"^f-[0-9a-f]{12}$")  # v0.2.5 (giong store hub)
# Phong (v0.3.0, T3c): "chung" hoac "dm:<account_id>" (mau
# account_id nhu store hub — chi kiem tra mau, quyen phong do hub
# kiem tra luc POST; bao-cao LUON o khung chung (P5)).
ROOM_RE = re.compile(r"^(chung|dm:[a-z0-9][a-z0-9-]{0,31})$")
ROOM_CHUNG = "chung"
# (v0.6.0, T3l — D1(j)) to_account danh sach toi da 5 nguoi
# (tran MAX_MENTIONS cua hub); chuoi cu chap nhan nhu danh sach
# 1 nguoi, van kiem tra mau account_id nhu hub.
TO_ACCOUNT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
MAX_TO_ACCOUNT = 5

TASK_STATUSES = ("moi", "da-nhan", "dang-lam", "da-bao-xong",
                 "da-xac-nhan", "huy")
# Tin phía Muse được gửi tay: giao-viec CHỈ hub tự sinh (NS-18).
POSTABLE_MESSAGE_KINDS = ("hoi", "bao-cao")


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, account_id, detail):
    print("ALERT kind=%s account=%s detail=%s"
          % (kind, account_id, detail), flush=True)


def _new_client_key():
    return str(uuid.uuid4())


def _new_msg_id():
    return "m-" + secrets.token_hex(6)


def outbox_path(root):
    return ensure_dir(Path(root)) / OUTBOX_FILENAME


def validate_status_row(row):
    """Kiểm tra 1 dòng outbox đổi trạng thái; trả về list lỗi."""
    errors = []
    if not isinstance(row, dict):
        return ["dòng outbox phải là dict"]
    if row.get("kind") != "status":
        errors.append("kind phải là 'status'")
    if not isinstance(row.get("task_id"), str) or not row.get("task_id"):
        errors.append("task_id phải là chuỗi không rỗng")
    if row.get("to_status") not in TASK_STATUSES:
        errors.append("to_status phải là một trong %s" % (TASK_STATUSES,))
    if not isinstance(row.get("client_key"), str) or not row.get("client_key"):
        errors.append("client_key phải là chuỗi không rỗng")
    note = row.get("note")
    if note is not None and (
            not isinstance(note, str) or len(note) > MAX_NOTE_LEN):
        errors.append("note phải là chuỗi ≤ %d ký tự" % MAX_NOTE_LEN)
    return errors


def validate_message_row(row):
    """Kiểm tra 1 dòng outbox gửi tin; trả về list lỗi.

    (v0.2.5) Tin kem file: body được rỗng khi có file_id; tin vừa
    không body vừa không file -> lỗi. file_id (nếu có) phải đúng mẫu
    f- + 12 hex (mẫu của store hub).

    (NS-L3, AUDIT-V060 §2) Danh sách rỗng ``[]`` = gửi chung:
    chuẩn hóa về ``None`` ngay tại điểm vào (sửa trực tiếp trên
    ``row``) để dòng ghi ra outbox mang ``None``, không mang ``[]``.
    KHÔNG sửa trong hàm chuẩn hóa phía store — receiver dùng
    ``None`` làm tín hiệu lỗi ở đường kiểm tra ``to_account``."""
    errors = []
    if not isinstance(row, dict):
        return ["dòng outbox phải là dict"]
    if row.get("to_account") == []:
        row["to_account"] = None
    if row.get("kind") not in POSTABLE_MESSAGE_KINDS:
        errors.append("kind phải là một trong %s"
                      % (POSTABLE_MESSAGE_KINDS,))
    if not isinstance(row.get("msg_id"), str) or not row.get("msg_id"):
        errors.append("msg_id phải là chuỗi không rỗng")
    body = row.get("body")
    file_id = row.get("file_id")
    if not isinstance(body, str):
        errors.append("body phải là chuỗi")
    elif len(body) > MAX_BODY_LEN:
        errors.append("body phải ≤ %d ký tự" % MAX_BODY_LEN)
    elif not body and file_id is None:
        errors.append("body trống mà không có file_id")
    if file_id is not None and (
            not isinstance(file_id, str)
            or not FILE_ID_RE.match(file_id)):
        errors.append("file_id phải đúng mẫu f- + 12 ký tự hex")
    task_id = row.get("task_id")
    if task_id is not None and not isinstance(task_id, str):
        errors.append("task_id phải là chuỗi hoặc null")
    # (v0.6.0, T3l — D1(j)) to_account: None, chuoi cu (1 nguoi)
    # hoac danh sach v4 toi da 5 nguoi, tung phan tu khop mau
    # account_id. Qua 5 -> loi ngay luc ghi outbox (khong doi
    # toi khi day).
    to_account = row.get("to_account")
    if to_account is not None:
        if isinstance(to_account, str):
            if not TO_ACCOUNT_RE.match(to_account):
                errors.append("to_account phải khớp mẫu account_id")
        elif isinstance(to_account, list):
            if len(to_account) > MAX_TO_ACCOUNT:
                errors.append("to_account tối đa %d tài khoản"
                              % MAX_TO_ACCOUNT)
            for item in to_account:
                if not isinstance(item, str) \
                        or not TO_ACCOUNT_RE.match(item):
                    errors.append(
                        "to_account phải là danh sách account_id "
                        "hợp lệ")
                    break
        else:
            errors.append(
                "to_account phải là chuỗi, danh sách hoặc null")
    room = row.get("room")
    if room is not None and (
            not isinstance(room, str) or not ROOM_RE.match(room)):
        errors.append("room phải là 'chung' hoặc 'dm:<account_id>'")
    if row.get("kind") == "bao-cao" and room not in (None, ROOM_CHUNG):
        errors.append("bao-cao chỉ ở khung chung (P5)")
    # (Fix gộp 21/11, §4.2 mục 7) Dòng cảnh báo mang trường "alert"
    # (cap_stuck/auth/wake_no_ack); giá trị khác -> lỗi ngay lúc ghi.
    alert = row.get("alert")
    if alert is not None and alert not in ALERT_KINDS:
        errors.append("alert phải là một trong %s" % (ALERT_KINDS,))
    return errors


def _dedupe_client_key(dedupe_key):
    import hashlib
    return "dk-" + hashlib.sha256(
        str(dedupe_key).encode("utf-8")).hexdigest()[:32]


def enqueue_status(root, account_id, task_id, to_status, note=None,
                   client_key=None, dedupe_key=None, wake_id=None):
    """Ghi thêm 1 dòng đổi trạng thái vào outbox (append + fsync, 600).
    Raise ValueError nếu dòng không hợp lệ. Trả về dòng đã ghi.

    (Sua 28/11) Moi duong doi trang thai deu co khoa chong trung:
    dedupe_key mac dinh theo task+account+to_status+wake_id; gui
    lai cung khoa tra dong cu, khong append trung."""
    ids.validate_bot_id(account_id)
    if dedupe_key is None:
        dedupe_key = "status:%s:%s:%s:%s" % (
            account_id, task_id, to_status, wake_id or "")
    row = {
        "kind": "status",
        "account_id": account_id,
        "task_id": task_id,
        "to_status": to_status,
        "note": note,
        "client_key": client_key or _dedupe_client_key(dedupe_key),
        "dedupe_key": dedupe_key,
        "created_at": now_iso(),
    }
    errors = validate_status_row(row)
    if errors:
        raise ValueError("dòng outbox không hợp lệ: %s" % "; ".join(errors))
    existing, _t, _s = read_outbox(root)
    for _n, old_row in existing:
        if isinstance(old_row, dict) and old_row.get("kind") == "status" \
                and old_row.get("client_key") == row["client_key"]:
            return old_row
    append_jsonl(outbox_path(root), row, mode=0o600)
    return row


def snapshot_hash(seqs):
    """Bam chuan cua snapshot seqs (cung cong thuc voi
    ``center_chat_brief.chat_snapshot_hash``)."""
    import hashlib
    return hashlib.sha256(
        ",".join(str(x) for x in sorted(int(x) for x in seqs)).encode()
    ).hexdigest()[:16]


def snapshot_dedupe_key(account_id, room, seqs, part=1):
    """Khoa chong trung chuan sinh tu snapshot: moi duong gui tra
    loi cung snapshot phai dung khoa nay, khong tu che khoa rieng
    (su co 21:42/21:45 ngay 04/12/2026: hai duong gui dung hai khoa
    khac nhau nen sinh hai cau tra loi)."""
    return "chat:%s:%s:%s:%d" % (
        account_id, room or "chung", snapshot_hash(seqs), int(part))


def _snapshot_base_key(account_id, room, seqs):
    return "chat:%s:%s:%s:" % (
        account_id, room or "chung", snapshot_hash(seqs))


def _read_chat_marker(root, account_id, room):
    """Doc moc da tra loi + handled_seqs truc tiep tu file trang
    thai chat (khong import dispatcher de tranh import vong)."""
    data = read_json(
        Path(root) / "center_chat_state" / ("%s.json" % account_id))
    marker = 0
    handled = set()
    if isinstance(data, dict):
        entry = (data.get("rooms") or {}).get(room or "chung")
        if isinstance(entry, dict):
            value = entry.get("replied_up_to_seq")
            if isinstance(value, int) and not isinstance(value, bool):
                marker = value
            values = entry.get("handled_seqs")
            if isinstance(values, list):
                handled = {
                    v for v in values
                    if isinstance(v, int) and not isinstance(v, bool)}
    return marker, handled


def _guard_snapshot_send(root, account_id, room, seqs, wake_id,
                         part):
    """Kiem tra quyen so huu snapshot truoc khi ghi outbox (goi
    trong khoa trang thai chat). Snapshot da tra loi, hoac claim
    phong dang thuoc luot khac, thi raise ValueError — duong gui
    tay cung bi chan nhu duong worker. Tra ve dong outbox da co
    neu snapshot da co duong gui so huu (cung khoa chuan phan 1),
    nguoc lai None."""
    marker, handled = _read_chat_marker(root, account_id, room)
    if marker >= max(seqs) or set(seqs).issubset(handled):
        raise ValueError(
            "snapshot %s phong %s da duoc tra loi (moc %d) — "
            "khong gui lai" % (seqs, room or "chung", marker))
    import center_claims
    holder = center_claims.holder_of(
        root, account_id, center_claims.chat_room_key(room or "chung"))
    if holder is not None and holder.get("wake_id") is not None \
            and wake_id != holder.get("wake_id"):
        raise ValueError(
            "snapshot phong %s dang thuoc luot gui khac — "
            "khong gui song song" % (room or "chung",))
    base_key = _snapshot_base_key(account_id, room, seqs)
    existing, _t, _s = read_outbox(root)
    for _n, old_row in existing:
        if not isinstance(old_row, dict):
            continue
        if old_row.get("account_id") != account_id:
            continue
        old_key = str(old_row.get("dedupe_key") or "")
        if not old_key.startswith(base_key):
            continue
        old_part = old_key[len(base_key):]
        if int(part) == 1 and old_part == "1":
            return old_row
        if int(part) > 1 and old_part == str(int(part)):
            return old_row
    return None


def enqueue_message(root, account_id, kind, body, task_id=None,
                    to_account=None, msg_id=None, file_id=None,
                    room=None, alert=None, dedupe_key=None,
                    snapshot_seqs=None, wake_id=None,
                    snapshot_part=1):
    """Ghi thêm 1 dòng gửi tin vào outbox. Raise ValueError nếu dòng
    không hợp lệ (kể cả kind=giao-viec — CẤM gửi tay). Trả về dòng.

    (Fix gộp 21/11, §4.2 mục 7) ``alert`` (cap_stuck/auth/
    wake_no_ack): dòng cảnh báo cho dispatcher/fetcher dùng — kind="hoi",
    room="dm:<account_id>" của tài khoản đang kẹt, không task_id,
    body không chứa "@" (store tự tách mentions từ body). Dòng đã
    có sẵn ``created_at`` ISO để flush tính tuổi (TTL 30 phút).

    (v0.2.5) ``file_id``: file da tai len hub truoc (qua
    center_files.upload_file) — tin kem file di qua outbox nhu tin
    thuong, dedupe theo ``msg_id``. Body duoc rong khi co file_id.

    (v0.3.0, T3c) ``room``: phong gui tin toi ("chung" mac dinh
    hoac "dm:<account_id>"); bao-cao LUON o khung chung (P5) nen
    khong truyen room cho bao-cao. Worker tra loi tin trong phong
    nao thi gui ``room`` cua phong do (lay tu ban ghi tin da keo
    ve). ``mentions`` KHONG gui trong body — may chu tu tach luc
    ghi (T3d).

    (v0.6.0, T3l) ``to_account``: danh sach v4 toi da 5 nguoi
    (ben ghi moi LUON ghi danh sach); chuoi cu van chap nhan nhu
    danh sach 1 nguoi. Qua 5 hoac phan tu sai mau -> ValueError
    ngay luc ghi outbox.

    (NS-L3, AUDIT-V060 §2) Danh sach rong ``[]`` = gui chung:
    chuan hoa ve ``None`` ngay tai diem vao (truoc khi lap dong
    va kiem tra) de dong ghi ra outbox mang ``None``."""
    ids.validate_bot_id(account_id)
    if to_account == []:
        to_account = None
    row = {
        "kind": kind,
        "account_id": account_id,
        "msg_id": msg_id or _new_msg_id(),
        "to_account": to_account,
        "task_id": task_id,
        "body": body,
        "file_id": file_id,
        "room": room,
        "created_at": now_iso(),
    }
    if alert is not None:
        row["alert"] = alert
    errors = validate_message_row(row)
    if errors:
        raise ValueError("dòng outbox không hợp lệ: %s" % "; ".join(errors))
    seqs = None
    if snapshot_seqs is not None:
        seqs = sorted({
            int(s) for s in snapshot_seqs
            if isinstance(s, int) and not isinstance(s, bool)})
        if not seqs:
            raise ValueError("snapshot_seqs rong — khong gui")
        row["snapshot_seqs"] = seqs
        # Khoa chuan tu snapshot cho duong tra loi; duong bien nhan
        # giu khoa rieng cua no nhung van qua kiem tra moc/claim.
        if dedupe_key is None or str(dedupe_key).startswith("chat:"):
            dedupe_key = snapshot_dedupe_key(
                account_id, room, seqs, part=snapshot_part)
    if dedupe_key:
        row["dedupe_key"] = dedupe_key
        # (Dot 1, 28/11) Khoa chong trung theo snapshot: cung
        # dedupe_key -> cung msg_id; dong da co thi tra dong cu,
        # khong append trung (may ao bi thay giua enqueue va ghi
        # moc khong sinh cau tra loi thu hai).
        import hashlib
        # (Sua 28/11 21:53) Hub chi nhan m-+12 hex; ban 24 hex bi
        # tu choi bad_msg_id (dong 591 live). 12 hex du xac dinh
        # theo khoa, trung dinh dang duong khong khoa.
        row["msg_id"] = "m-" + hashlib.sha256(
            dedupe_key.encode("utf-8")).hexdigest()[:12]

    def _append_guarded():
        if seqs is not None:
            owned = _guard_snapshot_send(
                root, account_id, room, seqs, wake_id, snapshot_part)
            if owned is not None:
                return owned
        if dedupe_key:
            existing, _t, _s = read_outbox(root)
            for _n, old_row in existing:
                if isinstance(old_row, dict) and old_row.get("msg_id") == row["msg_id"]:
                    return old_row
        append_jsonl(outbox_path(root), row, mode=0o600)
        return row

    if seqs is not None:
        # Kiem tra moc/claim va append trong cung mot lan giu khoa
        # trang thai chat: hai duong gui tranh cung snapshot thi
        # chi mot duong ghi duoc dong (05/12, su co 04/12).
        import center_state_lock
        with center_state_lock.chat_state_lock(root, account_id):
            return _append_guarded()
    return _append_guarded()


def validate_typing_row(row):
    """Kiểm tra 1 dòng outbox tín hiệu typing; trả về list lỗi."""
    errors = []
    if not isinstance(row, dict):
        return ["dòng outbox phải là dict"]
    if row.get("kind") != "typing":
        errors.append("kind phải là 'typing'")
    if not isinstance(row.get("account_id"), str) \
            or not row.get("account_id"):
        errors.append("account_id phải là chuỗi không rỗng")
    room = row.get("room")
    if not isinstance(room, str) or not ROOM_RE.match(room):
        errors.append("room phải là 'chung' hoặc 'dm:<account_id>'")
    started_at = row.get("started_at")
    if isinstance(started_at, bool) \
            or not isinstance(started_at, (int, float)) \
            or started_at <= 0:
        errors.append("started_at phải là epoch giây > 0")
    return errors


def enqueue_typing(root, account_id, room, started_at=None,
                   dedupe_key=None):
    """Ghi thêm 1 dòng tín hiệu "đang trả lời" vào outbox (v0.6.0,
    T3h). 1 tín hiệu/lượt trả lời, sau khi worker chat giữ chỗ xong.
    Raise ValueError nếu dòng không hợp lệ. Trả về dòng đã ghi.

    (Sua 28/11) dedupe_key theo phong+seq lon nhat: typing gui som
    boi dispatcher va typing cua worker cung khoa thi chi 1 dong."""
    ids.validate_bot_id(account_id)
    row = {
        "kind": "typing",
        "account_id": account_id,
        "room": room,
        "started_at": started_at if started_at is not None
        else now_epoch(),
        "created_at": now_iso(),
    }
    if dedupe_key:
        row["dedupe_key"] = dedupe_key
    errors = validate_typing_row(row)
    if errors:
        raise ValueError("dòng outbox không hợp lệ: %s" % "; ".join(errors))
    if dedupe_key:
        existing, _t, _s = read_outbox(root)
        for _n, old_row in existing:
            if isinstance(old_row, dict) \
                    and old_row.get("kind") == "typing" \
                    and old_row.get("dedupe_key") == dedupe_key:
                return old_row
    append_jsonl(outbox_path(root), row, mode=0o600)
    return row


def _report_done_rounds(root, account_id, task_id):
    """Quet cac vong bao-xong da ghi cho (account, task).

    Tra ve dict {so_vong: {"key": dedupe_key, "max_line": int}}.
    Khoa cu khong hau to (truoc ban sua 07/12/2026) tinh la vong 1.
    Khoa khong dung dang chuan (vd khoa tay ":vong2" dung o
    seq 5156) duoc bo qua — chung la khoa rieng, khong va cham
    voi khoa ":vN" nen khong anh huong viec dem vong."""
    base = "report-done:%s:%s" % (account_id, task_id)
    rounds = {}
    rows, _total, _corrupt = read_outbox(root)
    for line_no, row in rows:
        if not isinstance(row, dict):
            continue
        key = str(row.get("dedupe_key") or "")
        if key == base:
            number, canonical = 1, base
        elif key.startswith(base + ":v"):
            suffix = key[len(base) + 2:]
            if not suffix.isdigit():
                continue
            number, canonical = int(suffix), key
        else:
            continue
        entry = rounds.get(number)
        if entry is None or line_no > entry["max_line"]:
            rounds[number] = {"key": canonical, "max_line": line_no}
    return rounds


def _report_done_dedupe_key(root, account_id, task_id):
    """Khoa chong trung bao-xong theo vong (07/12/2026, sua khoa
    co dinh nuot vong 2 — seq 5156, muse-buikhatnhu).

    Moi vong bao la mot khoa rieng:
    ``report-done:<tai khoan>:<ma viec>:v<N>``. Vong 2 co cung
    noi dung phieu voi vong 1 van phai qua (chung cu that:
    seq 5151 ghi "noi dung phieu khong doi") nen chi bam noi
    dung bao cao la KHONG du — phai danh so vong.

    Goi lai cung vong khi dong vong do CHUA day len hub (dong
    nam sau con tro day) thi TAI DUNG khoa vong do: goi lai
    truoc khi day chi la thu lai, khong phai vong moi — vong
    moi chi co sau khi vong truoc da len hub va viec bi tra
    lai (tra lai tren hub doi vong truoc phai toi hub truoc).
    Nho vay tinh idempotent goi-lai-cung-vong (28/11) van
    giu nguyen: goi report_done 2 lan lien nhau (chua flush)
    tra ve cung msg_id, khong ghi dong moi."""
    base = "report-done:%s:%s" % (account_id, task_id)
    rounds = _report_done_rounds(root, account_id, task_id)
    if not rounds:
        return base + ":v1"
    latest = max(rounds)
    cursor = load_cursor(_cursor_path(root, account_id))["line"]
    if rounds[latest]["max_line"] > cursor:
        return rounds[latest]["key"]
    return base + ":v%d" % (latest + 1)


def report_done(root, account_id, task_id, report_body, note=None,
                to_account=None, file_id=None, wake_id=None):
    """Báo xong thật (doc 10 §6.4 + V3-GC-01): ghi LIỀN NHAU trong
    cùng lượt outbox — dòng đổi trạng thái ``da-bao-xong`` trước,
    dòng tin ``bao-cao`` gắn ``task_id`` ngay sau. Trả về
    (status_row, message_row).

    (v0.2.5) ``file_id``: dinh kem file vao tin bao-cao (file phai
    tai len hub truoc).

    (07/12/2026) Khoa chong trung theo vong
    (``_report_done_dedupe_key``): moi vong bao mot khoa
    ``report-done:<acc>:<task>:v<N>`` — vong sau khong bi khoa
    vong truoc chan nua; goi lai cung vong truoc khi day thi
    tai dung khoa cu (khong sinh bao cao trung)."""
    dedupe_key = _report_done_dedupe_key(root, account_id, task_id)
    status_row = enqueue_status(
        root, account_id, task_id, "da-bao-xong", note=note,
        dedupe_key=dedupe_key,
        wake_id=wake_id)
    message_row = enqueue_message(
        root, account_id, "bao-cao", report_body, task_id=task_id,
        to_account=to_account, file_id=file_id,
        dedupe_key=dedupe_key)
    return status_row, message_row


def read_outbox(root):
    """Đọc outbox: trả về (rows, total_lines, corrupt).

    ``rows`` là list ``(line_no, row)`` với ``line_no`` đếm từ 1 theo
    DÒNG VẬT LÝ trong file (kể cả dòng hỏng) — flush dùng số dòng
    này làm cursor nên phải ổn định.

    (Tin cay 02/12, diem 4) ``corrupt`` la list dong hong tho kem
    so dong: moi phan tu ``{"line_no": N, "raw": <chuoi tho hoac
    None>, "reason": "invalid_json"|"not_dict"|"invalid_utf8"}``
    (dong ``invalid_utf8`` co them ``"raw_b64"`` giu nguyen byte
    goc). Truoc day phan tu thu ba la so dem ``skipped``; gio
    ``len(corrupt)`` la so dem do. Noi goi chi bo qua phan tu thu
    ba (enqueue, brief) khong anh huong. Dong trong khong tinh
    la hong. File chua byte UTF-8 hong (ghi rach giua ky tu nhieu
    byte) van doc duoc tung dong: dong doc duoc xu ly binh thuong,
    dong khong doc duoc vao ``corrupt`` thay vi lam ca file vo hinh.
    """
    path = Path(root) / OUTBOX_FILENAME
    try:
        data = path.read_bytes()
    except OSError:
        return [], 0, []
    rows = []
    corrupt = []
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        segments = data.split(b"\n")
        if data.endswith(b"\n"):
            segments.pop()
        total = len(segments)
        for line_no, segment in enumerate(segments, 1):
            if segment.endswith(b"\r"):
                segment = segment[:-1]
            try:
                line = segment.decode("utf-8")
            except UnicodeDecodeError:
                corrupt.append({
                    "line_no": line_no,
                    "raw": None,
                    "reason": "invalid_utf8",
                    "raw_b64": base64.b64encode(segment).decode("ascii"),
                })
                continue
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                corrupt.append({"line_no": line_no, "raw": line,
                                "reason": "invalid_json"})
                continue
            if not isinstance(row, dict):
                corrupt.append({"line_no": line_no, "raw": line,
                                "reason": "not_dict"})
                continue
            rows.append((line_no, row))
        return rows, total, corrupt
    total = len(lines)
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            corrupt.append({"line_no": line_no, "raw": line,
                            "reason": "invalid_json"})
            continue
        if not isinstance(row, dict):
            corrupt.append({"line_no": line_no, "raw": line,
                            "reason": "not_dict"})
            continue
        rows.append((line_no, row))
    return rows, total, corrupt


def _cursor_path(root, account_id):
    return Path(root) / "center_outbox_cursors" / ("%s.json" % account_id)


def load_cursor(path):
    """Đọc cursor outbox: {"line": N}. File thiếu/hỏng -> line 0."""
    data = read_json(path)
    if isinstance(data, dict):
        line = data.get("line")
        if isinstance(line, int) and not isinstance(line, bool) and line >= 0:
            return {"line": line}
    return {"line": 0}


def save_cursor(path, line):
    current = load_cursor(path).get("line", 0)
    atomic_write_json(path, {"line": max(int(current), int(line))})


def _outbox_state_path(root, account_id):
    return Path(root) / "center_outbox_state" / ("%s.json" % account_id)


def _load_failure_state(root, account_id):
    data = read_json(_outbox_state_path(root, account_id))
    if isinstance(data, dict):
        return data
    return {"consec_auth_failures": 0, "alerted": False}


def _save_failure_state(root, account_id, state):
    atomic_write_json(_outbox_state_path(root, account_id), state)


def _auth_hint(status, body):
    """Hint chan doan theo ma + body (FIXL §6.1).

    401 -> kiem tra ma bi mat; 403 not_participating -> kiem tra co
    tham gia; 403 khac (fail-open, van dem) -> kiem tra ma bi mat
    hoac phan quyen tai khoan. Hint cu sai lech (do ma bi mat) da
    bi xoa khoi moi duong.
    """
    if status == 401:
        return "kiểm tra mã bí mật"
    if isinstance(body, dict) and body.get("error") == "not_participating":
        return "kiểm tra cờ tham gia"
    return "kiểm tra mã bí mật hoặc phân quyền tài khoản"


def _note_auth_failure(root, account_id, log_fn, alert_fn,
                       status=None, body=None, count=True):
    """Dem loi xac thuc theo chu ky flush (FIXL §6.1).

    ``count=True`` (mac dinh, tuong thich nguoc): tang
    ``consec_auth_failures``, du 3 chu ky thi bao 1 lan qua
    ``alert_fn`` roi im do co ``alerted``. ``count=False`` (chi
    dung cho 403 ``not_participating``): chi ghi 1 dong log kem
    hint, khong tang bo dem, khong cham co ``alerted``, khong goi
    ``alert_fn``.
    """
    hint = _auth_hint(status, body)
    if not count:
        log_fn("center_outbox account=%s: 403 not_participating, "
               "khong dem loi ma (hint: %s)" % (account_id, hint))
        return
    state = _load_failure_state(root, account_id)
    failures = int(state.get("consec_auth_failures") or 0) + 1
    state["consec_auth_failures"] = failures
    if failures >= AUTH_FAILURE_ALERT_AFTER and not state.get("alerted"):
        state["alerted"] = True
        alert_fn(
            "center_outbox_auth_failure",
            account_id,
            {"consec_cycles": failures, "hint": hint},
        )
    _save_failure_state(root, account_id, state)
    log_fn("center_outbox account=%s: 401/403 chu ky lien tiep=%d "
           "(hint: %s)" % (account_id, failures, hint))


def _reset_auth_state(root, account_id):
    """Reset 2 truong loi ma; GIU NGUYEN ``dropped_by_task`` (FIXL).

    (Truoc day ham ghi de toan bo file bang 2 truong, xoa moc dem
    A2 ngay sau lan day 200 dau tien.)
    """
    state = _load_failure_state(root, account_id)
    if state.get("consec_auth_failures") or state.get("alerted"):
        state["consec_auth_failures"] = 0
        state["alerted"] = False
        _save_failure_state(root, account_id, state)


def _backoff_wait_seconds(root, account_id):
    """So giay con phai cho truoc khi duoc POST lai (0 = duoc day)."""
    state = _load_failure_state(root, account_id)
    until = state.get("backoff_until")
    if isinstance(until, (int, float)) and not isinstance(until, bool):
        return max(0.0, float(until) - float(now_epoch()))
    return 0.0


def _note_backoff(root, account_id):
    """429/5xx/transport: tang dem lien tiep, dat moc cho lui.

    Cho lui 10 -> 20 -> 40 -> 60 giay (tran 60). Ghi vao cung file
    trang thai outbox, giu nguyen cac truong loi ma/dropped_by_task.
    """
    state = _load_failure_state(root, account_id)
    count = int(state.get("backoff_consecutive") or 0) + 1
    delay = min(BACKOFF_MAX_SECONDS,
                BACKOFF_START_SECONDS * (2 ** (count - 1)))
    state["backoff_consecutive"] = count
    state["backoff_until"] = float(now_epoch()) + delay
    _save_failure_state(root, account_id, state)
    return delay


def _reset_backoff(root, account_id):
    state = _load_failure_state(root, account_id)
    if state.get("backoff_consecutive") or state.get("backoff_until"):
        state["backoff_consecutive"] = 0
        state["backoff_until"] = None
        _save_failure_state(root, account_id, state)


def _pace_sleep(seconds):
    """Cho gian nhip gui (tach rieng de test tiem dong ho gia)."""
    import time as _time

    _time.sleep(max(0.0, float(seconds)))


def _pace_wait_seconds(root, account_id):
    """So giay con phai cho de du gian nhip 2,1 giay/dong (0 = duoc
    POST ngay). Moc POST gan nhat doc tu file trang thai outbox."""
    state = _load_failure_state(root, account_id)
    last = state.get("last_post_epoch")
    if isinstance(last, (int, float)) and not isinstance(last, bool):
        return max(0.0, float(last) + PACE_SECONDS - float(now_epoch()))
    return 0.0


def _note_post_attempt(root, account_id, epoch):
    """Ghi moc POST gan nhat (moi lan POST bat ke ket qua: receiver
    dem request khi toi noi; loi transport ghi moc la than trong,
    chi lam cham them toi da 2,1 giay)."""
    state = _load_failure_state(root, account_id)
    state["last_post_epoch"] = float(epoch)
    _save_failure_state(root, account_id, state)


def _note_rate_limited(root, account_id, retry_after):
    """429: cho dung thoi gian receiver yeu cau (Retry-After), khong
    leo thang nhu loi 5xx. Thieu/khong hop le thi cho 1 nhip gian.
    Tran BACKOFF_MAX_SECONDS de header la khong khoa hang cho mai."""
    delay = PACE_SECONDS
    if isinstance(retry_after, (int, float)) \
            and not isinstance(retry_after, bool) and retry_after > 0:
        delay = min(float(retry_after), float(BACKOFF_MAX_SECONDS))
    state = _load_failure_state(root, account_id)
    state["backoff_until"] = float(now_epoch()) + delay
    _save_failure_state(root, account_id, state)
    return delay


def _dead_letter_path(root):
    return Path(root) / DEAD_LETTER_FILENAME


def dead_letter_msg_ids(root, account_id=None):
    """(28/11 21:53) Tap msg_id da vao dead-letter (tin da chet):
    ghi moc da tra loi phai kiem tra tap nay, tranh ghi moc khi
    cau tra loi khong toi hub."""
    entries, _skipped = read_jsonl(_dead_letter_path(root))
    out = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if account_id and entry.get("account_id") not in (None, account_id):
            continue
        msg_id = entry.get("msg_id")
        if isinstance(msg_id, str) and msg_id:
            out.add(msg_id)
    return out


def _trim_dead_letter_locked(path):
    """Cat file dead-letter trong cung lan giu khoa (G4, FIXL §6.2).

    Giu dong trong 30 ngay, toi da 1000 dong moi nhat. Chi goi khi
    da giu khoa flock cua file dead-letter. Dong khong doc duoc
    thoi gian thi giu lai (khong xoa du lieu khong xac dinh duoc).
    """
    entries, _skipped = read_jsonl(path)
    now = now_epoch()
    kept = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        dropped = entry.get("dropped_at")
        epoch = iso_to_epoch(dropped) if isinstance(dropped, str) else None
        if epoch is not None and now - epoch > DEAD_LETTER_KEEP_SECONDS:
            continue
        kept.append(entry)
    kept = kept[-DEAD_LETTER_MAX_LINES:]
    if len(kept) != len(entries):
        data = "".join(
            json.dumps(item, ensure_ascii=False) + "\n" for item in kept
        ).encode("utf-8")
        atomic_write_bytes(path, data, mode=0o600)


def write_dead_letter(root, account_id, line_no, row, http_status,
                      reason, hub_error=None, hub_body=None,
                      raw=None, raw_b64=None):
    """Ghi 1 dong vao file dead-letter chung (FIXL §6.2, Q-FIXL-06).

    1 helper duy nhat ghi file ``<root>/center_outbox_dead.jsonl``
    (ghi ro ``account_id`` tung dong, quyen 600 = chi chu nhan
    xem). Giu 1 khoa flock tren file ``.lock`` trong suot append +
    cat (G4: duong cat chung khoa voi duong ghi). Khong co bo nho
    dem trong bo nho nen khong can dong bo lai cache sau khi cat.

    (Tin cay 02/12, diem 4) Dong hong khong doc duoc JSON thi
    ``row`` la None va dong tho goc luu o ``raw`` (chuoi) hoac
    ``raw_b64`` (byte khong doc duoc UTF-8, ma hoa base64) de
    con khoi phuc tay; file dead-letter quyen 600 nhu outbox.
    Raw chi vao file dead-letter, khong bao gio vao log.
    """
    entry = {
        "line_no": line_no,
        "task_id": row.get("task_id") if isinstance(row, dict) else None,
        "to_status": row.get("to_status")
        if isinstance(row, dict) else None,
        "kind": row.get("kind") if isinstance(row, dict) else None,
        "msg_id": row.get("msg_id") if isinstance(row, dict) else None,
        "dedupe_key": row.get("dedupe_key")
        if isinstance(row, dict) else None,
        "http_status": http_status,
        "reason": reason,
        "hub_error": hub_error,
        "hub_body": hub_body if isinstance(hub_body, dict) else None,
        "raw": raw if isinstance(raw, str) else None,
        "raw_b64": raw_b64 if isinstance(raw_b64, str) else None,
        "dropped_at": now_iso(),
        "account_id": account_id,
    }
    path = _dead_letter_path(root)
    ensure_dir(path.parent)
    lock_path = Path(str(path) + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            append_jsonl(path, entry)
            _trim_dead_letter_locked(path)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return entry


def _record_transition_drop(root, account_id, task_id, to_status,
                            alert_fn, now=None):
    """Ghi moc bo dong A2 + bao khi du N=3 moc cung viec trong
    X=60 phut (FIXL §2 A2, Q-FIXL-13).

    Moc luu trong ``center_outbox_state/<account_id>.json`` truong
    ``dropped_by_task`` (tai dung ``_load/_save_failure_state``).
    Bao qua ``alert_fn`` loai ``center_outbox_transition_dropped``
    (khong dem vao ``consec_auth_failures``, khong goi
    ``_note_auth_failure``). Re-arm: bao xong thi XOA moc cua viec
    do va dem lai tu dau.
    """
    if now is None:
        now = now_epoch()
    # (FIXL, sua sau audit §4 #1) Chuan hoa key truoc khi dung:
    # key None ghi JSON thanh "null", lan load sau
    # dropped.get(None) khong tim thay "null" nen moc dem lai
    # tu dau moi chu ky, khong bao gio du N=3. Dong thieu
    # task_id dem chung duoi key "unknown" (alert cung ghi
    # task_id la "unknown").
    task_key = str(task_id) if task_id is not None else "unknown"
    state = _load_failure_state(root, account_id)
    dropped = state.get("dropped_by_task")
    if not isinstance(dropped, dict):
        dropped = {}
    marks = [mark for mark in dropped.get(task_key, [])
             if isinstance(mark, (int, float))
             and not isinstance(mark, bool)
             and now - mark <= TRANSITION_DROP_WINDOW_SECONDS]
    marks.append(now)
    dropped[task_key] = marks
    state["dropped_by_task"] = dropped
    _save_failure_state(root, account_id, state)
    if len(marks) >= TRANSITION_DROP_ALERT_AFTER:
        alert_fn("center_outbox_transition_dropped", account_id, {
            "task_id": task_key,
            "to_status": to_status,
            "dropped": len(marks),
            "hint": "kiểm tra dòng trạng thái lùi",
        })
        del dropped[task_key]
        state["dropped_by_task"] = dropped
        _save_failure_state(root, account_id, state)


# --- Đường cảnh báo chung (Fix gộp 21/11, §4.2 mục 3 + 7) -----------
# File alert là kênh chính (UI tab Cảnh báo đọc, như D4); DM qua
# outbox trực tiếp là kênh thứ hai (không cần worker — vì cap kẹt
# thì không đánh thức được worker). Dedup 30 phút/đợt/loại/tài
# khoản; hết kẹt thì caller xóa entry dedup để đợt mới lại báo
# (luật re-arm — xem clear_alert_reported). DM lỗi mã chỉ là
# best-effort (push xoay cặp với fetch: fetch 401 thì push cũng
# 401, dòng alert kẹt trong outbox và bị flush bỏ khi quá TTL).

def _alert_paths(root, alert_kind):
    """(file .jsonl, file dedup) cho 1 loại alert. Loại lạ -> lỗi.

    ``wake_no_ack`` dùng chung file cap để tab Cảnh báo hiện có
    (đọc cap_alerts + auth_alerts) vẫn thấy cảnh báo làn worker
    chết; trường ``alert`` trong dòng file vẫn là wake_no_ack.
    """
    directory = Path(root) / "center"
    if alert_kind in ("cap_stuck", "wake_no_ack", "token_budget",
                      "heartbeat_stale", "heartbeat_gap"):
        # token_budget dung chung file cap de tab Canh bao hien co
        # thay duoc; truong alert trong dong van la token_budget.
        return (directory / "cap_alerts.jsonl",
                directory / "cap_alerts_reported.json")
    if alert_kind == "auth":
        return (directory / "auth_alerts.jsonl",
                directory / "auth_alerts_reported.json")
    raise ValueError("loại alert không hợp lệ: %r" % (alert_kind,))


def _normalize_alert_level(value):
    if isinstance(value, str) and value in ALERT_LEVELS:
        return value
    return DEFAULT_ALERT_LEVEL


def _alert_level(root, account_id):
    """Mức báo lỗi của tài khoản từ health hub đã đồng bộ.

    Hub trả kèm khóa ``center_alert_level`` (chấp nhận cả khóa
    rút gọn ``alert_level`` nếu đường health dùng tên đó). File
    thiếu/hỏng/khóa thiếu/giá trị lạ -> ``serious``.
    """
    data = read_json(Path(root) / "center_health"
                     / ("%s.json" % account_id))
    if isinstance(data, dict):
        if "center_alert_level" in data:
            return _normalize_alert_level(data.get("center_alert_level"))
        if "alert_level" in data:
            return _normalize_alert_level(data.get("alert_level"))
    return DEFAULT_ALERT_LEVEL


def _alert_subtype(alert_kind, dedup_key):
    """Loại cảnh báo dùng cho mức serious + trần DM 6 giờ."""
    if alert_kind == "auth":
        return "auth"
    if alert_kind == "wake_no_ack":
        return "wake_no_ack"
    prefix = str(dedup_key or "").split("|", 1)[0]
    if prefix in ("cap_stuck", "slow", "blocked", "chat_rewake",
                  "wake_no_ack", "auth", "token_budget"):
        return prefix
    return "cap_stuck"


def _fingerprint_bucket(fingerprint):
    """Bucket leo bậc trong fingerprint, hoặc None nếu không có.

    Chỉ dạng ``...|b<N>`` (cap/slow/blocked) hoặc số cuối của
    wake_no_ack mới là bucket. wake_id dạng chữ/số lẫn lộn không
    được coi là leo bậc, nên đổi wake_id không phá cooldown.
    """
    if not isinstance(fingerprint, str):
        return None
    match = re.search(r"\|b(\d+)$", fingerprint)
    if match:
        return int(match.group(1))
    if fingerprint.startswith("wake_no_ack|"):
        match = re.search(r"\|(\d+)$", fingerprint)
        if match:
            return int(match.group(1))
    return None


def _is_escalation(entry, fingerprint):
    """True chỉ khi fingerprint mới có bucket cao hơn bucket cũ."""
    new_bucket = _fingerprint_bucket(fingerprint)
    if new_bucket is None or not isinstance(entry, dict):
        return False
    old_bucket = entry.get("bucket")
    if not isinstance(old_bucket, int) or isinstance(old_bucket, bool):
        old_bucket = _fingerprint_bucket(entry.get("fingerprint"))
    return old_bucket is not None and new_bucket > old_bucket


def _numeric(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _alert_duration_seconds(detail, entry, now):
    """Thời lượng kẹt suy từ detail/entry để xét cap_stuck >60p."""
    if isinstance(detail, dict):
        wait = _numeric(detail.get("wait_seconds"))
        if wait is None:
            # (05/12) Canh bao nhip tim mang age_seconds/gap_seconds.
            wait = _numeric(detail.get("age_seconds"))
        if wait is None:
            wait = _numeric(detail.get("gap_seconds"))
        if wait is not None:
            return wait
        consec = _numeric(detail.get("consec_cycles"))
        if consec is not None:
            return consec * 18
    if isinstance(entry, dict):
        first = _numeric(entry.get("first_epoch"))
        if first is None:
            first = _numeric(entry.get("epoch"))
        if first is not None:
            return max(0.0, now - first)
    return 0.0


def _blocked_dm_eligible(detail, fingerprint):
    """Blocked chỉ DM khi lặp >=3 lần hoặc kẹt >60 phút."""
    if isinstance(detail, dict):
        count = _numeric(detail.get("blocked_count"))
        if count is not None and count >= 3:
            return True
        age = _numeric(detail.get("blocked_age_seconds"))
        if age is not None and age > SERIOUS_CAP_STUCK_SECONDS:
            return True
        if count is not None or age is not None:
            return False
    bucket = _fingerprint_bucket(fingerprint)
    return bucket is not None and bucket >= 3


def _dm_allowed_by_level(level, subtype, detail, entry, now,
                         fingerprint):
    if level == "off":
        return False
    if subtype == "blocked" and not _blocked_dm_eligible(
            detail, fingerprint):
        return False
    if level == "all":
        return True
    # serious (mặc định): chỉ auth, wake_no_ack, cap_stuck >60p.
    if subtype in ("auth", "wake_no_ack"):
        return True
    if subtype == "cap_stuck":
        return _alert_duration_seconds(detail, entry, now) \
            > SERIOUS_CAP_STUCK_SECONDS
    return False


def _dm_cap_path(root):
    return Path(root) / "center" / "alert_dm_state.json"


def _dm_cap_allows(root, account_id, subtype, now):
    state = read_json(_dm_cap_path(root))
    if not isinstance(state, dict):
        return True
    last = _numeric(state.get("%s|%s" % (account_id, subtype)))
    return last is None or now - last >= ALERT_DM_CAP_SECONDS


def _record_dm_sent(root, account_id, subtype, now):
    state = read_json(_dm_cap_path(root))
    if not isinstance(state, dict):
        state = {}
    state["%s|%s" % (account_id, subtype)] = now
    atomic_write_json(_dm_cap_path(root), state)


def record_alert(root, account_id, alert_kind, dedup_key, text,
                 detail=None, now=None, fingerprint=None):
    """Ghi 1 alert vào file (kênh chính) và xét DM theo mức báo lỗi.

    Dedup theo ``dedup_key``: cùng fingerprint thì không ghi lại;
    cooldown 30 phút áp cho mọi alert, fingerprint khác chỉ phá
    cooldown khi bucket tăng thật. Khi alert được ghi, file luôn
    có dòng; DM chỉ enqueue khi mức ``center_alert_level`` cho
    phép, blocked đã đủ điều kiện leo thang, và chưa chạm trần
    cứng 1 DM/loại/tài khoản/6 giờ. Trả về True khi file được ghi.
    """
    ids.validate_bot_id(account_id)
    if now is None:
        now = now_epoch()
    alerts_path, reported_path = _alert_paths(root, alert_kind)
    reported = read_json(reported_path)
    if not isinstance(reported, dict):
        reported = {}
    entry = reported.get(dedup_key)
    if isinstance(entry, dict):
        if fingerprint is not None \
                and entry.get("fingerprint") == fingerprint:
            return False
        epoch = _numeric(entry.get("epoch"))
        if epoch is not None and now - epoch < ALERT_COOLDOWN_SECONDS \
                and not _is_escalation(entry, fingerprint):
            return False
    subtype = _alert_subtype(alert_kind, dedup_key)
    alert = {
        "at": epoch_to_iso(now),
        "account_id": account_id,
        "alert": alert_kind,
        "key": dedup_key,
        "text": text,
    }
    if isinstance(detail, dict) and detail:
        alert["detail"] = detail
    append_jsonl(alerts_path, alert)
    first_epoch = now
    if isinstance(entry, dict):
        first_epoch = _numeric(entry.get("first_epoch"))
        if first_epoch is None:
            first_epoch = _numeric(entry.get("epoch"))
        if first_epoch is None:
            first_epoch = now
    reported[dedup_key] = {
        "at": epoch_to_iso(now), "epoch": now,
        "first_epoch": first_epoch,
        "fingerprint": fingerprint,
        "bucket": _fingerprint_bucket(fingerprint),
        "subtype": subtype,
    }
    atomic_write_json(reported_path, reported)
    level = _alert_level(root, account_id)
    if _dm_allowed_by_level(level, subtype, detail, entry, now,
                            fingerprint) \
            and _dm_cap_allows(root, account_id, subtype, now):
        try:
            enqueue_message(root, account_id, "hoi", text,
                            room="dm:%s" % account_id, alert=alert_kind)
            _record_dm_sent(root, account_id, subtype, now)
        except Exception as exc:  # noqa: BLE001 - DM best-effort, file đã ghi
            print("center_outbox record_alert: khong enqueue duoc DM "
                  "alert=%s (%s: %s)"
                  % (alert_kind, type(exc).__name__, exc), file=sys.stderr,
                  flush=True)
    return True


def clear_alert_reported(root, alert_kind, dedup_key):
    """Xóa 1 entry dedup (luật re-arm): hết kẹt / hết lỗi mã thì
    đợt kẹt/lỗi mới sau đó lại ghi file (không bị fingerprint đợt
    cũ chặn). Trần DM 6 giờ là trần cứng riêng, không reset ở đây.
    Không có entry thì không làm gì."""
    _alerts_path, reported_path = _alert_paths(root, alert_kind)
    reported = read_json(reported_path)
    if isinstance(reported, dict) and dedup_key in reported:
        del reported[dedup_key]
        atomic_write_json(reported_path, reported)


def _http_post(opener, url, secret, payload, timeout, account_label=None):
    """POST JSON, trả về (status, body_dict_or_None, error_text,
    retry_after_seconds_or_None).

    status=0 nghĩa là lỗi transport. Không bao giờ đưa secret hay
    nội dung payload vào thông báo lỗi. Header nhãn theo fail-open
    MA9 (TS5) như mọi request trung tâm khác.
    """
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": "Bearer " + secret,
        "Content-Type": "application/json",
    }
    label = fetcher._valid_account_label(account_label)
    if label is not None:
        headers["X-Muse-Account"] = label
    request = urllib.request.Request(
        url, data=data, headers=headers, method="POST")
    retry_after = None
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
            retry_after = _parse_retry_after(response.headers)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001 - body đọc lỗi thì coi như rỗng
            raw = b""
        status = exc.code
        retry_after = _parse_retry_after(exc.headers)
    except Exception as exc:  # noqa: BLE001 - mọi lỗi transport về 1 kênh
        return 0, None, "%s: %s" % (type(exc).__name__, exc), None
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        body = None
    return status, body if isinstance(body, dict) else None, None, retry_after


def _parse_retry_after(headers):
    """Doc header Retry-After dang so giay; dang ngay HTTP/khong co
    -> None (receiver trung tam tra so giay)."""
    if headers is None:
        return None
    try:
        value = headers.get("Retry-After")
    except Exception:  # noqa: BLE001 - header la thi bo qua
        return None
    if value is None:
        return None
    try:
        seconds = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


def _post_row(opener, config, row, http_post_fn):
    """POST 1 dòng outbox lên receiver. Trả về (status, body, error).

    Dòng status -> POST .../tasks/<id>/status {to_status, note,
    client_key}; dòng message -> POST .../messages {msg_id, kind,
    to_account, task_id, body}; dòng typing -> POST .../typing
    {room, started_at} (v0.6.0, T3h).
    """
    account_id = config["account_id"]
    base = config["receiver_endpoint"]
    if row.get("kind") == "status":
        url = "%s/v1/center/%s/tasks/%s/status" % (
            base, account_id, row["task_id"])
        payload = {
            "to_status": row["to_status"],
            "note": row.get("note"),
            "client_key": row["client_key"],
        }
    elif row.get("kind") == "typing":
        url = "%s/v1/center/%s/typing" % (base, account_id)
        payload = {
            "room": row["room"],
            "started_at": row["started_at"],
        }
    else:
        url = "%s/v1/center/%s/messages" % (base, account_id)
        payload = {
            "msg_id": row["msg_id"],
            "kind": row["kind"],
            "to_account": row.get("to_account"),
            "task_id": row.get("task_id"),
            "body": row["body"],
        }
        # (v0.2.5) Tin kem file: gui file_id kem — hub kiem tra file
        # ton tai + dung nguoi tai len (400 unknown_file_id neu sai).
        if row.get("file_id"):
            payload["file_id"] = row["file_id"]
        # (v0.3.0, T3c) Gui room theo phong (khong gui khi None —
        # hub mac dinh "chung"); mentions KHONG gui — may chu tu
        # tach luc ghi (T3d).
        if row.get("room"):
            payload["room"] = row["room"]
    if http_post_fn is not None:
        result = http_post_fn(url, config["push_secret"], payload,
                              FLUSH_TIMEOUT_SECONDS,
                              config.get("account_id"))
        # Ham tiem cua test cu tra 3 gia tri (khong Retry-After);
        # chuan hoa ve 4 gia tri de duong flush dung chung.
        if isinstance(result, tuple) and len(result) == 3:
            return result[0], result[1], result[2], None
        return result
    return _http_post(opener, url, config["push_secret"], payload,
                      FLUSH_TIMEOUT_SECONDS, config.get("account_id"))


def _is_transient_flush_error(error):
    """Loi flush co phai tam thoi (giu dong, dung day) hay khong.

    Tam thoi: mang, 429/5xx, loi ma 401/403 giu dong, cho lui,
    tin v4 cho receiver moi, thieu cau hinh. Dong da bo (sai
    schema, TTL, 4xx vinh vien, 403 bo dong) khong tam thoi:
    flush_many day tiep dong sau thay vi dung ca hang cho.
    """
    if not error:
        return False
    if error in ("transport", "backoff_wait", "http_429",
                 "http_400_bad_to_account_v4_retry",
                 "no_config", "no_receiver_config"):
        return True
    if error.startswith("auth_"):
        return True
    if error.startswith("http_"):
        try:
            status = int(error[len("http_"):])
        except ValueError:
            return False
        return status == 429 or status >= 500
    return False


def flush_many(root, account_id=None, max_lines=3, config=None,
               log_fn=None, alert_fn=None, http_post_fn=None):
    """Day toi da ``max_lines`` dong theo thu tu duoi khoa day
    rieng (giai doan 1 lan nhanh). Dung ngay khi gap loi tam thoi
    (429/5xx/mang) de khong don hub.

    (Tin cay 02/12, diem 4) Dong da bo (dead-letter xong, con tro
    da tien) khong lam dung hang cho: day tiep dong sau trong
    cung luot. Chi loi tam thoi moi dung.
    """
    import fcntl as _fcntl
    lock_path = Path(root) / "center_outbox_flush.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    total = {"sent": 0, "duplicates": 0, "dropped": 0}
    with open(lock_path, "a+", encoding="utf-8") as lock_handle:
        _fcntl.flock(lock_handle.fileno(), _fcntl.LOCK_EX)
        for _ in range(max(1, int(max_lines))):
            stats = _flush_locked(root, account_id=account_id, config=config,
                          log_fn=log_fn, alert_fn=alert_fn,
                          http_post_fn=http_post_fn)
            for key in total:
                total[key] += int(stats.get(key) or 0)
            if stats.get("retryable") \
                    or _is_transient_flush_error(stats.get("error")):
                break
            if not stats.get("pending"):
                break
            if stats.get("sent", 0) == 0 and stats.get("dropped", 0) == 0:
                break
    return total


def flush(root, account_id=None, config=None, log_fn=None, alert_fn=None,
          http_post_fn=None):
    """Đẩy 1 dòng dưới khóa đẩy chung cho mọi đường gọi."""
    import fcntl as _fcntl
    lock_path = Path(root) / "center_outbox_flush.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as lock_handle:
        _fcntl.flock(lock_handle.fileno(), _fcntl.LOCK_EX)
        return _flush_locked(root, account_id=account_id, config=config,
                             log_fn=log_fn, alert_fn=alert_fn,
                             http_post_fn=http_post_fn)


def _flush_locked(root, account_id=None, config=None, log_fn=None,
                  alert_fn=None, http_post_fn=None):
    """Đẩy tối đa 1 dòng outbox chưa đồng bộ về hub. Trả về dict thống
    kê (không nội dung, không secret).

    Chỉ tiến con trỏ SAU KHI hub trả 200 (kể cả duplicate:true).
    401/403: chỉ dừng đẩy trung tâm của tài khoản đó. 429/5xx/lỗi
    mạng: không tiến, thử lại chu kỳ sau. 400/404/409: lỗi vĩnh viễn
    — ghi log + tiến con trỏ qua dòng đó (bỏ dòng, không kẹt hàng).
    (FIXL A2, 22/11) 403 ``transition_forbidden`` trên dòng STATUS:
    bo dong nhu 4xx (khong dem loi ma); 403 ``not_participating``:
    giu dong, chi ghi log kem hint, khong dem; 403 khong co ma moi
    thi fail-open nhu cu. Moi lan bo dong (A2/TTL/4xx) deu ghi
    dead-letter + log.
    (C-7, 22/11) 403 vinh vien tren dong TIN NHAN (``room_forbidden``,
    ``discussion_disabled``, ``to_account_not_participating``): bo
    dong nhu 4xx (khong dem loi ma). 403 ``not_assignee`` (ma moi cua
    hub) tren dong STATUS: bo dong nhu A2. 401 khong bao gio bo dong.
    NGOẠI LỆ DUY NHẤT (v0.6.0, T3l — D1(f)): 400 ``bad_to_account``
    trên dòng tin v4 (``to_account`` là danh sách) thì GIỮ dòng lại,
    không tiến con trỏ, thử lại chu kỳ sau.
    (Fix gộp 21/11, §4.2 mục 7 — N-S1): dòng có trường ``alert``
    mà ``created_at`` quá 30 phút chưa đẩy được thì BỎ (tiến cursor,
    đếm vào ``dropped``) — CHỈ dòng alert, không chạm tin thường.
    (Tin cay 02/12, diem 4): dong hong khong doc duoc JSON dung
    truoc dong hop le dau tien vao dead-letter dang tho + canh bao
    truoc khi con tro nhay qua; loi tam thoi danh dau
    ``retryable`` de flush_many dung, dong da bo thi day tiep.
    """
    log_fn = log_fn or _default_log
    alert_fn = alert_fn or _default_alert
    if config is None:
        if account_id is None:
            accounts = center_fetcher.discover_center_accounts(root)
            if not accounts:
                log_fn("center_outbox: khong co tai khoan nao co cau hinh")
                return {"sent": 0, "error": "no_config"}
            account_id = sorted(accounts)[0]
        configs = center_fetcher.load_center_configs(root, log_fn=log_fn)
        config = configs.get(account_id)
        if config is None:
            log_fn("center_outbox account=%s: thieu cau hinh" % account_id)
            return {"sent": 0, "error": "no_config"}
    account_id = config["account_id"]
    stats = {
        "account_id": account_id, "sent": 0, "duplicates": 0,
        "dropped": 0, "cursor_before": 0, "cursor_after": 0,
        "error": None, "retryable": False,
    }
    if not config.get("receiver_endpoint") or not config.get("push_secret"):
        log_fn("center_outbox account=%s: thieu receiver_endpoint hoac "
               "push_secret" % account_id)
        stats["error"] = "no_receiver_config"
        return stats
    cursor_file = _cursor_path(root, account_id)
    cursor = load_cursor(cursor_file)
    stats["cursor_before"] = cursor["line"]
    stats["cursor_after"] = cursor["line"]
    rows, total, corrupt = read_outbox(root)
    pending = [(n, r) for (n, r) in rows if n > cursor["line"]]
    # (Tin cay 02/12, diem 4) Dong hong dung truoc dong hop le dau
    # tien (hoac moi dong hong khi khong con dong hop le) phai vao
    # dead-letter dang tho + canh bao TRUOC khi con tro nhay qua.
    # Dong hong sau dong hop le dau tien de luot sau xu ly, con tro
    # dung o dong hop le nen chua nhay qua chung.
    first_pending_line = pending[0][0] if pending else None
    for entry in corrupt:
        corrupt_line = entry["line_no"]
        if corrupt_line <= cursor["line"]:
            continue
        if first_pending_line is not None \
                and corrupt_line > first_pending_line:
            break
        write_dead_letter(root, account_id, corrupt_line, None, None,
                          entry["reason"], raw=entry.get("raw"),
                          raw_b64=entry.get("raw_b64"))
        log_fn("center_outbox account=%s: canh bao dong outbox hong "
               "%d (%s), da ghi dead-letter dang tho"
               % (account_id, corrupt_line, entry["reason"]))
        save_cursor(cursor_file, corrupt_line)
        cursor["line"] = corrupt_line
        stats["cursor_after"] = corrupt_line
        stats["dropped"] += 1
        try:
            alert_fn("center_outbox_corrupt_line", account_id,
                     {"line_no": corrupt_line,
                      "reason": entry["reason"]})
        except Exception as exc:  # noqa: BLE001 - alert khong chan day tin
            log_fn("center_outbox account=%s: alert dong hong %d loi "
                   "(%s: %s)" % (account_id, corrupt_line,
                                 type(exc).__name__, exc))
    if not pending:
        if total > cursor["line"]:
            save_cursor(cursor_file, total)
            stats["cursor_after"] = total
        _reset_auth_state(root, account_id)
        log_fn("center_outbox account=%s: khong co dong moi, outbox=%d, "
               "cursor=%d" % (account_id, total, stats["cursor_after"]))
        return stats
    stats["pending"] = len(pending)
    line_no, row = pending[0]
    # (05/12) Phong thu tang flush: dong tra loi snapshot ma mot
    # dong truoc do cung khoa chuan phan 1 da so huu thi bo dong
    # sau (dead-letter), khong day tin trung len hub — bao ca
    # dong cu ghi truoc khi co kiem tra luc enqueue.
    row_key = str(row.get("dedupe_key") or "")
    if row.get("kind") == "hoi" and row_key.startswith("chat:") \
            and row_key.rsplit(":", 1)[-1] == "1":
        base_key = row_key[: -len("1")]
        earlier_owned = any(
            isinstance(old, dict)
            and old.get("account_id") == account_id
            and str(old.get("dedupe_key") or "") == base_key + "1"
            for old_no, old in rows if old_no < line_no)
        if earlier_owned:
            write_dead_letter(
                root, account_id, line_no, row, None,
                "snapshot_duplicate")
            save_cursor(cursor_file, line_no)
            stats["cursor_after"] = line_no
            stats["dropped"] += 1
            log_fn("center_outbox account=%s: bo dong %d trung "
                   "snapshot (khoa %s), da ghi dead-letter"
                   % (account_id, line_no, base_key))
            return stats
    # (Dot 1, 28/11) Validator truoc khi POST: dong sai schema (thieu
    # msg_id/body...) vao dead-letter ngay, khong de _post_row nem
    # KeyError lap lai khoa ca hang cho.
    if row.get("kind") == "status":
        schema_errors = validate_status_row(row)
    elif row.get("kind") == "typing":
        schema_errors = [] if row.get("room") and row.get("started_at") else ["typing thieu room/started_at"]
    else:
        schema_errors = validate_message_row(row)
    if schema_errors:
        log_fn("center_outbox account=%s: bo dong %d sai schema (%s)"
               % (account_id, line_no, "; ".join(schema_errors)))
        write_dead_letter(root, account_id, line_no, row, None,
                          "invalid_schema")
        save_cursor(cursor_file, line_no)
        stats["cursor_after"] = line_no
        stats["dropped"] += 1
        stats["error"] = "invalid_schema"
        return stats
    # (Bac 0 mo rong, 04/12/2026) Dong typing qua tuoi thi bo:
    # tin hieu "dang tra loi" chi co ich khi con tuoi (giao dien
    # hien 90 giay); dong typing ton chan tin that xep sau va ton
    # 1 luot gui trong ngan sach 1 request/2 giay. Bo khong ghi
    # dead-letter (tin hieu ephemereal, khong phai noi dung).
    if row.get("kind") == "typing":
        started_raw = row.get("started_at")
        if isinstance(started_raw, (int, float)) \
                and not isinstance(started_raw, bool):
            started_epoch = float(started_raw)
        elif isinstance(started_raw, str):
            started_epoch = iso_to_epoch(started_raw)
        else:
            started_epoch = None
        if started_epoch is not None \
                and now_epoch() - started_epoch > TYPING_TTL_SECONDS:
            log_fn(
                "center_outbox account=%s: bo dong typing %d qua "
                "tuoi %d giay" % (account_id, line_no,
                                  TYPING_TTL_SECONDS))
            save_cursor(cursor_file, line_no)
            stats["cursor_after"] = line_no
            stats["dropped"] += 1
            stats["error"] = "typing_expired"
            return stats
    # (Fix gộp 21/11, §4.2 mục 7 — N-S1) TTL dòng alert: dòng alert
    # quá 30 phút chưa đẩy được thì BỎ (tiến cursor, đếm vào
    # dropped) — không gửi muộn sai thời điểm. CHỈ dòng alert;
    # tin thường không chạm (tin thường kẹt thì thử lại chu kỳ sau
    # như cũ).
    if row.get("alert") in ALERT_KINDS:
        created_epoch = iso_to_epoch(row.get("created_at")) \
            if isinstance(row.get("created_at"), str) else None
        if created_epoch is not None \
                and now_epoch() - created_epoch > ALERT_TTL_SECONDS:
            log_fn(
                "center_outbox account=%s: bo dong alert %d qua TTL "
                "30 phut (alert=%s)" % (account_id, line_no,
                                        row.get("alert")))
            write_dead_letter(root, account_id, line_no, row, None,
                              "alert_ttl_expired")
            save_cursor(cursor_file, line_no)
            stats["cursor_after"] = line_no
            stats["dropped"] += 1
            stats["error"] = "alert_ttl_expired"
            return stats
    # (Goi giam tac 28/11) Dang trong thoi gian cho lui sau
    # 429/5xx/transport: khong POST, khong tien con tro.
    wait = _backoff_wait_seconds(root, account_id)
    if wait > 0:
        log_fn("center_outbox account=%s: cho lui %.0f giay sau "
               "429/5xx" % (account_id, wait))
        stats["error"] = "backoff_wait"
        stats["retryable"] = True
        return stats
    # (Bac 0 mo rong, 04/12/2026) Gian nhip gui: cho du 2,1 giay
    # ke tu POST gan nhat cua tai khoan nay truoc khi POST tiep,
    # de khong tu gay 429 o receiver (1 request/2 giay/tai khoan).
    pace_wait = _pace_wait_seconds(root, account_id)
    if pace_wait > 0:
        _pace_sleep(pace_wait)
    try:
        opener = fetcher.build_opener(
            config["receiver_endpoint"], config.get("via_proxy", False),
            log_fn)
    except RuntimeError as exc:
        stats["error"] = str(exc)
        stats["retryable"] = True
        log_fn("center_outbox account=%s: %s" % (account_id, exc))
        return stats
    post_epoch = float(now_epoch())
    status, body, error, retry_after = _post_row(
        opener, config, row, http_post_fn)
    _note_post_attempt(root, account_id, post_epoch)
    if status == 0:
        _note_backoff(root, account_id)
        log_fn("center_outbox account=%s: transport loi (%s), thu lai "
               "chu ky sau" % (account_id, error))
        stats["error"] = "transport"
        stats["retryable"] = True
        return stats
    if status in (401, 403):
        if status == 403 and isinstance(body, dict) \
                and body.get("error") == "not_participating":
            # (FIXL §6.1) Co tham gia bi tat: giu dong thu lai chu ky
            # sau, khong dem vao bo dem loi ma, chi ghi log kem hint.
            _note_auth_failure(root, account_id, log_fn, alert_fn,
                               status=403, body=body, count=False)
            stats["error"] = "auth_403"
            stats["retryable"] = True
            return stats
        if status == 403 and row.get("kind") == "status" \
                and isinstance(body, dict) \
                and body.get("code") == "transition_forbidden":
            # (FIXL A2) Dong status lui vinh vien theo hub: bo dong,
            # tien con tro nhu nhanh 4xx; khong dem loi ma, khong
            # goi _note_auth_failure. Chi dong STATUS; 401 khong
            # bao gio bo dong; body None/khong co ma moi thi
            # fail-open o nhanh duoi (giu nguyen hanh vi cu).
            write_dead_letter(root, account_id, line_no, row, 403,
                              "transition_forbidden",
                              hub_error=body.get("error"),
                              hub_body=body)
            log_fn(
                "center_outbox account=%s: bo dong %d (403 "
                "transition_forbidden, kind=%s, task=%s)"
                % (account_id, line_no, row.get("kind"),
                   short_id(row.get("task_id"))))
            save_cursor(cursor_file, line_no)
            stats["cursor_after"] = line_no
            stats["dropped"] += 1
            stats["error"] = "transition_forbidden"
            _reset_backoff(root, account_id)
            _record_transition_drop(root, account_id,
                                    row.get("task_id"),
                                    row.get("to_status"), alert_fn)
            return stats
        if status == 403 and row.get("kind") != "status" \
                and isinstance(body, dict) \
                and body.get("error") in C7_DROP_MESSAGE_ERRORS:
            # (C-7, Q-C7-01) Dong TIN NHAN bi 403 vinh vien theo hub:
            # bo dong, tien con tro nhu nhanh 4xx; khong dem loi ma,
            # khong goi _note_auth_failure. Chi dong tin (kind !=
            # "status"); "not_participating" da duoc xu ly o nhanh
            # tren (giu dong theo FIXL §6.1); 401 khong bao gio bo.
            reason = body.get("error")
            write_dead_letter(root, account_id, line_no, row, 403,
                              reason,
                              hub_error=body.get("error"),
                              hub_body=body)
            log_fn(
                "center_outbox account=%s: bo dong %d (403 %s, "
                "kind=%s, task=%s)"
                % (account_id, line_no, reason, row.get("kind"),
                   short_id(row.get("task_id"))))
            save_cursor(cursor_file, line_no)
            stats["cursor_after"] = line_no
            stats["dropped"] += 1
            stats["error"] = reason
            _reset_backoff(root, account_id)
            return stats
        if status == 403 and row.get("kind") in ("status", "bao-cao") \
                and isinstance(body, dict) \
                and body.get("code") == "not_assignee":
            # (C-7, Q-C7-03) Dong STATUS hoac bao-cao cua tai khoan
            # khong con la assignee/assigner: hub tra 403 code
            # "not_assignee" (them o receiver theo mau C3). Bo dong
            # nhu A2; khong dem loi ma. Hub cu (chua co ma) tra 403
            # "forbidden" khong ma -> fail-open o nhanh duoi (giu
            # dong nhu cu).
            write_dead_letter(root, account_id, line_no, row, 403,
                              "not_assignee",
                              hub_error=body.get("error"),
                              hub_body=body)
            log_fn(
                "center_outbox account=%s: bo dong %d (403 "
                "not_assignee, kind=%s, task=%s)"
                % (account_id, line_no, row.get("kind"),
                   short_id(row.get("task_id"))))
            save_cursor(cursor_file, line_no)
            stats["cursor_after"] = line_no
            stats["dropped"] += 1
            stats["error"] = "not_assignee"
            _reset_backoff(root, account_id)
            return stats
        _note_auth_failure(root, account_id, log_fn, alert_fn,
                           status=status, body=body)
        stats["error"] = "auth_%d" % status
        stats["retryable"] = True
        return stats
    if status == 429:
        # (Bac 0 mo rong, 04/12/2026) 429 la gioi han toc do, khong
        # phai su co may chu: cho dung Retry-After cua receiver
        # (thuong 2 giay) thay vi cho lui leo thang 10-60 giay.
        delay = _note_rate_limited(root, account_id, retry_after)
        log_fn("center_outbox account=%s: hub 429, cho %.1f giay "
               "theo Retry-After" % (account_id, delay))
        stats["error"] = "http_429"
        stats["retryable"] = True
        return stats
    if status >= 500:
        _note_backoff(root, account_id)
        log_fn("center_outbox account=%s: hub status=%s, thu lai chu ky "
               "sau" % (account_id, status))
        stats["error"] = "http_%d" % status
        stats["retryable"] = True
        return stats
    if status == 400 and isinstance(body, dict) \
            and body.get("error") == "bad_to_account" \
            and isinstance(row.get("to_account"), list):
        # (v0.6.0, T3l — D1(f)) NGOAI LE DUY NHAT cho 400: dong
        # tin v4 (``to_account`` la danh sach) bi receiver CU tra
        # 400 ``bad_to_account`` — KHONG phai loi vinh vien: GIU
        # dong lai (khong tien con tro), ghi log, thu lai chu ky
        # sau. Chi rieng truong hop nay; cac loi 400 khac van vinh
        # vien nhu cu. Thu tu trieu khai PC-truoc/Muse-sau phai
        # chan truong hop nay xay ra; day la luoi an toan khi PC
        # rollback trong khi phia Muse con moi (rollback: Muse ve
        # ban cu truoc, roi moi rollback PC — xem docstring module).
        log_fn("center_outbox account=%s: giu dong %d (tin v4, "
               "receiver tra 400 bad_to_account), thu lai chu ky "
               "sau" % (account_id, line_no))
        stats["error"] = "http_400_bad_to_account_v4_retry"
        stats["retryable"] = True
        return stats
    if status != 200 or not isinstance(body, dict):
        # 400/404/409 (và mọi 4xx khác): lỗi vĩnh viễn theo thao tác
        # — bỏ dòng để không kẹt hàng chờ (ghi log + dead-letter,
        # không lặng lẽ).
        write_dead_letter(root, account_id, line_no, row, status,
                          "http_%d" % status,
                          hub_error=body.get("error")
                          if isinstance(body, dict) else None,
                          hub_body=body)
        log_fn(
            "center_outbox account=%s: bo dong %d (status=%s, kind=%s, "
            "task=%s)" % (account_id, line_no, status, row.get("kind"),
                          short_id(row.get("task_id"))))
        save_cursor(cursor_file, line_no)
        stats["cursor_after"] = line_no
        stats["dropped"] += 1
        stats["error"] = "http_%d" % status
        _reset_backoff(root, account_id)
        return stats
    # 200: tiến con trỏ (kể cả duplicate:true — hub đã có dòng này).
    save_cursor(cursor_file, line_no)
    stats["cursor_after"] = line_no
    stats["sent"] = 1
    if body.get("duplicate"):
        stats["duplicates"] = 1
    _reset_auth_state(root, account_id)
    _reset_backoff(root, account_id)
    log_fn(
        "center_outbox account=%s: dong %d ok (duplicate=%s), cursor "
        "%d -> %d" % (account_id, line_no, bool(body.get("duplicate")),
                      stats["cursor_before"], stats["cursor_after"]))
    return stats


def _read_body_file(path):
    """Đọc nội dung tin từ file (như --text-file của Sender bot).

    Trả về chuỗi đã bỏ ký tự xuống dòng ở cuối; rỗng thì ValueError.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError("không đọc được file nội dung %s: %s"
                         % (path, exc))
    body = text.rstrip("\n")
    if not body:
        raise ValueError("file nội dung %s rỗng" % path)
    return body


def main(argv=None):
    """CLI: python3 center_outbox.py --root <root> --flush.

    Worker việc trung tâm báo cáo qua CLI này (không gọi API trực
    tiếp, không tự ghi outbox tay):

    - Đổi trạng thái: --account-id <id> --task-id <id>
      --status <to_status> [--note "<ghi chú>"]
    - Gửi tin: --account-id <id> [--task-id <id>]
      --message-kind hoi|bao-cao --body-file <file>
      [--to-account <id>] [--file-id <f-...>] [--room <phong>]
      (giao-viec bị từ chối — chỉ hub tự sinh; tin chỉ có file thì
      --body-file được bỏ, body rỗng; --room chỉ cho tin hoi,
      bao-cao luôn ở khung chung; --task-id được bỏ trống khi
      --message-kind hoi và không có việc gắn kèm — ghi task_id:
      null, CẤM bịa task_id giả — NS-32 (a), v0.6.0 T3h)
    - Tín hiệu "đang trả lời": --account-id <id> --typing
      --room <phong> (1 tín hiệu/lượt trả lời chat, v0.6.0 T3h)
    - Báo xong thật: --account-id <id> --task-id <id>
      --report-done --body-file <file> [--note ...] [--to-account ...]
      [--file-id <f-...>]
      (= da-bao-xong + 1 tin bao-cao liền nhau, cùng lượt outbox)
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="Center outbox phía Muse (token-free).")
    parser.add_argument("--root", default=".",
                        help="thư mục gốc phía Muse (mặc định: .)")
    parser.add_argument("--account-id", default=None,
                        help="tài khoản cần flush (mặc định: tài khoản "
                             "đầu tiên có cấu hình)")
    parser.add_argument("--flush", action="store_true",
                        help="đẩy tối đa 1 dòng outbox về hub")
    parser.add_argument("--task-id", default=None,
                        help="việc cần báo cáo (dùng với --status, "
                             "--message-kind, --report-done)")
    parser.add_argument("--status", default=None,
                        help="đổi trạng thái việc tới trạng thái này")
    parser.add_argument("--message-kind", default=None,
                        choices=list(POSTABLE_MESSAGE_KINDS),
                        help="gửi tin kind này (hoi|bao-cao)")
    parser.add_argument("--report-done", action="store_true",
                        help="báo xong thật: da-bao-xong + 1 tin bao-cao")
    parser.add_argument("--body-file", default=None,
                        help="file chứa nội dung tin (UTF-8)")
    parser.add_argument("--note", default=None,
                        help="ghi chú kèm đổi trạng thái")
    parser.add_argument("--to-account", default=None,
                        help="tài khoản nhận tin (mặc định: không chỉ "
                             "định)")
    parser.add_argument("--file-id", default=None,
                        help="file đã tải lên hub (f- + 12 ký tự hex), "
                             "đính kèm vào tin (v0.2.5)")
    parser.add_argument("--room", default=None,
                        help="phòng gửi tin tới ('chung' hoặc "
                             "'dm:<account_id>', v0.3.0, T3c; chỉ dùng "
                             "với --message-kind hoi, bao-cao luôn ở "
                             "khung chung)")
    parser.add_argument("--dedupe-key", default=None,
                        help="khoa chong trung theo snapshot")
    parser.add_argument("--wake-id", default=None,
                        help="ma luot danh thuc (khoa chong trung "
                             "trang thai)")
    parser.add_argument("--snapshot-seqs", default=None,
                        help="snapshot seqs cua luot tra loi, phan "
                             "cach bang dau phay; outbox kiem tra moc "
                             "da tra loi + claim truoc khi ghi")
    parser.add_argument("--snapshot-part", type=int, default=1,
                        help="so thu tu phan cua cau tra loi gop "
                             "(mac dinh 1)")
    parser.add_argument("--typing", action="store_true",
                        help="tín hiệu 'đang trả lời' (v0.6.0, T3h): "
                             "ghi 1 dòng typing vào outbox (cần "
                             "--account-id + --room)")
    args = parser.parse_args(argv)
    if args.flush:
        result = flush(args.root, account_id=args.account_id)
        # Chưa có cấu hình trung tâm = chưa có gì để đẩy (trạng thái
        # bình thường khi trung tâm chưa setup) -> thoát 0 như syncer bot.
        if result.get("error") == "no_config":
            return 0
        return 0 if not result.get("error") else 1
    if args.typing:
        if args.account_id is None or args.room is None:
            print("center_outbox: --typing cần --account-id và --room",
                  file=sys.stderr)
            return 2
        try:
            enqueue_typing(args.root, args.account_id, args.room,
                           dedupe_key=args.dedupe_key)
        except ValueError as exc:
            print("center_outbox: %s" % exc, file=sys.stderr)
            return 1
        return 0
    if not (args.status or args.message_kind or args.report_done):
        parser.print_help()
        return 2
    if args.account_id is None:
        print("center_outbox: --account-id là bắt buộc",
              file=sys.stderr)
        return 2
    # NS-32 (a), v0.6.0 T3h: --task-id được bỏ trống khi --message-kind
    # hoi và không có việc gắn kèm (ghi task_id: null); --status và
    # --report-done vẫn bắt buộc --task-id. CẤM bịa task_id giả.
    if args.task_id is None and args.message_kind != "hoi":
        print("center_outbox: --task-id là bắt buộc (trừ --message-kind "
              "hoi không gắn việc)", file=sys.stderr)
        return 2
    try:
        if args.report_done:
            if args.body_file is None and args.file_id is None:
                print("center_outbox: --report-done cần --body-file "
                      "(hoặc --file-id cho tin chỉ có file)",
                      file=sys.stderr)
                return 2
            body = _read_body_file(args.body_file) \
                if args.body_file is not None else ""
            report_done(args.root, args.account_id, args.task_id, body,
                        note=args.note, to_account=args.to_account,
                        file_id=args.file_id, wake_id=args.wake_id)
        elif args.message_kind:
            if args.body_file is None and args.file_id is None:
                print("center_outbox: --message-kind cần --body-file "
                      "(hoặc --file-id cho tin chỉ có file)",
                      file=sys.stderr)
                return 2
            body = _read_body_file(args.body_file) \
                if args.body_file is not None else ""
            snapshot_seqs = None
            if args.snapshot_seqs:
                snapshot_seqs = [
                    int(part) for part in args.snapshot_seqs.split(",")
                    if part.strip()]
            enqueue_message(args.root, args.account_id, args.message_kind,
                            body, task_id=args.task_id,
                            to_account=args.to_account,
                            file_id=args.file_id, room=args.room,
                            dedupe_key=args.dedupe_key,
                            snapshot_seqs=snapshot_seqs,
                            wake_id=args.wake_id,
                            snapshot_part=args.snapshot_part)
        else:
            enqueue_status(args.root, args.account_id, args.task_id,
                           args.status, note=args.note,
                           dedupe_key=args.dedupe_key,
                           wake_id=args.wake_id)
    except ValueError as exc:
        print("center_outbox: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
