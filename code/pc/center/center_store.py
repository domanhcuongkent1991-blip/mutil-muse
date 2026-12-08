#!/usr/bin/env python3
"""Module store chung cua hub trung tam (module trung tam v0.2.2, chặng T1).

NHA GHI DUY NHAT cho kho trung tam tren PC (doc 10 §5.4): moi ghi vao
kho — receiver POST, UI (T3), gateway khi tra feed (CHI ghi ``seen_at``,
xem ben duoi) — deu phai qua module nay. Module giu ``store.lock``
(flock) trong suot moi chu trinh doc-sua-ghi + ghi snapshot kieu
tmp+rename + append ``events.jsonl`` kem flush/fsync.

Kho nam duoi goc du lieu (mac dinh ``~/multibot/``)::

  data/center/events.jsonl      append-only: 1 dong/su kien
  data/center/tasks_state.json  snapshot trang thai hien tai tung viec
  data/center/seq.json          {"center_seq": N, "floor_seq": M}
  data/center/seen_state.json   bang chung fetch dau tien
                                per-(account_id, task_id)
  data/center/store.lock        flock
  data/center/archive/          ban sao su kien/viec da cat tia
  data/center/files/            file dinh kem (v0.2.5): <file_id>
                                (bytes, 600) + <file_id>.meta.json
                                (sidecar, 600); thu muc 700
  data/center/drafts.json       kho nhap theo phong (v0.3.0, T3c):
                                {"version": 1, "owner": {room: text}}
  data/center/read_state.json   moc seq da doc/phong cua chu nhan
                                (v0.3.0, T3c): {"version": 1,
                                "owner": {room: seq}} — chi chu nhan
  ui-config/center.json         cau hinh (ngay tao + overdue_severe_hours)
  ui-config/accounts.json       danh sach tai khoan + co
                                ``center_participating`` (chi DOC co)

Thu muc ``data/center/`` 700, file kho 600. Khong secret nao o day.

Quy tac quan trong (thiet ke v0.2.2):

- 1 so thu tu chung ``center_seq`` cho ca viec + tin. Tao viec ghi 2
  dong lien tiep trong cung 1 lan giu khoa: viec seq N, tin
  ``giao-viec`` tu sinh seq N+1 (C-3). Neu chet giua chung, viec thanh
  "viec mo coi" (co dong tao viec, chua co tin): viec VAN duoc coi la
  da tao; store tu bu tin khi phat hien (retry cung ``client_key``
  hoac rebuild) — V2-NS-03.
- ``seen_at``: CHI module nay ghi, moc = thoi diem store commit xong
  ghi (gio hub, ISO-8601 kem offset), CHI cho lan fetch dau tien ma
  response feed thuc su chua viec do, do chinh ``assigned_to`` thuc
  hien. Lay le qua ``GET /tasks/<id>`` KHONG tinh ``seen_at`` (C-2).
- Chuyen tay (R5): reset ve ``moi``, ``seen_at`` ve ``null``; store
  xoa muc ``seen_state.json`` cua viec do; rebuild chi lay moc sau
  lan chuyen tay gan nhat (nguon moc: ``history.at`` — 2B-GC-04).
- Tin ``bao-cao`` thu 2 tro di sau ``da-bao-xong`` (V3-GC-01): chi
  luu + hien, khong doi trang thai, khong tinh lai la bao xong.
  Tieu chi ghep noi "cung luot outbox": chi tin ``bao-cao`` DAU TIEN
  cho viec do co ``seq`` lon hon ``seq`` cua su kien chuyen trang
  thai ``da-bao-xong`` gan nhat moi tinh la bao xong; tin sau do la
  bao tien do bo sung (``report_role`` = "progress").
- Prune (SUY LUAN — nhu queue prune 5000/30 ngay): chi cat su kien
  co ``seq <= watermark`` (watermark = seq nho nhat cac tai khoan
  da keo; tai khoan im lang qua 30 ngay bi loai khoi min — NS-10);
  chua co cursor thi chi cat theo tuoi. Truoc khi cat, chep sang
  ``archive/`` (ca viec + tin). Snapshot ``tasks_state.json`` duoc
  giu nguyen khi prune (viec van tra duoc qua GET /tasks/<id>).
- Chan mau toi thieu R6: ``find_secret_like`` — 5 lop mau (center
  secret / queue secret / sync secret / bot token / mat khau UI)
  + 1 mau chung bat dang "secret/token/... = gia tri". Chi chan
  mau da biet; khong bat duoc moi dang lo (TS2 — rui ro con lai
  chu nhan da chap nhan). Test dung MAU GIA DANG, khong secret that.

Chi dung thu vien chuan Python. Khong doc token bot, khong doc
hang doi bot, khong ghi file cua tai. Log (neu co) chi metadata.
"""

import fcntl
import hashlib
import json
import os
import re
import secrets as _secrets
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

CENTER_VERSION = 1
SCHEMA_VERSION = 1  # schema tin nhan (1/2/3/4 theo
# message_schema_version). GIU NGUYEN = 1 (D1(h), quyet qua dem
# 20/11): tin hub tu sinh (_assign_message_record) khong bao gio
# co to_account la danh sach (chi null hoac chuoi 1 nguoi) nen
# khong can version 4; neu sau nay hub tu sinh tin dang danh
# sach thi moi doi hang nay.
TASK_SCHEMA_VERSION = 2  # schema việc v2 (v0.4.0): assigned_to là danh sách

TASK_KINDS = ("app", "nghien-cuu", "viet", "vanhanh", "khac")
TASK_STATUSES = ("moi", "da-nhan", "dang-lam", "da-bao-xong",
                 "da-xac-nhan", "huy", "da-xoa")
TERMINAL_STATUSES = ("da-xac-nhan", "huy", "da-xoa")
MESSAGE_KINDS = ("giao-viec", "hoi", "bao-cao")
# Tin POST /messages duoc phep gui tay: giao-viec CHI hub tu sinh.
POSTABLE_MESSAGE_KINDS = ("hoi", "bao-cao")

MAX_TITLE_LEN = 200          # ky tu Unicode (GC-18)
MAX_TASK_BODY_LEN = 10000    # ky tu Unicode (GC-19)
MAX_MESSAGE_BODY_LEN = 5000  # ky tu Unicode (GC-19)
MAX_NOTE_LEN = 5000          # ky tu Unicode (GC-19)
PRUNE_MAX_EVENTS = 5000      # SUY LUAN
PRUNE_MAX_AGE_DAYS = 30      # SUY LUAN
TYPING_TTL_SECONDS = 90  # v0.6.0, T3h — tin hieu "dang tra loi" tu
# het sau 90 giay (DA CHOT, §2d); GIAO DIEN kiem tra khi doc.
HUB_SOURCE = "hub"  # v0.6.0, T3h — D3: truong source cua tin hub tu
# sinh; thieu truong source = KHONG phai tin hub.
DEFAULT_OVERDUE_SEVERE_HOURS = 24  # NS-8, doi duoc qua center.json
OVERDUE_SEVERE_HOURS_MIN = 1    # SPEC TT20 (v0.5.0)
OVERDUE_SEVERE_HOURS_MAX = 168  # SPEC TT20 (v0.5.0)

# --- Don dep tu dong (v0.5.0, T3f — SPEC TT19, DESIGN §3.8/§6) -------
PRUNE_HOUR = 21  # gio don co dinh, gio Asia/Saigon (Q2 — KHONG co o
# dat gio; hen gio he thong chay theo gio dia phuong cua PC).
PRUNE_DAY_VALUES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PRUNE_RETENTION_DAYS_VALUES = (7, 15, 30, 60, 120)
DEFAULT_PRUNE_DAY = "sun"  # Chu nhat (Q2)
DEFAULT_PRUNE_RETENTION_DAYS = 30  # Q3
DEFAULT_PRUNE_NEAR_FULL_FRACTION = 0.8  # 80% tong kho (Q2)
PRUNE_NEAR_FULL_MIN = 0.5  # SPEC TT19
PRUNE_NEAR_FULL_MAX = 0.95  # SPEC TT19
# Cac khoa duoc phep trong center.json (khoa la o POST -> tu choi
# toan bo — SPEC TT19/DESIGN §11; khoa la DA CO trong file thi giu
# nguyen khi ghi lai — GC-02).
CENTER_CONFIG_KEYS = ("prune_day", "prune_retention_days",
                      "prune_near_full_fraction", "overdue_severe_hours",
                      "shared_links_open_to_all", "file_store_dir",
                      "backup_dir")
# (Link chung, D-LC-16 — 21/11) Co "mo Link chung cho moi tai
# khoan", bool, mac dinh False. DIEN GIAI THEO DAP AN DA DUYET
# 17:31 21/11 (nghia (c) + luu san co): co DUOC LUU SAN de sau
# nay gan hanh vi ma khong phai doi schema, nhung CHUA GAN hanh
# vi mo rong nao — route them/xoa + render form/nut xoa lam viec
# nhu cu bat ke co true/false (D-LC-15/D-LC-17: cho cam san —
# placeholder, chua phai cong quyen that vi session UI khong mang
# account_id, xem §5.1 thiet ke). Doi sau khoi tuong co da co tac
# dung.
DEFAULT_SHARED_LINKS_OPEN_TO_ALL = False
PRUNE_TRIGGER_VALUES = ("schedule", "near_full", "manual")
# Muc bao loi van hanh theo tai khoan (03/12): khoa
# "center_alert_level" trong accounts.json. serious = chi DM
# canh bao nghiem trong; all = DM moi canh bao du dieu kien;
# off = khong DM, chi ghi file/tab Canh bao. Vang/la -> serious.
CENTER_ALERT_LEVELS = ("serious", "all", "off")
DEFAULT_CENTER_ALERT_LEVEL = "serious"


def normalize_center_alert_level(value):
    return value if isinstance(value, str) \
        and value in CENTER_ALERT_LEVELS else DEFAULT_CENTER_ALERT_LEVEL

# --- Kho file dinh kem (v0.2.5, Q-C7 — SPEC TT16, doc 10 §5.7) --------
MAX_FILE_BYTES = 200 * 1024 * 1024        # 200 MB/file — DOI 02/12 (noi tu 50 MB)
MAX_FILE_STORE_BYTES = 4 * 1024 * 1024 * 1024  # 4 GB tong kho — DOI 02/12 (noi tu 2 GB)
MAX_CHILD_TASKS = 20  # tran viec con cho 1 viec me co truong nhom (02/12)
MAX_FILE_NAME_LEN = 200  # ky tu Unicode (cung cap voi tieu de viec)
# File khong co tin tham chieu xoa sau 7 ngay; lich don chay theo
# SPEC TT19 (v0.5.0): lich theo ngay 21:00 + tu don khi kho gan day
# + nut "Don ngay" — file co the nam lai toi da ~14 ngay neu chi
# cho lich tuan (7 ngay cho du tuoi + toi da 7 ngay toi ky don).
FILE_UNREFERENCED_MAX_AGE_DAYS = 7
FILE_ID_RE = re.compile(r"^f-[0-9a-f]{12}$")

ACCOUNT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
TASK_ID_RE = re.compile(r"^t-[0-9a-f]{12}$")
MSG_ID_RE = re.compile(r"^m-[0-9a-f]{12}$")

# --- Phong chat rieng (v0.3.0, T3c — SPEC TT6/TT17, DESIGN §6) -------
ROOM_CHUNG = "chung"  # khung chung (mac dinh khi mo tab)
MAX_MENTIONS = 5  # account_id/tin (SUY LUAN — doc 10 §13; tach o T3d)
ROOM_RE = re.compile(r"^(chung|dm:[a-z0-9][a-z0-9-]{0,31})$")
# Tag ten giai doan 1 (v0.3.0, T3d — SPEC TT18, NS-02): chi khop
# "@<account_id>" go tay. Lookbehind chan khop giua tu/email
# (vd "a@muse-chinh" khong phai tag); token khong gioi han do dai
# o regex de khong khop dut 1 phan cua token dai (chi toan bo
# token duoc kiem tra voi danh sach tai khoan).
MENTION_RE = re.compile(r"(?<![A-Za-z0-9_])@([a-z0-9][a-z0-9-]*)")
# Marker dac biet cho "@tất cả"/"@all" (fix gop 21/11, Q-FIX-02):
# ``parse_mentions`` tra marker nay NHU 1 phan tu cua danh sach
# mentions (chua "@" + khoang trang nen khong trung mau
# ACCOUNT_ID_RE); ``_filter_tag_assignees`` mo rong thanh danh
# sach tai khoan center_participating=true. Marker KHONG tinh vao
# tran 5 (tran dem tren danh sach mentions hop le, khong dem
# marker) — "@tất cả" + 5 mention khac van khong 400; tai khoan
# thu 6 tro di mo rong du, khong cat bot, khong 400.
MENTION_ALL_MARKER = "@tất cả"
# Regex quet hop nhat (fix gop 21/11, S2-a/S2-c — thay MENTION_RE
# trong parse_mentions): khop tren ban sao body da lowercase + gon
# khoang trang, cho phep khoang trang sau @ ("@ muse-1992-a"),
# khong phan biet hoa/thuong ("@MUSE-CHINH"). Nhanh "@tất cả"
# phai thu TRUOC nhanh ten thuong — neu khong "@tất" chi khop
# "t" roi roi vao danh sach token bi bo. Cac dang viet chap nhan:
# "tất cả", "tat-ca", "tất-cả", "all" (ke ca "@  tất cả").
MENTION_SCAN_RE = re.compile(
    r"(?<![A-Za-z0-9_])@\s*(tất cả|tat-ca|tất-cả|all)(?![a-z0-9-])"
    r"|(?<![A-Za-z0-9_])@\s*([a-z0-9][a-z0-9-]*)")


def _as_assignee_list(value):
    """Chuan hoa ``assigned_to`` (chuoi v1 hoac danh sach v2) ->
    danh sach (rong neu khong hop le). Dung o moi noi doc ban ghi
    viec — ban ghi v1 cu (chuoi) doc tuong thich nhu danh sach
    1 nguoi (doc 10 §2.1)."""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [item for item in value
                if isinstance(item, str) and item]
    return []


def _as_to_account_list(value):
    """Chuan hoa ``to_account`` (v0.6.0, T3l — D1(i), SPEC TT6):
    None -> None; chuoi v1-v3 -> [chuoi] (danh sach 1 nguoi);
    danh sach v4 -> giu nguyen cac phan tu; kieu khac ->
    ValueError. Theo mau ``_as_assignee_list()`` cua
    ``assigned_to`` (v1 -> v2). Dung truoc khi bam dedupe
    (``_fingerprint_message``) de chuoi cu va danh sach 1 nguoi
    co cung dau van tay, va de kiem tra Luat 2 khong phu thuoc
    dang luu (chuoi hay danh sach)."""
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return list(value)
    raise ValueError("to_account phai la None, chuoi hoac danh sach")


def _tag_task_suppressed(from_account, to_account):
    """Tag chi nhac ten, KHONG sinh viec khi mot trong hai dieu
    kien dung:

    - Nguoi gui khong phai chu nhan (``from_account != "owner"``):
      quyet 28/11/2026 — tag cua tai khoan Muse chi nhac ten de
      cat viec nhieu tu tin tra loi; muon giao viec thi dung duong
      tao viec chinh thuc.
    - Tin da ghi ro ``to_account`` (chuoi hoac danh sach khong
      rong): Luat 2 cu, ap ca tin chu nhan qua o "Gui cho:".

    Chi tin chu nhan go ``@ten`` ma khong ghi ``to_account`` moi
    sinh viec theo P2. Kieu ``to_account`` la o tin chu nhan thi
    tra False (an toan: P2 nhu cu)."""
    if from_account != "owner":
        return True
    try:
        targets = _as_to_account_list(to_account)
    except ValueError:
        return False
    return bool(targets)


def _normalize_assignees(assigned_to, allow_over_cap=False):
    """Kiem tra + chuan hoa danh sach nguoi nhan luc tao/chuyen tay:
    chuoi -> [chuoi]; danh sach -> bo trung (giu thu tu); 1..5 nguoi
    (MAX_MENTIONS); moi muc khop mau account_id. Sai -> CenterError
    400. ``allow_over_cap=True`` (fix gop 21/11, Q-FIX-02): mien
    tran 5 cho danh sach da mo rong tu marker "@tất cả" — tai khoan
    thu 6 tro di van duoc giao, khong cat bot, khong 400."""
    if isinstance(assigned_to, str):
        assigned_to = [assigned_to]
    if not isinstance(assigned_to, list) or not assigned_to:
        raise CenterError(400, "bad_assigned_to")
    seen = set()
    out = []
    for item in assigned_to:
        if not isinstance(item, str) or not ACCOUNT_ID_RE.match(item):
            raise CenterError(400, "bad_assigned_to")
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    if len(out) > MAX_MENTIONS and not allow_over_cap:
        raise CenterError(400, "too_many_assignees")
    return out


def _normalize_task(task):
    """Chuan hoa ban ghi viec ve dang v2 (chi trong bo nho): assigned_to
    thanh danh sach; them reported_by/refused_by/source_msg_id mac
    dinh khi thieu (ban ghi v1 cu)."""
    task = dict(task)
    task["assigned_to"] = _as_assignee_list(task.get("assigned_to"))
    if not isinstance(task.get("reported_by"), list):
        task["reported_by"] = []
    else:
        task["reported_by"] = [a for a in task["reported_by"]
                               if isinstance(a, str)]
    if not isinstance(task.get("refused_by"), list):
        task["refused_by"] = []
    else:
        task["refused_by"] = [a for a in task["refused_by"]
                              if isinstance(a, str)]
    if "source_msg_id" not in task:
        task["source_msg_id"] = None
    # (02/12) Truong nhom + viec me: ban ghi cu thieu -> None.
    if not isinstance(task.get("leader_account"), str):
        task["leader_account"] = None
    if not isinstance(task.get("parent_task_id"), str):
        task["parent_task_id"] = None
    return task


def parse_mentions(body, known_accounts):
    """Tach mention tu ``body`` (1 cho duy nhat — NS-02, T3d).

    Tra ve danh sach account_id + "owner" theo thu tu xuat hien
    dau tien (trung lap lay 1 lan), hoac None neu khong tag ai.
    Mention khong ton tai (khong trong ``known_accounts`` va khac
    "owner") thi BO khoi danh sach, giu nguyen chu "@..." trong
    body lam chu thuong, tin van ghi (Q-V030-1).

    (Fix gop 21/11, S2-a/S2-c, Q-FIX-02) Chuan hoa truoc khi khop:
    lowercase + gon khoang trang, cho phep khoang trang sau @
    ("@ muse-1992-a", "@MUSE-CHINH" deu nhan). "@tất cả"/"@all"
    (cac dang "tất cả", "tat-ca", "tất-cả", "all", ke ca "@  tất
    cả") tra marker dac biet ``MENTION_ALL_MARKER`` — KHONG mo
    rong o day (ham khong nhan co tham gia, khong doi chu ky);
    viec mo rong lam o ``_filter_tag_assignees``. Tran
    MAX_MENTIONS dem tren danh sach mentions hop le, KHONG dem
    marker — "@tất cả" + 5 mention khac van khong 400. Qua tran
    (tinh tren danh sach hop le, sau khi bo trung) -> CenterError
    400 "too_many_mentions", khong ghi gi (nguoi gui tach thanh
    nhieu tin roi gui lai — khong tu bo tag thua lang le).
    """
    found = []
    seen = set()
    names = 0
    text = re.sub(r"\s+", " ", (body or "").lower())
    for match in MENTION_SCAN_RE.finditer(text):
        if match.group(1) is not None:
            if MENTION_ALL_MARKER in seen:
                continue
            seen.add(MENTION_ALL_MARKER)
            found.append(MENTION_ALL_MARKER)
            continue
        name = match.group(2)
        if name in seen:
            continue
        seen.add(name)
        if name == "owner" or name in known_accounts:
            found.append(name)
            names += 1
    if names > MAX_MENTIONS:
        raise CenterError(400, "too_many_mentions")
    return found or None


def find_unknown_mentions(body, known_accounts):
    """Danh sach "@token" bi bo vi ten khong co that (fix gop
    21/11, S2-b — de UI canh bao + hoi xac nhan truoc khi gui).

    Quet bang cung regex + cung chuan hoa nhu ``parse_mentions``;
    tra token (dang chu thuong) theo thu tu xuat hien dau tien, bo
    trung. Chi gom token khong phai "owner", khong trong
    ``known_accounts`` va khong phai marker "@tất cả". THU TU BAT
    BUOC: nhanh "@tất cả" + chuan hoa chay TRUOC khi tinh danh
    sach nay — neu khong "@tất cả" se bi bao thanh token "t"
    ("t khong co that"). Tra [] neu khong co token nao bi bo."""
    unknown = []
    seen = set()
    text = re.sub(r"\s+", " ", (body or "").lower())
    for match in MENTION_SCAN_RE.finditer(text):
        if match.group(1) is not None:
            continue
        name = match.group(2)
        if name in seen:
            continue
        seen.add(name)
        if name != "owner" and name not in known_accounts:
            unknown.append(name)
    return unknown


def parse_room(value):
    """Chuan hoa phong: None/rong -> "chung"; hop le -> gia tri;
    sai mau -> CenterError 400 "bad_room"."""
    if value is None or value == "":
        return ROOM_CHUNG
    if isinstance(value, str) and ROOM_RE.match(value):
        return value
    raise CenterError(400, "bad_room")


def message_schema_version(room, mentions, has_file, to_account=None):
    """Quy tac v4 (v0.6.0, T3l — D1(h), SPEC TT6): = 4 khi
    ``to_account`` la danh sach (ke ca danh sach 1 nguoi);
    = 3 khi room khac "chung" hoac mentions khong rong;
    = 2 khi CHI co file; = 1 khi chi text. Quy tac 4 thang quy
    tac 3; quy tac 3 thang quy tac 2; mentions rong/None khong
    tang version. Chuoi cu (v1-v3) khong phai danh sach nen giu
    luat cu — tuong thich nguoc."""
    if isinstance(to_account, list):
        return 4
    if room != ROOM_CHUNG or (mentions is not None and len(mentions) > 0):
        return 3
    if has_file:
        return 2
    return 1

# --- Bang chuyen doi trang thai (doc 10 §2.2) ---------------------------
# Moi luat: tap vai tro duoc phep + note co bat buoc khong.
# Vai tro: "assigned_to" (tai khoan nhan), "assigned_from" (nguoi giao),
# "owner" (chu nhan — chi qua UI o T3, khong qua receiver).
# Rieng moi -> huy co 2 luat: assigned_to tu choi viec (note bat buoc,
# quyet R4) va assigned_from/owner huy (khong can note).
TRANSITIONS = {
    ("moi", "da-nhan"): [{"by": ("assigned_to",), "note_required": False}],
    ("moi", "huy"): [
        {"by": ("assigned_to",), "note_required": True},
        {"by": ("assigned_from", "owner"), "note_required": False},
    ],
    ("da-nhan", "dang-lam"): [{"by": ("assigned_to",),
                                "note_required": False}],
    ("da-nhan", "huy"): [{"by": ("assigned_from", "owner"),
                           "note_required": False}],
    ("dang-lam", "da-bao-xong"): [{"by": ("assigned_to",),
                                   "note_required": False}],
    ("dang-lam", "huy"): [{"by": ("assigned_from", "owner"),
                           "note_required": False}],
    ("da-bao-xong", "da-xac-nhan"): [{"by": ("assigned_from", "owner"),
                                       "note_required": False}],
    ("da-bao-xong", "dang-lam"): [{"by": ("assigned_from", "owner"),
                                    "note_required": True}],
    ("da-bao-xong", "huy"): [{"by": ("assigned_from", "owner"),
                               "note_required": False}],
}

# --- Chan mau toi thieu R6 (quyet R6, 19/11) ---------------------------
# Thu tu quan trong: lop cu the truoc, mau chung sau. Moi mau la
# (nhan, regex, mo ta). Regex chi khop DANG "tu khoa + gia tri" hoac
# dang token dac thu (Telegram ``<so>:<chuoi>``, ``sk-...``) — khong
# khop chuoi ngau nhien dai de tranh chan nham van ban thuong.
# GIA TRI TRONG TEST CHI LA MAU GIA DANG ("TEST-FAKE-..."), khong bao
# gio la secret that hay gia dang that.
SECRET_LIKE_PATTERNS = (
    ("center_secret",
     re.compile(r"center[-_ ]?(fetch|push)?[-_ ]?secret\s*[:=]\s*\S+",
                re.IGNORECASE),
     "mau center secret"),
    ("queue_secret",
     re.compile(r"queue[-_ ]?secret\s*[:=]\s*\S+", re.IGNORECASE),
     "mau queue secret"),
    ("sync_secret",
     re.compile(r"sync[-_ ]?secret\s*[:=]\s*\S+", re.IGNORECASE),
     "mau sync secret"),
    ("bot_token",
     re.compile(r"(bot[-_ ]?token|telegram[-_ ]?token|zalo[-_ ]?token)"
                r"\s*[:=]\s*\S+|\b\d{5,}:[A-Za-z0-9_\-]{20,}\b"
                r"|\bsk-[A-Za-z0-9_\-]{8,}\b", re.IGNORECASE),
     "mau bot token"),
    ("ui_password",
     re.compile(r"(mat[-_ ]?khau[-_ ]?(ui|dang[-_ ]?nhap)"
                r"|ui[-_ ]?pass(word)?|ui[-_ ]?mat[-_ ]?khau)"
                r"\s*[:=]\s*\S+", re.IGNORECASE),
     "mau mat khau UI"),
    ("secret_generic",
     re.compile(r"\b(secret|token|password|mat[-_ ]?khau)\b"
                r"\s*[:=]\s*\S{8,}", re.IGNORECASE),
     "mau chung secret/token/password"),
)


def find_secret_like(text):
    """Tra ve nhan lop mau R6 khop trong ``text``, hoac None.

    Chi nhan dien mau da biet (TS2). Khong log/ghi gia tri khop.
    """
    if not isinstance(text, str) or not text:
        return None
    for label, pattern, _desc in SECRET_LIKE_PATTERNS:
        if pattern.search(text):
            return label
    return None


def _disposition_filename(file_name):
    """Ten file an toan cho header Content-Disposition: ban ASCII
    (khong dau ngoac/keo) + ban RFC 5987. Dung chung cho ca
    attachment va inline (chi khac tu dau)."""
    from urllib.parse import quote

    safe = "".join(ch for ch in (file_name or "")
                   if ch.isascii() and ch not in '"\\')
    safe = safe.strip() or "file"
    return safe, quote(file_name or "file", safe="")


def attachment_disposition(file_name):
    """Gia tri header Content-Disposition an toan cho tai file ve.

    Luon ``attachment`` (trinh duyet tai ve, khong mo inline) +
    ``filename*`` RFC 5987 (ten da kiem tra CR/LF luc tai len, quote
    them de chac). Ten fallback ASCII cho trinh duyet cu.
    """
    safe, quoted = _disposition_filename(file_name)
    return ('attachment; filename="%s"; filename*=UTF-8\'\'%s'
            % (safe, quoted))


def inline_disposition(file_name):
    """Gia tri header Content-Disposition de trinh duyet MO inline
    (chi dung cho anh da biet — caller kiem tra duoi truoc bang
    ``ui_pages.image_content_type``). Ten xu ly giong
    ``attachment_disposition``, chi doi ``attachment`` thanh
    ``inline`` (xem truoc anh phuong an A, 21/11 — SPEC TT16)."""
    safe, quoted = _disposition_filename(file_name)
    return ('inline; filename="%s"; filename*=UTF-8\'\'%s'
            % (safe, quoted))


class CenterError(Exception):
    """Loi nghiep vu trung tam, mang theo ma HTTP + ma loi JSON."""

    def __init__(self, http_status, error, detail=None, code=None):
        super().__init__(error)
        self.http_status = http_status
        self.error = error
        self.detail = detail
        # (FIXL C3) Ma loi rieng, vd "transition_forbidden" — chi
        # nhanh change_status sai vai tro gan; khong tai dung detail.
        self.code = code


def now_iso():
    """Gio hub hien tai, ISO-8601 kem offset (gio PC, dong bo NTP)."""
    return datetime.now().astimezone().isoformat()


def parse_iso_timestamp(text):
    """Parse ISO-8601 thanh datetime co mui gio; khong parse duoc -> None.

    Chuoi khong kem mui gio bi tu choi (tra None): do THIEU offset
    chu khong doan gio dia phuong — due_at/created_at/seen_at bat
    buoc kem offset (NS-24).
    """
    if not isinstance(text, str) or not text.strip():
        return None
    cleaned = text.strip()
    if cleaned.endswith(("Z", "z")):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _write_json_atomic(path, data, mode=0o600):
    """Ghi JSON kieu tmp+rename + fsync (ghi hong thi file cu con)."""
    path = Path(path)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, json.dumps(data, ensure_ascii=False).encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp_path, mode)
    except OSError:
        pass
    os.replace(tmp_path, path)


def _fingerprint_create(title, body, kind, assigned_to, due_at):
    """Dau van tay noi dung tao viec (dedupe client_key — V2-NS-09).
    assigned_to chuan hoa ve danh sach truoc khi bam: chuoi v1 va
    danh sach v2 1 nguoi co cung dau van tay."""
    blob = json.dumps([title, body, kind,
                       _as_assignee_list(assigned_to), due_at],
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _fingerprint_message(message):
    """Dau van tay noi dung tin (dedupe client_key — V2-NS-09):
    kind + body + room + task_id + to_account + file_id.
    (v0.6.0, T3l — D1(i)): ``to_account`` chuan hoa ve danh sach
    TRUOC KHI bam (dang ``_as_to_account_list()``) de chuoi v1
    va danh sach v4 1 nguoi co cung dau van tay — gui lai cung
    ``client_key`` sau nang cap khong 409 oan. Kieu la -> giu
    nguyen gia tri (khong crash duong dedupe)."""
    file_id = None
    file_meta = message.get("file")
    if isinstance(file_meta, dict):
        file_id = file_meta.get("file_id")
    elif isinstance(message.get("file_id"), str):
        file_id = message.get("file_id")
    try:
        to_account = _as_to_account_list(message.get("to_account"))
    except ValueError:
        to_account = message.get("to_account")
    blob = json.dumps([message.get("kind"), message.get("body"),
                       message.get("room"), message.get("task_id"),
                       to_account, file_id],
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def typing_entry_is_live(entry, now=None):
    """True khi muc typing con han (started_at + 90 giay > now).
    Dau moi TTL duy nhat (NS-23): GIAO DIEN kiem tra khi doc;
    receiver khong tu xoa theo gio (chi xoa khi tin hoi that vao
    dung phong — xem append_message)."""
    if not isinstance(entry, dict):
        return False
    started_at = entry.get("started_at")
    if isinstance(started_at, bool) \
            or not isinstance(started_at, (int, float)):
        return False
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    return started_at + TYPING_TTL_SECONDS > now


def read_typing(root):
    """Doc data/center/typing.json -> {account_id: {room: entry}}.
    CHI DOC. File thieu/hong/khong phai dict -> {}."""
    data = _read_json(Path(root) / "data" / "center" / "typing.json")
    return data if isinstance(data, dict) else {}


# --- Phong dang chat do (v0.6.0, T3i — DESIGN §8.5) -------------------
# File data/center/chat_ui_state.json (600):
# {"version": 1, "owner": {"last_room": "chung", "updated_at": null}}
# Chi chua ma phong + gio ghi; khong secret, khong noi dung tin.
CHAT_UI_STATE_VERSION = 1


def _chat_ui_state_path(root):
    return Path(root) / "data" / "center" / "chat_ui_state.json"


def get_last_chat_room(root):
    """Phong chu nhan dang chat do (luu phia may chu).

    File thieu/hong/gia tri khong hop le -> "chung"; file hong thi
    ve mac dinh, KHONG ghi de file hong (cung luat fallback nhu
    ui_prefs.json). Phong luu khong con ton tai thi lop goi (UI)
    rot lang le ve "chung" (Q-V060-11)."""
    data = _read_json(_chat_ui_state_path(root))
    if isinstance(data, dict) and isinstance(data.get("owner"), dict):
        room = data["owner"].get("last_room")
        if isinstance(room, str) and ROOM_RE.match(room):
            return room
    return ROOM_CHUNG


def set_last_chat_room(root, room):
    """Luu phong dang chat do. Phong khong hop le (sai mau
    ``parse_room``) -> khong ghi gi. Tra ve True neu da ghi."""
    try:
        room = parse_room(room)
    except CenterError:
        return False
    path = _chat_ui_state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(
        path,
        {"version": CHAT_UI_STATE_VERSION,
         "owner": {"last_room": room,
                   "updated_at": now_iso()}},
        mode=0o600)
    return True


def read_accounts(root):
    """Doc ui-config/accounts.json -> {account_id: record}.

    CHI DOC. Co ``center_participating`` mac dinh false khi vang
    (TT9). Muc khong khop mau account_id hoac thieu display_name
    bi bo (khong crash, khong doan). File thieu/hong -> {}.
    """
    root = Path(root)
    data = _read_json(root / "ui-config" / "accounts.json")
    accounts = {}
    if isinstance(data, dict) and isinstance(data.get("accounts"), dict):
        for account_id, record in data["accounts"].items():
            if not isinstance(account_id, str) \
                    or not ACCOUNT_ID_RE.match(account_id):
                continue
            if not isinstance(record, dict):
                continue
            name = record.get("display_name")
            if not isinstance(name, str) or not name.strip():
                continue
            accounts[account_id] = {
                "display_name": name,
                "notes": record.get("notes") if isinstance(
                    record.get("notes"), str) else "",
                "created_at": record.get("created_at") if isinstance(
                    record.get("created_at"), str) else "",
                "center_participating": bool(
                    record.get("center_participating", False)),
                # (v0.6.0, T3l — SPEC TT25) Cong tac tat thao luan
                # tung tai khoan: khoa "center_discussion_enabled"
                # trong accounts.json, mac dinh True (mo). Vang
                # hoac gia tri la -> True, khong doan, khong crash.
                # Chi chu nhan bat/tat tren trang Tai khoan (ghi
                # audit); receiver doc co nay de tu choi 403
                # discussion_disabled.
                "center_discussion_enabled": (
                    record.get("center_discussion_enabled", True)
                    if isinstance(
                        record.get("center_discussion_enabled", True),
                        bool)
                    else True),
                # Muc bao loi theo tai khoan (03/12): vang/la ->
                # serious, khong crash.
                "center_alert_level": normalize_center_alert_level(
                    record.get("center_alert_level")),
            }
    return accounts


def load_center_config(root):
    """Doc ui-config/center.json -> cau hinh (khong secret, khong
    danh sach tai khoan). Thieu/hong -> mac dinh (NS-8). Thieu tung
    khoa -> mac dinh tung khoa; gia tri ngoai khoang cho phep -> coi
    nhu thieu khoa do (mac dinh), khong crash (v0.5.0, DESIGN §6)."""
    data = _read_json(Path(root) / "ui-config" / "center.json")
    config = {"version": 1, "created_at": None,
              "overdue_severe_hours": DEFAULT_OVERDUE_SEVERE_HOURS,
              "prune_day": DEFAULT_PRUNE_DAY,
              "prune_retention_days": DEFAULT_PRUNE_RETENTION_DAYS,
              "prune_near_full_fraction": DEFAULT_PRUNE_NEAR_FULL_FRACTION,
              "shared_links_open_to_all":
                  DEFAULT_SHARED_LINKS_OPEN_TO_ALL,
              "file_store_dir": "",
              "backup_dir": ""}
    if isinstance(data, dict):
        severe = data.get("overdue_severe_hours")
        if isinstance(severe, (int, float)) and not isinstance(severe, bool) \
                and OVERDUE_SEVERE_HOURS_MIN <= severe \
                <= OVERDUE_SEVERE_HOURS_MAX:
            config["overdue_severe_hours"] = severe
        if isinstance(data.get("created_at"), str):
            config["created_at"] = data["created_at"]
        day = data.get("prune_day")
        if isinstance(day, str) and day in PRUNE_DAY_VALUES:
            config["prune_day"] = day
        retention = data.get("prune_retention_days")
        if isinstance(retention, int) and not isinstance(retention, bool) \
                and retention in PRUNE_RETENTION_DAYS_VALUES:
            config["prune_retention_days"] = retention
        fraction = data.get("prune_near_full_fraction")
        if isinstance(fraction, (int, float)) \
                and not isinstance(fraction, bool) \
                and PRUNE_NEAR_FULL_MIN <= fraction <= PRUNE_NEAR_FULL_MAX:
            config["prune_near_full_fraction"] = float(fraction)
        flag = data.get("shared_links_open_to_all")
        if isinstance(flag, bool):
            config["shared_links_open_to_all"] = flag
        store_dir = data.get("file_store_dir")
        if isinstance(store_dir, str) and store_dir.strip():
            config["file_store_dir"] = store_dir.strip()
        backup_dir = data.get("backup_dir")
        if isinstance(backup_dir, str) and backup_dir.strip():
            config["backup_dir"] = backup_dir.strip()
    return config


def check_file_store_dir(path_text):
    """(02/12) Kiem duong dan thu muc luu file truoc khi luu: phai
    la duong dan tuyet doi, ton tai, la thu muc va ghi duoc (ghi
    thu 1 file tam roi xoa). Tra ve (Path, None) hoac (None, loi)."""
    if not isinstance(path_text, str) or not path_text.strip():
        return None, "đường dẫn thư mục lưu file trống"
    path = Path(path_text.strip())
    if not path.is_absolute():
        return None, "đường dẫn thư mục lưu file phải là đường dẫn tuyệt đối"
    if not path.is_dir():
        return None, "thư mục lưu file không tồn tại"
    probe = path / ".center-file-store-probe"
    try:
        fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
        probe.unlink()
    except OSError:
        return None, "thư mục lưu file không ghi được"
    return path, None


def validate_center_config_updates(updates):
    """Kiem tra dict cap nhat center.json (tu POST /api/settings/
    center). Tra ve (clean, loi): clean la dict gia tri da chuan hoa
    (chi cac khoa hop le); loi la chuoi tieng Viet hoac None.

    Khoa la -> loi (tu choi TOAN BO, khong ghi gi — SPEC TT19);
    gia tri ngoai khoang -> loi (400, khong ghi gi)."""
    if not isinstance(updates, dict):
        return None, "dữ liệu không hợp lệ"
    clean = {}
    for key, raw in updates.items():
        if key not in CENTER_CONFIG_KEYS:
            return None, "khóa không hợp lệ: %s" % key
        if key == "prune_day":
            if not isinstance(raw, str) or raw not in PRUNE_DAY_VALUES:
                return None, "ngày chạy dọn không hợp lệ"
            clean[key] = raw
        elif key == "prune_retention_days":
            if isinstance(raw, bool) or not isinstance(raw, int) \
                    or raw not in PRUNE_RETENTION_DAYS_VALUES:
                return None, ("thời gian giữ lại phải là một trong "
                              "7/15/30/60/120 ngày")
            clean[key] = raw
        elif key == "prune_near_full_fraction":
            if isinstance(raw, bool) \
                    or not isinstance(raw, (int, float)) \
                    or not PRUNE_NEAR_FULL_MIN <= raw <= PRUNE_NEAR_FULL_MAX:
                return None, "ngưỡng tự dọn phải trong khoảng 50–95%"
            clean[key] = float(raw)
        elif key == "overdue_severe_hours":
            if isinstance(raw, bool) or not isinstance(raw, int) \
                    or not OVERDUE_SEVERE_HOURS_MIN <= raw \
                    <= OVERDUE_SEVERE_HOURS_MAX:
                return None, "số giờ quá hạn phải trong khoảng 1–168"
            clean[key] = raw
        elif key == "shared_links_open_to_all":
            # (Link chung, D-LC-16) Nhanh bool: chi nhan True/False
            # that, gia tri khac -> 400. PHAI kiem isinstance(raw,
            # bool) o nhanh nay — isinstance(True, int) la True nen
            # neu de lọt vao nhanh so thi True bi nhan nhu so 1.
            if not isinstance(raw, bool):
                return None, "giá trị không hợp lệ"
            clean[key] = raw
        elif key == "file_store_dir":
            # (02/12) Rong = quay ve thu muc mac dinh center/files.
            if not isinstance(raw, str):
                return None, "đường dẫn thư mục lưu file không hợp lệ"
            if not raw.strip():
                clean[key] = ""
            else:
                _path, error = check_file_store_dir(raw)
                if error is not None:
                    return None, error
                clean[key] = raw.strip()
        elif key == "backup_dir":
            # (03/12) Rong = thu muc sao luu mac dinh
            # ~/multibot/backups. Khac rong: duong dan tuyet doi,
            # ton tai, ghi thu duoc (cung kiem nhu thu muc luu
            # file) truoc khi luu.
            if not isinstance(raw, str):
                return None, "đường dẫn thư mục sao lưu không hợp lệ"
            if not raw.strip():
                clean[key] = ""
            else:
                _path, error = check_file_store_dir(raw)
                if error is not None:
                    return None, error.replace(
                        "thư mục lưu file", "thư mục sao lưu")
                clean[key] = raw.strip()
    return clean, None


@contextmanager
def _center_config_lock(root):
    """Khoa flock rieng cho chu trinh doc-sua-ghi center.json (cung
    mau _ui_prefs_lock — khong dung chung lock voi ui_prefs de doi
    cai dat khong chan toggle node)."""
    lock_path = Path(root) / "ui-config" / "center.json.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def save_center_config(root, updates):
    """Ghi cac khoa da kiem tra (validate truoc) vao
    ui-config/center.json: flock + tmp+rename, quyen 600.

    Khoa la DA CO trong file duoc giu nguyen (GC-02 — chi tu choi
    khoa la o POST moi, tranh mat du lieu khi rollback phien ban).
    Tra ve dict cau hinh day du sau khi ghi (da chuan hoa)."""
    root = Path(root)
    path = root / "ui-config" / "center.json"
    with _center_config_lock(root):
        data = _read_json(path)
        if not isinstance(data, dict):
            data = {}
        # GC-G02 (T3m): giu nguyen version hien co neu la so nguyen
        # >= 1 (nhu save_alert_settings); chi dat version = 1 khi
        # thieu/khong hop le. Khong tu tang version.
        version = data.get("version")
        if not isinstance(version, int) or isinstance(version, bool) \
                or version < 1:
            data["version"] = 1
        for key, value in updates.items():
            data[key] = value
        _write_json_atomic(path, data, mode=0o600)
    return load_center_config(root)


def load_center_cursors(root, state_path=None):
    """Doc cursor keo feed trung tam cua tung tai khoan tu muc
    ``center`` trong ``gateway-fetch-state.json`` (gateway ghi
    ``last_fetch_seq`` moi lan feed GET 200 — xem
    ``pc/gateway/gateway_main.py``). Tra ve dict
    {account_id: seq} cho cac tai khoan DANG THAM GIA, hoac None
    khi CHUA DU du kien de cat theo so luong:

    - 1 tai khoan dang tham gia chua co cursor (chua keo lan nao)
      -> None (watermark khong xac dinh -> chi cat theo tuoi,
      an toan hon mat tin — GC-F02, DESIGN §3.8);
    - khong co tai khoan nao dang tham gia -> {} (rong, cung chi
      cat theo tuoi).

    File trang thai thieu/hong -> coi nhu chua co cursor nao.
    """
    root = Path(root)
    path = Path(state_path) if state_path is not None \
        else root / "gateway-fetch-state.json"
    data = _read_json(path)
    center = data.get("center") if isinstance(data, dict) else None
    if not isinstance(center, dict):
        center = {}
    participating = [account_id for account_id, record
                     in read_accounts(root).items()
                     if record.get("center_participating")]
    if not participating:
        return {}
    cursors = {}
    for account_id in participating:
        entry = center.get(account_id)
        seq = entry.get("last_fetch_seq") \
            if isinstance(entry, dict) else None
        if not isinstance(seq, int) or isinstance(seq, bool) \
                or seq < 0:
            return None
        cursors[account_id] = seq
    return cursors


def read_prune_state(root):
    """Doc data/center/prune_state.json -> dict trang thai lan don
    cuoi hoac None (chua don lan nao / file thieu-hong). CHI DOC —
    chi lan don moi ghi (DESIGN §3.8/§6).

    Tuong thich file cu (GC-F01, T3m): file do ban T3f/T3g ghi chi
    co ``events_archived`` (thuc chat dem snapshot viec) thi coi
    gia tri do la ``tasks_archived``; file moi chi ghi
    ``tasks_archived``. Neu ca 2 khoa cung co thi ten moi thang.
    """
    data = _read_json(Path(root) / "data" / "center" / "prune_state.json")
    if not isinstance(data, dict):
        return None
    if data.get("last_prune_trigger") not in PRUNE_TRIGGER_VALUES:
        return None
    result = data.get("last_prune_result")
    if isinstance(result, dict) and "events_archived" in result:
        if "tasks_archived" not in result:
            result["tasks_archived"] = result.pop("events_archived")
        else:
            result.pop("events_archived")
    return data


def read_center_secret(root, account_id, kind):
    """Doc 1 secret trung tam (fetch/push) tu file 600.

    Doc lai moi lan goi de xoay secret khong can restart. Thieu/rong
    -> None (khong bao gio chap nhan secret rong). CAM dung lai
    secret bot (queue/sync) cho trung tam (TS1) — ham nay chi doc
    file ``center-<account_id>.<kind>_secret``.
    """
    if kind not in ("fetch", "push"):
        raise ValueError("kind secret trung tam phai la fetch/push")
    path = Path(root) / "secrets" / (
        "center-%s.%s_secret" % (account_id, kind))
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    first = text.splitlines()[0].strip() if text.splitlines() else ""
    if not first:
        return None
    return first.encode("utf-8")


def has_center_secrets(root, account_id):
    """True neu ca 2 file secret trung tam deu ton tai va khong rong."""
    return read_center_secret(root, account_id, "fetch") is not None \
        and read_center_secret(root, account_id, "push") is not None


class CenterStore:
    """Kho trung tam: single-writer qua flock + tmp+rename.

    Moi phuong thuc ghi giu ``store.lock`` trong suot chu trinh
    doc-sua-ghi; moi phuong thuc doc chi doc file (chiu dong do
    cuoi file nhu gateway doc queue).
    """

    def __init__(self, root):
        self.root = Path(root)
        self.center_dir = self.root / "data" / "center"
        self.events_path = self.center_dir / "events.jsonl"
        self.event_index_path = self.center_dir / "events.idx.jsonl"
        self.tasks_path = self.center_dir / "tasks_state.json"
        self.seq_path = self.center_dir / "seq.json"
        self.seen_path = self.center_dir / "seen_state.json"
        self.lock_path = self.center_dir / "store.lock"
        self.archive_dir = self.center_dir / "archive"
        self.files_dir = self.center_dir / "files"
        # Kho nhap theo phong + moc da doc (v0.3.0, T3c — DESIGN §8.2):
        # drafts.json {"version": 1, "owner": {room: text}} (chi chu);
        # read_state.json {"version": 1, "owner": {room: seq}} (moc da
        # doc cua chu nhan; khoa theo (owner, room) — chi chu nhan co
        # huy hieu). Ca 2 file 600, ghi qua store.lock nhu moi ghi kho.
        self.drafts_path = self.center_dir / "drafts.json"
        self.read_state_path = self.center_dir / "read_state.json"
        # Tin hieu "dang tra loi" (v0.6.0, T3h): typing.json
        # {account_id: {room: {"started_at": epoch}}} — ghi qua
        # store.lock nhu moi ghi kho; TTL 90 giay do giao dien kiem
        # tra khi doc.
        self.typing_path = self.center_dir / "typing.json"
        # (1.5.0) So dang ky truyen da xoa mem (thiet ke
        # xoa-mem-truyen 08/12/2026 §3.1):
        # toa_soan_deleted_stories.json trong cay data/center
        # (sao luu hang ngay bao phu), {slug: {deleted_by,
        # deleted_at, reason, parent_task_id}}.
        self.deleted_stories_path = (
            self.center_dir / "toa_soan_deleted_stories.json")
        self._repair_snapshot_on_startup()

    def _repair_snapshot_on_startup(self):
        """(Dot 2 HUB-02, 28/11) Snapshot lech events sau crash thi
        rebuild ngay luc khoi dong thay vi tra 404 vinh vien."""
        try:
            if not self.events_path.exists():
                return
            with self._locked():
                events = self._read_events_locked()
                tasks = self._read_tasks_locked()
            event_task_ids = {
                row.get("task_id") for row in events
                if row.get("kind") == "task" and row.get("task_id")}
            if event_task_ids - set(tasks):
                self.rebuild_tasks_state()
        except Exception:
            pass

    # -- khoa + doc/ghi thap -------------------------------------------
    @contextmanager
    def _locked(self):
        self.center_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.center_dir, 0o700)
        except OSError:
            pass
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    # -- tin hieu "dang tra loi" (v0.6.0, T3h) -------------------------
    def _read_typing_locked(self):
        data = _read_json(self.typing_path)
        return data if isinstance(data, dict) else {}

    def set_typing(self, account_id, room, started_at):
        """Ghi tin hieu typing cua 1 tai khoan vao 1 phong (ghi de —
        1 tin hieu/luot tra loi). Tu giu store.lock (khong goi khi
        dang giu khoa)."""
        if not isinstance(account_id, str) \
                or not ACCOUNT_ID_RE.match(account_id):
            raise CenterError(400, "bad_account_id")
        room = parse_room(room)
        if isinstance(started_at, bool) \
                or not isinstance(started_at, (int, float)) \
                or started_at <= 0:
            raise CenterError(400, "bad_body")
        with self._locked():
            data = self._read_typing_locked()
            rooms = data.get(account_id)
            if not isinstance(rooms, dict):
                rooms = {}
            rooms[room] = {"started_at": started_at}
            data[account_id] = rooms
            _write_json_atomic(self.typing_path, data)

    def clear_typing(self, account_id, room):
        """Xoa tin hieu typing cua 1 tai khoan o 1 phong (neu co)."""
        with self._locked():
            self._clear_typing_locked(account_id, room)

    def _clear_typing_locked(self, account_id, room):
        """Xoa muc typing. CHI goi khi dang giu khoa."""
        data = self._read_typing_locked()
        rooms = data.get(account_id)
        if not isinstance(rooms, dict) or room not in rooms:
            return
        del rooms[room]
        if rooms:
            data[account_id] = rooms
        else:
            del data[account_id]
        _write_json_atomic(self.typing_path, data)

    def _read_events_locked(self):
        """Doc events.jsonl (da giu khoa): list dict hop le theo seq."""
        try:
            data = self.events_path.read_bytes()
        except OSError:
            return []
        events = []
        for raw in data.split(b"\n"):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(row, dict) and isinstance(row.get("seq"), int) \
                    and not isinstance(row.get("seq"), bool):
                events.append(row)
        events.sort(key=lambda row: row["seq"])
        return events

    def _event_index_entry(self, row, offset, length):
        record = row.get("record") or {}
        file_meta = record.get("file") or {}
        return {
            "seq": row.get("seq"), "offset": offset, "length": length,
            "at": row.get("at"), "kind": row.get("kind"),
            "task_id": row.get("task_id") or record.get("task_id"),
            "msg_id": row.get("msg_id"),
            "room": record.get("room") or ROOM_CHUNG,
            "from_account": record.get("from_account"),
            "mentions": record.get("mentions") or [],
            "file_id": file_meta.get("file_id"),
            "deleted_seq": record.get("deleted_seq"),
            "deleted_file_id": record.get("deleted_file_id"),
        }

    def _build_event_index(self):
        entries = []
        try:
            data = self.events_path.read_bytes()
        except OSError:
            return entries
        offset = 0
        for raw in data.split(b"\n"):
            length = len(raw) + 1
            if raw.strip():
                try:
                    row = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    row = None
                if isinstance(row, dict) and isinstance(row.get("seq"), int):
                    entries.append(self._event_index_entry(
                        row, offset, len(raw)))
            offset += length
        entries.sort(key=lambda e: e["seq"])
        try:
            self.center_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.event_index_path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                for entry in entries:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
                handle.flush(); os.fsync(handle.fileno())
            os.replace(tmp, self.event_index_path)
        except OSError:
            pass
        return entries

    _index_cache = {}

    def _read_event_index(self):
        try:
            stat = self.events_path.stat()
            cache_key = (str(self.events_path), stat.st_size, stat.st_mtime_ns)
            cached = self._index_cache.get(cache_key)
            if cached is not None:
                return cached
            size = stat.st_size
            raw_lines = self.event_index_path.read_text(
                encoding="utf-8").splitlines()
            entries = [json.loads(line) for line in raw_lines if line.strip()]
        except (OSError, ValueError):
            return self._build_event_index()
        if not entries:
            return entries if size == 0 else self._build_event_index()
        last = entries[-1]
        if last.get("offset", 0) + last.get("length", 0) + 1 != size:
            return self._build_event_index()
        self._index_cache.clear()
        self._index_cache[cache_key] = entries
        return entries

    def _read_event_at(self, entry):
        try:
            with open(self.events_path, "rb") as handle:
                handle.seek(entry["offset"])
                raw = handle.read(entry["length"])
            row = json.loads(raw.decode("utf-8"))
            return row if isinstance(row, dict) else None
        except (OSError, ValueError, UnicodeDecodeError, KeyError):
            return None

    def _deleted_message_seqs(self, entries):
        return {e.get("deleted_seq") for e in entries
                if e.get("kind") == "message_deleted"}

    def _read_tasks_locked(self):
        data = _read_json(self.tasks_path)
        if isinstance(data, dict) and isinstance(data.get("tasks"), dict):
            tasks = {}
            for task_id, task in data["tasks"].items():
                if isinstance(task, dict):
                    tasks[task_id] = _normalize_task(task)
            return tasks
        return {}

    def _read_seq_locked(self, events=None):
        data = _read_json(self.seq_path)
        seq = None
        floor = 0
        if isinstance(data, dict):
            value = data.get("center_seq")
            if isinstance(value, int) and not isinstance(value, bool) \
                    and value >= 0:
                seq = value
            floor_value = data.get("floor_seq")
            if isinstance(floor_value, int) \
                    and not isinstance(floor_value, bool) \
                    and floor_value >= 0:
                floor = floor_value
        # (Dot 2 HUB-01, 28/11) Seq khong bao gio lui sau event da
        # ghi: crash giua ghi event va ghi seq.json khong sinh seq
        # trung nua.
        if events is None:
            events = self._read_events_locked()
        event_max = max((row["seq"] for row in events), default=0)
        seq = max(seq or 0, event_max)
        return seq, floor

    def _read_seen_locked(self):
        data = _read_json(self.seen_path)
        seen = {}
        if isinstance(data, dict) and isinstance(data.get("seen"), dict):
            for account, tasks in data["seen"].items():
                if isinstance(tasks, dict):
                    kept = {tid: stamp for tid, stamp in tasks.items()
                            if isinstance(tid, str)
                            and isinstance(stamp, str)}
                    if kept:
                        seen[account] = kept
        return seen

    def _write_tasks_locked(self, tasks):
        _write_json_atomic(self.tasks_path,
                           {"version": 1, "tasks": tasks})

    def _write_seq_locked(self, seq, floor=0):
        _write_json_atomic(self.seq_path,
                           {"center_seq": seq, "floor_seq": floor})

    def _write_seen_locked(self, seen):
        _write_json_atomic(self.seen_path, {"version": 1, "seen": seen})

    def _append_event_locked(self, events, seq, event):
        """Ghi 1 dong event (seq da gan) + fsync; cap nhat seq.json.

        ``events`` la list dang giu trong bo nho (de goi lien tiep
        trong cung 1 lan giu khoa khong can doc lai file).
        """
        event = dict(event)
        event["seq"] = seq
        existed = self.events_path.exists()
        self.center_dir.mkdir(parents=True, exist_ok=True)
        offset = self.events_path.stat().st_size if existed else 0
        raw = json.dumps(event, ensure_ascii=False)
        with open(self.events_path, "a", encoding="utf-8") as handle:
            handle.write(raw + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            with open(self.event_index_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(self._event_index_entry(
                    event, offset, len(raw.encode("utf-8"))),
                    ensure_ascii=False) + "\n")
                handle.flush(); os.fsync(handle.fileno())
        except OSError:
            pass
        if not existed:
            try:
                os.chmod(self.events_path, 0o600)
            except OSError:
                pass
        events.append(event)
        _floor = self._read_seq_locked(events)[1]
        self._write_seq_locked(seq, _floor)
        return event

    # -- doc cong khai (khong khoa ghi) ---------------------------------
    def read_events(self):
        """Doc events.jsonl chiu dong do (khong giu khoa ghi)."""
        try:
            data = self.events_path.read_bytes()
        except OSError:
            return []
        events = []
        for raw in data.split(b"\n"):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(row, dict) and isinstance(row.get("seq"), int):
                events.append(row)
        events.sort(key=lambda row: row["seq"])
        return events

    def get_task(self, task_id):
        """Lay ban ghi viec hien tai, hoac None."""
        with self._locked():
            return self._read_tasks_locked().get(task_id)

    def get_task_by_source(self, source_msg_id):
        """Lay viec tao tu tin tag co ``source_msg_id`` cho truoc,
        hoac None."""
        with self._locked():
            for task in self._read_tasks_locked().values():
                if task.get("source_msg_id") == source_msg_id:
                    return task
        return None

    def list_tasks(self):
        """Toan bo viec hien tai (dict task_id -> task)."""
        with self._locked():
            return self._read_tasks_locked()

    def latest_seq(self):
        data = _read_json(self.seq_path) or {}
        entries = self._read_event_index()
        return max(data.get("center_seq") or 0,
                   entries[-1]["seq"] if entries else 0)

    def get_feed(self, since, limit=100, room=None,
                 visible_rooms=None):
        """Su kien feed dang {seq, at, kind, task_id|msg_id, record}.

        ``kind`` feed la "task"/"message" (DESIGN §6); su kien doi
        trang thai / chuyen tay deu mang ban ghi viec sau thay doi.

        Loc theo phong (v0.3.0, T3c — SPEC TT7): tin chi tra khi
        phong cua tin nam trong ``visible_rooms`` (None = thay het
        — chu nhan tren UI); ``room`` chi dinh thi chi tra tin trong
        phong do. Viec (kind ``task``) KHONG theo phong — tra du nhu
        cu. Tin cu khong ghi ``room`` thi mac dinh ``"chung"``.
        ``latest_seq``/``floor_seq`` tinh tren TOAN BO log (khong
        loc) de cursor tien dung qua ca tin khong duoc thay; gioi
        han ``limit`` ap cho danh sach DA LOC (quet het log neu can
        de du 100 su kien thay duoc — tranh ket cung khi 100 su kien
        dau deu nam ngoai tam thay).
        """
        if room is not None:
            room = parse_room(room)
        entries = self._read_event_index()
        latest_data = _read_json(self.seq_path) or {}
        latest = latest_data.get("center_seq") or (
            entries[-1]["seq"] if entries else 0)
        seq_floor = latest_data.get("floor_seq") or 0
        floor = entries[0]["seq"] if entries else max(seq_floor, latest)
        deleted = self._deleted_message_seqs(entries)
        out = []
        for entry in entries:
            if entry["seq"] <= since:
                continue
            if entry["seq"] in deleted:
                continue
            row = self._read_event_at(entry)
            if row is None:
                continue
            kind = row.get("kind")
            if kind in ("task_created", "task_status", "task_reassigned"):
                item = {"seq": row["seq"], "at": row.get("at"),
                        "kind": "task", "task_id": row.get("task_id"),
                        "record": row.get("record")}
            elif kind in ("task_updated", "task_deleted",
                           "task_restored"):
                item = {"seq": row["seq"], "at": row.get("at"),
                        "kind": "task", "task_id": row.get("task_id"),
                        "record": row.get("record")}
            elif kind == "task_hard_deleted":
                item = {"seq": row["seq"], "at": row.get("at"),
                        "kind": "task_archived",
                        "task_id": row.get("task_id"),
                        "record": row.get("record") or {}}
            elif kind == "task_archived":
                item = {"seq": row["seq"], "at": row.get("at"),
                        "kind": "task_archived",
                        "task_id": row.get("task_id"),
                        "record": row.get("record") or {}}
            elif kind == "message":
                record = row.get("record") or {}
                msg_room = record.get("room") or ROOM_CHUNG
                if visible_rooms is not None \
                        and msg_room not in visible_rooms:
                    continue
                if room is not None and msg_room != room:
                    continue
                # Dong dau phong len ban ghi tra ve (tin cu v1/v2
                # thieu truong -> "chung") de moi ben doc thay cung
                # 1 dang.
                record["room"] = msg_room
                item = {"seq": row["seq"], "at": row.get("at"),
                        "kind": "message", "msg_id": row.get("msg_id"),
                        "record": record}
            elif kind in ("message_deleted", "file_deleted"):
                item = {"seq": row["seq"], "at": row.get("at"),
                        "kind": kind, "record": row.get("record") or {}}
            elif kind in ("story_deleted", "story_restored",
                          "story_purged"):
                # (1.5.0, §3.1/§8) Event truyen di qua feed nguyen
                # kind, task_id None, record mang slug. Phia Muse
                # chua tieu thu (§7, quyet (4)): fetcher gap kind
                # la chi log roi bo, khong doi trang thai viec nao.
                item = {"seq": row["seq"], "at": row.get("at"),
                        "kind": kind, "task_id": None,
                        "record": row.get("record") or {}}
            else:
                continue
            out.append(item)
            if len(out) >= limit:
                break
        return out, latest, floor

    def center_health(self):
        """So dem cho GET /health (khong noi dung nhay cam)."""
        accounts = read_accounts(self.root)
        participating = sum(1 for rec in accounts.values()
                            if rec.get("center_participating"))
        tasks = self.list_tasks()
        # (08/12, F4, §14.2) Viec thuoc truyen da xoa mem khong
        # tinh la viec mo / qua han nua.
        deleted_ids = set(self.toa_soan_deleted_task_slugs())
        now = datetime.now(timezone.utc)
        open_tasks = 0
        overdue = 0
        for task in tasks.values():
            if task.get("task_id") in deleted_ids:
                continue
            if task.get("status") in TERMINAL_STATUSES:
                continue
            open_tasks += 1
            due = parse_iso_timestamp(task.get("due_at"))
            if due is not None and now > due:
                overdue += 1
        entries = self._read_event_index()
        last_write_at = entries[-1].get("at") if entries else None
        latest = self.latest_seq()
        return {"accounts": participating, "open_tasks": open_tasks,
                "overdue_tasks": overdue, "latest_seq": latest,
                "last_write_at": last_write_at}

    # -- tao viec --------------------------------------------------------
    def create_task(self, caller, title, body, kind, assigned_to, due_at,
                    client_key, allow_over_cap=False,
                    leader_account=None, parent_task_id=None):
        """Tao viec + tu sinh tin giao-viec trong cung 1 lan giu khoa.

        Tra ve (task, duplicate). ``caller`` la assigned_from.
        ``assigned_to`` nhan chuoi (v1) hoac danh sach 1..5 (v2) —
        luu luon dang danh sach (schema v2). Kiem tra dinh dang o day;
        kiem tra tai khoan (ton tai / tham gia / co secret) do lop goi
        thuc hien truoc (can accounts.json + secret tren PC) — store
        chi nhan ``assigned_to`` da duoc kiem tra.
        ``allow_over_cap=True`` (spec #227, sua lech goi gop 22/11):
        mien tran 5 cho danh sach da mo rong tu "khong tick ai =
        tat ca" — giong Q-FIX-02 cho marker "@tất cả".
        """
        self._validate_task_fields(title, body, kind, due_at, client_key)
        assignees = _normalize_assignees(
            assigned_to, allow_over_cap=allow_over_cap)
        if caller in assignees:
            # Cam tu giao (R3, SUY LUAN).
            raise CenterError(400, "self_assign_forbidden")
        # (02/12) Truong nhom: viec me chi giao cho dung truong nhom.
        if leader_account is not None:
            if not isinstance(leader_account, str) \
                    or assignees != [leader_account]:
                raise CenterError(400, "bad_leader_account")
        # (02/12) Cam long truong nhom: viec con khong co truong nhom.
        if parent_task_id is not None:
            if not isinstance(parent_task_id, str) \
                    or not TASK_ID_RE.match(parent_task_id):
                raise CenterError(400, "bad_parent_task_id")
            if leader_account is not None:
                raise CenterError(400, "nested_leader_forbidden")
        fingerprint = _fingerprint_create(title, body, kind, assignees,
                                          due_at)
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            seq, _floor = self._read_seq_locked(events)
            # Dedupe theo client_key (V2-NS-09).
            for row in events:
                if row.get("kind") != "task_created":
                    continue
                if row.get("client_key") != client_key:
                    continue
                old = row.get("record") or {}
                old_fp = _fingerprint_create(
                    old.get("title"), old.get("body"), old.get("kind"),
                    old.get("assigned_to"), old.get("due_at"))
                if old_fp != fingerprint:
                    raise CenterError(409, "client_key_conflict")
                if (old.get("leader_account") or None) != leader_account \
                        or (old.get("parent_task_id") or None) \
                        != parent_task_id:
                    raise CenterError(409, "client_key_conflict")
                task_id = row.get("task_id")
                task = tasks.get(task_id) if task_id else None
                if task is None:
                    # (07/12, P2-2) Viec da bi xoa han (hoac archive)
                    # khoi snapshot: client_key chet theo viec.
                    # Khong tra ve ban ghi cu ("ghost": get_task
                    # van None) — goi lai cung key + cung noi dung
                    # cung 409 client_key_conflict nhu khi noi dung
                    # khac; muon tao lai viec thi dung key moi.
                    raise CenterError(409, "client_key_conflict")
                # Viec da co nhung tin giao-viec chua co -> bu tin truoc
                # roi moi tra (V2-NS-03).
                repaired = self._ensure_assign_message_locked(
                    events, seq, task)
                if repaired is not None:
                    seq = repaired
                return task, True
            # (02/12) Kiem viec me khi tao viec con: me phai ton tai,
            # caller phai la truong nhom cua me, me chua dong, han
            # con khong vuot han me, tran MAX_CHILD_TASKS viec con.
            if parent_task_id is not None:
                parent = tasks.get(parent_task_id)
                if parent is None:
                    raise CenterError(404, "parent_task_not_found")
                parent = _normalize_task(parent)
                if parent.get("parent_task_id"):
                    raise CenterError(400, "nested_leader_forbidden")
                if parent.get("leader_account") != caller:
                    raise CenterError(403, "not_parent_leader")
                if parent.get("status") in TERMINAL_STATUSES:
                    raise CenterError(409, "parent_task_closed")
                parent_due = parse_iso_timestamp(parent.get("due_at"))
                child_due = parse_iso_timestamp(due_at)
                if parent_due is not None and child_due is not None \
                        and child_due > parent_due:
                    raise CenterError(400, "child_due_exceeds_parent")
                child_count = sum(
                    1 for item in tasks.values()
                    if isinstance(item, dict)
                    and item.get("parent_task_id") == parent_task_id)
                if child_count >= MAX_CHILD_TASKS:
                    raise CenterError(400, "child_cap_reached")
            # (1.5.0, §4.3 + 08/12, N1/N2) Chan tao viec me
            # trung slug dang bi xoa mem HOAC trung slug live da
            # co — chi khi tieu de khop PARENT_TITLE_RE; viec
            # khong phai truyen khong bi anh huong. Duong chung
            # nen bao ca UI lan receiver (cung di qua create_task).
            reader = self._toa_soan_reader()
            parent_match = reader.PARENT_TITLE_RE.match(title or "")
            if parent_match:
                self._check_parent_slug_available_locked(
                    reader, tasks, parent_match.group(1))
            # (08/12, F3, §14.1) Dong bang cay truyen da xoa mem:
            # (a) viec con co parent_task_id tro ve cay da xoa
            # (ke ca tieu de khong khop mau truyen); (b) viec
            # cong / chuong / gian-khung / kiem-lo co tieu de
            # khop slug trong registry. Viec me PARENT giu ma
            # slug_deleted / duplicate_slug o tren, khong doi.
            if parent_task_id is not None or parent_match is None:
                deleted = \
                    self._read_deleted_stories_best_effort_locked()
                if deleted:
                    if parent_task_id is not None:
                        mapping = self._deleted_story_task_slugs(
                            tasks, deleted, reader)
                        if parent_task_id in mapping:
                            raise CenterError(409, "story_deleted")
                    if parent_match is None:
                        for pattern in (
                                reader.GATE_TITLE_RE,
                                reader.GIAN_KHUNG_TITLE_RE,
                                reader.CHAPTER_TITLE_RE,
                                reader.KIEM_LO_TITLE_RE):
                            match = pattern.match(title or "")
                            if match and match.group(1) in deleted:
                                raise CenterError(
                                    409, "story_deleted")
            now = now_iso()
            task_id = "t-" + _secrets.token_hex(6)
            task = {
                "schema_version": TASK_SCHEMA_VERSION,
                "task_id": task_id,
                "title": title,
                "body": body,
                "kind": kind,
                "created_by": caller,
                "assigned_from": caller,
                "assigned_to": assignees,
                "reported_by": [],
                "refused_by": [],
                "source_msg_id": None,
                "status": "moi",
                "due_at": due_at,
                "created_at": now,
                "updated_at": now,
                "seen_at": None,
                "history": [],
                "client_key": client_key,
                "leader_account": leader_account,
                "parent_task_id": parent_task_id,
            }
            # (1) dong tao viec — seq N, gan dung luc append.
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "task_created", "task_id": task_id,
                "client_key": client_key, "record": dict(task)})
            # (2) tin giao-viec tu sinh — seq N+1.
            msg = self._assign_message_record(
                caller,
                assignees[0] if len(assignees) == 1 else None,
                task_id, title, now)
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "message", "task_id": task_id,
                "msg_id": msg["msg_id"], "record": msg})
            tasks[task_id] = task
            self._write_tasks_locked(tasks)
            return task, False

    @staticmethod
    def _filter_tag_assignees(mentions, from_account, accounts):
        """Loc nguoi lam viec tu danh sach mention da tach (doc 10
        §3.6, ap theo thu tu): (a) "owner" chi nhac; (b) mention khong
        ton tai da bi bo luc tach (phong thu o day); (c) tai khoan da
        go/tam ngung (center_participating=false) giu trong mentions
        nhung KHONG lam viec; (d) tag chinh minh chi nhac (giu cam tu
        giao R3); (e) tag trung gop thanh 1; (f) con lai -> nguoi lam
        viec. Marker "@tất cả" (fix gop 21/11, Q-FIX-02) mo rong
        thanh MOI tai khoan center_participating=true (theo thu tu
        accounts.json), tru nguoi gui (luat (d)); KHONG cat bot o
        tran 5, khong 400 — mien tran o ca parse_mentions lan
        _normalize_assignees. Tra ve danh sach (co the rong)."""
        out = []
        for name in mentions or []:
            if name == MENTION_ALL_MARKER:
                if isinstance(accounts, dict):
                    for acc_id, record in accounts.items():
                        if acc_id == from_account:
                            continue
                        if not isinstance(record, dict):
                            continue
                        if not record.get("center_participating"):
                            continue
                        if acc_id not in out:
                            out.append(acc_id)
                continue
            if name == "owner":
                continue
            if name == from_account:
                continue
            record = accounts.get(name) if isinstance(accounts, dict) \
                else None
            if not isinstance(record, dict):
                continue
            if not record.get("center_participating"):
                continue
            if name not in out:
                out.append(name)
        return out

    @staticmethod
    def _tag_task_title(body):
        """Tieu de viec tao tu tag: dong dau tien khong rong, cat ngan
        200 ky tu kem "…" khi cat (toan van van con trong body)."""
        first = ""
        for line in (body or "").splitlines():
            if line.strip():
                first = line.strip()
                break
        if len(first) > MAX_TITLE_LEN:
            return first[:MAX_TITLE_LEN - 1] + "…"
        return first

    def _create_tag_task_locked(self, events, tasks, seq, from_account,
                                body, source_msg_id, assignees,
                                orphan_repair=False):
        """Tao viec tu tag + tin giao-viec tu sinh (CHI goi khi dang
        giu khoa). Tra ve (task, seq_moi). ``orphan_repair=True`` thi
        tin giao-viec mang co ``orphan_repair`` (duong bu CHAN-1).

        Goi ham nay khi da chac chua co viec nao voi source_msg_id
        nay (kiem tra o lop goi — ham khong tu kiem tra lai).
        (08/12, N2) Tieu de sinh tu tag khop PARENT_TITLE_RE thi
        kiem slug nhu create_task: slug dang bi xoa / da co viec
        me live -> raise CenterError(409, slug_deleted /
        duplicate_slug). Lop goi truc tiep (create_task_from_tag)
        de loi lan ra; cac diem goi phu (luu tin / rebuild) bat
        rieng 2 ma nay va bo qua viec tao viec."""
        now = now_iso()
        task_id = "t-" + _secrets.token_hex(6)
        client_key = "tag:" + source_msg_id
        title = self._tag_task_title(body)
        reader = self._toa_soan_reader()
        parent_match = reader.PARENT_TITLE_RE.match(title or "")
        if parent_match:
            self._check_parent_slug_available_locked(
                reader, tasks, parent_match.group(1))
        else:
            # (08/12, F3, §14.1) Tag sinh ra viec cong / chuong /
            # gian-khung / kiem-lo cua truyen da xoa mem -> chan
            # nhu tao viec con (viec me PARENT giu ma slug_deleted
            # o tren). Lop goi phu bat them ma nay nhu 2 ma kia.
            deleted = self._read_deleted_stories_best_effort_locked()
            if deleted:
                for pattern in (
                        reader.GATE_TITLE_RE,
                        reader.GIAN_KHUNG_TITLE_RE,
                        reader.CHAPTER_TITLE_RE,
                        reader.KIEM_LO_TITLE_RE):
                    match = pattern.match(title or "")
                    if match and match.group(1) in deleted:
                        raise CenterError(409, "story_deleted")
        task = {
            "schema_version": TASK_SCHEMA_VERSION,
            "task_id": task_id,
            "title": title,
            "body": body,
            "kind": "khac",
            "created_by": from_account,
            "assigned_from": from_account,
            "assigned_to": list(assignees),
            "reported_by": [],
            "refused_by": [],
            "source_msg_id": source_msg_id,
            "status": "moi",
            "due_at": None,
            "created_at": now,
            "updated_at": now,
            "seen_at": None,
            "history": [],
            "client_key": client_key,
            "leader_account": None,
            "parent_task_id": None,
        }
        seq += 1
        self._append_event_locked(events, seq, {
            "at": now, "kind": "task_created", "task_id": task_id,
            "client_key": client_key, "record": dict(task)})
        msg = self._assign_message_record(from_account, None, task_id,
                                          task["title"], now)
        seq += 1
        event = {"at": now, "kind": "message", "task_id": task_id,
                 "msg_id": msg["msg_id"], "record": msg}
        if orphan_repair:
            event["orphan_repair"] = True
        self._append_event_locked(events, seq, event)
        tasks[task_id] = task
        self._write_tasks_locked(tasks)
        return task, seq

    def create_task_from_tag(self, from_account, body, source_msg_id,
                             assignees, to_account=None,
                             allow_over_cap=False):
        """Tao viec tu 1 tin tag (duong cong khai cho test/rebuild
        goi truc tiep). Dedupe theo ``source_msg_id``: da co viec
        thi tra viec do + True, khong tao viec thu 2.

        Tag chi nhac ten khi nguoi gui khong phai chu nhan, hoac
        tin da ghi ro ``to_account`` (Luat 2, ap ca tin chu nhan
        qua o "Gui cho:"). Kiem TRUOC khi
        chuan hoa assignees: tin bi chan thi tra (None, False),
        khong tao viec, khong 400 oan. ``allow_over_cap`` mien tran
        5 cho danh sach da mo rong tu marker "@tất cả" (Q-FIX-02).
        """
        if _tag_task_suppressed(from_account, to_account):
            return None, False
        if not isinstance(body, str) or not body.strip():
            raise CenterError(400, "bad_body")
        if not isinstance(source_msg_id, str) \
                or not MSG_ID_RE.match(source_msg_id):
            raise CenterError(400, "bad_msg_id")
        assignees = _normalize_assignees(
            assignees, allow_over_cap=allow_over_cap)
        if from_account in assignees:
            raise CenterError(400, "self_assign_forbidden")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            seq, _floor = self._read_seq_locked(events)
            for task in tasks.values():
                if task.get("source_msg_id") == source_msg_id:
                    return task, True
            task, _seq = self._create_tag_task_locked(
                events, tasks, seq, from_account, body, source_msg_id,
                assignees)
            return task, False

    def _repair_tag_task_locked(self, events, tasks, seq, message):
        """Bu viec cho tin tag da luu nhung chua co viec (duong bu
        CHAN-1: gui lai cung msg_id, hoac rebuild §5.4). Chay lai loc
        tai thoi diem goi — tai khoan da ngung sau luc gui tin goc thi
        khong duoc giao bu. Tra ve seq moi, hoac None neu khong can
        bu (khong phai tin tag sinh viec / da co viec / het nguoi
        lam viec)."""
        if message.get("kind") != "hoi":
            return None
        if (message.get("room") or ROOM_CHUNG) != ROOM_CHUNG:
            return None
        mentions = message.get("mentions") or []
        if not mentions:
            return None
        body = message.get("body") or ""
        if not body.strip():
            return None
        # Tag cua tai khoan Muse, hoac tin da ghi ro to_account,
        # chi nhac ten — khong bu viec cho tin da luu (ke ca khi
        # gui lai/rebuild).
        if _tag_task_suppressed(
                message.get("from_account"), message.get("to_account")):
            return None
        msg_id = message.get("msg_id")
        if not isinstance(msg_id, str) or not MSG_ID_RE.match(msg_id):
            return None
        for task in tasks.values():
            if task.get("source_msg_id") == msg_id:
                return None
        assignees = self._filter_tag_assignees(
            mentions, message.get("from_account"),
            read_accounts(self.root))
        if not assignees:
            return None
        try:
            _task, seq = self._create_tag_task_locked(
                events, tasks, seq, message.get("from_account"), body,
                msg_id, assignees, orphan_repair=True)
        except CenterError as exc:
            # (08/12, N2) Tag sinh ra viec me trung slug dang bi
            # xoa / da co -> bo qua viec bu, tin van duoc luu.
            # (08/12, F3) Them story_deleted: tag sinh ra viec
            # con / cong cua truyen da xoa mem cung bo qua.
            if exc.error in ("slug_deleted", "duplicate_slug",
                             "story_deleted"):
                return None
            raise
        return seq

    def _assign_message_record(self, from_account, to_account, task_id,
                               title, now):
        # Tin giao-viec (hub tu sinh) LUON o khung chung (P5).
        # (v0.6.0, T3h — D3) Tin hub tu sinh mang source="hub".
        return {"schema_version": SCHEMA_VERSION,
                "msg_id": "m-" + _secrets.token_hex(6),
                "from_account": from_account,
                "to_account": to_account,
                "kind": "giao-viec",
                "task_id": task_id,
                "body": title,
                "created_at": now,
                "report_role": None,
                "room": ROOM_CHUNG,
                "mentions": None,
                "source": HUB_SOURCE}

    def _ensure_assign_message_locked(self, events, seq, task):
        """Bu tin giao-viec cho viec mo coi. Tra ve seq moi, hoac None
        neu tin da co. CHI goi khi dang giu khoa."""
        task_id = task.get("task_id")
        for row in events:
            if row.get("kind") == "message" \
                    and row.get("task_id") == task_id:
                record = row.get("record") or {}
                if record.get("kind") == "giao-viec":
                    return None
        now = now_iso()
        assignees = _as_assignee_list(task.get("assigned_to"))
        msg = self._assign_message_record(
            task.get("assigned_from"),
            assignees[0] if len(assignees) == 1 else None,
            task_id, task.get("title", ""), now)
        seq += 1
        event = {"at": now, "kind": "message", "task_id": task_id,
                 "msg_id": msg["msg_id"], "record": msg,
                 "orphan_repair": True}
        self._append_event_locked(events, seq, event)
        return seq

    @staticmethod
    def _validate_task_fields(title, body, kind, due_at, client_key):
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        if not isinstance(title, str) or not title.strip():
            raise CenterError(400, "missing_title")
        if len(title) > MAX_TITLE_LEN:
            raise CenterError(400, "title_too_long")
        if not isinstance(body, str):
            raise CenterError(400, "bad_body")
        if len(body) > MAX_TASK_BODY_LEN:
            raise CenterError(400, "body_too_long")
        if kind not in TASK_KINDS:
            raise CenterError(400, "bad_kind")
        if not isinstance(due_at, str) or not due_at.strip():
            raise CenterError(400, "missing_due_at")
        if parse_iso_timestamp(due_at) is None:
            raise CenterError(400, "bad_due_at")

    # -- doi trang thai --------------------------------------------------
    def change_status(self, task_id, to_status, caller, caller_role,
                      note, client_key):
        """Doi trang thai theo bang chuyen doi + quyen (TT2/TT3).

        ``caller_role`` la "assigned_to" / "assigned_from" / "owner"
        (lop goi tinh tu caller so voi ban ghi viec). Tra ve
        (task, duplicate). Replay cung client_key + cung to_status
        -> 200 + duplicate:true, khong ghi them; khac to_status
        -> 409 (V2-NS-09). Dedupe theo "the he" (GC-E01): chi xet
        su kien tu lan tra lai gan nhat tro di; yeu cau cu cung
        client_key tu truoc lan tra lai thi xu ly nhu yeu cau moi.

        Viec chung (v0.4.0, CHAN-2 / Q-V040-1 / Q-V040-4):
        - ``dang-lam -> da-bao-xong`` cua 1 nguoi chi ghi nguoi do vao
          ``reported_by`` + 1 su kien bao cao rieng (kind ``task``,
          co ``seq``, truong ``report_by``); trang thai chung chi
          chuyen khi tat ca da bao. Viec 1 nguoi: su kien nay CHINH LA
          su kien chuyen trang thai — khong append 2 su kien.
        - ``moi -> huy`` cua 1 nguoi lam viec (tu choi, note bat
          buoc): chi go nguoi do khoi ``assigned_to`` + ghi
          ``refused_by`` + 1 tin ``hoi`` thong bao trong khung chung;
          chi huy ca viec khi nguoi cuoi cung tu choi. Lich su ghi
          action ``tu-choi`` (lech T3 (d)); chu nhan/nguoi giao huy
          thi lich su ghi action ``huy`` — 2 duong tach biet.
        - Tra lai (``da-bao-xong -> dang-lam``): reset ``reported_by``
          ve rong — tat ca bao lai.
        """
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        if to_status not in TASK_STATUSES:
            raise CenterError(400, "bad_status")
        if note is not None and not isinstance(note, str):
            raise CenterError(400, "bad_note")
        if isinstance(note, str) and len(note) > MAX_NOTE_LEN:
            raise CenterError(400, "note_too_long")
        if to_status == "da-xoa":
            # (1.4.0) Khong ai change_status sang da-xoa duoc — chi
            # delete_task moi dat trang thai nay. Bang TRANSITIONS
            # von da khong co dich da-xoa (tra bang da rot 400
            # bad_transition); chan rieng o day chi de tra ma loi
            # ro rang.
            raise CenterError(400, "bad_transition")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            task = tasks.get(task_id)
            if task is None:
                raise CenterError(404, "task_not_found")
            seq, _floor = self._read_seq_locked(events)
            # Replay idempotent (chi xet su kien doi trang thai cua
            # dung viec nay). Su kien luu ca to_status da yeu cau
            # (khac record.status o su kien bao cao giua chung, noi
            # trang thai chung chua doi).
            #
            # GC-E01 (T3m): dedupe theo "the he" — chi xet su kien
            # co seq TU the he hien tai tro di (seq cua su kien tra
            # lai gan nhat); yeu cau cu cung client_key tu the he
            # truoc (seq < the he) khong con la trung nua, xu ly nhu
            # yeu cau moi. Chua tung tra lai thi the he = 0.
            # Su kien tra lai chinh no (seq == the he) VAN duoc xet
            # de gui lai chinh yeu cau tra lai do van dedupe dung
            # (neu loai no thi retry mang cua lan tra lai se 400 thay
            # vi duplicate:true).
            generation = self._latest_return_seq(events, task_id) or 0
            for row in events:
                if row.get("kind") != "task_status":
                    continue
                if row.get("task_id") != task_id:
                    continue
                if row.get("client_key") != client_key:
                    continue
                if not isinstance(row.get("seq"), int) \
                        or row["seq"] < generation:
                    continue
                old_to = row.get("to_status")
                if old_to is None:
                    old_to = (row.get("record") or {}).get("status")
                if old_to == to_status:
                    return task, True
                raise CenterError(409, "client_key_conflict")
            # (08/12, F3, §14.1) Dong bang cay truyen da xoa mem:
            # khong doi trang thai viec thuoc cay (ke ca duyet
            # cong, ke ca claim moi cua dispatcher qua receiver).
            # Dat sau vong dedupe de replay yeu cau truoc luc xoa
            # van tra duplicate, khong bi chan oan. Khoi phuc
            # truyen truoc roi doi trang thai lai.
            deleted = self._read_deleted_stories_best_effort_locked()
            if deleted:
                mapping = self._deleted_story_task_slugs(
                    tasks, deleted, self._toa_soan_reader())
                if task_id in mapping:
                    raise CenterError(409, "story_deleted")
            from_status = task.get("status")
            rules = TRANSITIONS.get((from_status, to_status))
            if not rules:
                raise CenterError(400, "bad_transition")
            rule = None
            for candidate in rules:
                if caller_role in candidate["by"]:
                    rule = candidate
                    break
            if rule is None:
                # (FIXL C3) Sai vai tro o change_status: giu 403 +
                # error "forbidden", them ma rieng de phia Muse
                # phan biet voi cac 403 khac.
                raise CenterError(403, "forbidden",
                                  code="transition_forbidden")
            if rule["note_required"] and not (
                    isinstance(note, str) and note.strip()):
                raise CenterError(400, "note_required")
            assignees = _as_assignee_list(task.get("assigned_to"))
            if caller_role == "assigned_to" \
                    and caller not in assignees:
                raise CenterError(403, "forbidden",
                                  code="not_assignee")
            now = now_iso()
            reported_by = list(task.get("reported_by") or [])
            refused_by = list(task.get("refused_by") or [])
            new_status = to_status
            report_by = None
            notify_refusal = False
            if (from_status, to_status) == ("dang-lam", "da-bao-xong") \
                    and caller_role == "assigned_to":
                # Bao xong theo tung nguoi (CHAN-2): bao lai cung
                # client_key moi thi tra duplicate, khong ghi them.
                if caller in reported_by:
                    return task, True
                reported_by = reported_by + [caller]
                report_by = caller
                if set(reported_by) < set(assignees):
                    new_status = "dang-lam"
                history_note = ("%s đã báo xong (%d/%d)"
                                % (caller, len(reported_by),
                                   len(assignees)))
                if isinstance(note, str) and note.strip():
                    history_note += " — %s" % note.strip()
            elif (from_status, to_status) == ("moi", "huy") \
                    and caller_role == "assigned_to":
                # Tu choi viec cua 1 nguoi (Q-V040-1).
                if caller in refused_by:
                    return task, True
                refused_by = refused_by + [caller]
                new_assignees = [a for a in assignees if a != caller]
                history_note = "%s từ chối: %s" % (caller, note.strip())
                if not new_assignees:
                    history_note += " — tất cả người làm việc đã từ chối"
                    new_status = "huy"
                else:
                    new_status = "moi"
                # Moi lan tu choi deu co 1 tin thong bao (ke ca nguoi
                # cuoi cung — viec vua huy van can tin bao).
                notify_refusal = True
                entry = {"at": now, "by": caller,
                         "from_status": from_status,
                         "to_status": new_status,
                         "note": history_note,
                         "from_assigned_to": list(assignees),
                         "to_assigned_to": list(new_assignees),
                         # Lech T3 (d), T3m: tu choi co action rieng
                         # "tu-choi", phan biet voi "huy" cua chu
                         # nhan (ca khi nguoi cuoi tu choi lam viec
                         # huy han — lich su van ghi tu-choi, khong
                         # ghi huy).
                         "action": "tu-choi"}
                history = list(task.get("history") or [])
                history.append(entry)
                task = dict(task)
                task["schema_version"] = TASK_SCHEMA_VERSION
                task["status"] = new_status
                task["assigned_to"] = new_assignees
                task["refused_by"] = refused_by
                task["updated_at"] = now
                task["history"] = history
                seq += 1
                self._append_event_locked(events, seq, {
                    "at": now, "kind": "task_status", "task_id": task_id,
                    "client_key": client_key, "to_status": to_status,
                    "record": dict(task), "history_entry": entry})
                tasks[task_id] = task
                self._write_tasks_locked(tasks)
                if notify_refusal:
                    # 1 tin hoi do hub tu sinh trong khung chung, gan
                    # task_id, chi ghi ten viec (khong ghi noi dung
                    # note tu choi — Q-V040-1).
                    msg = {"schema_version": SCHEMA_VERSION,
                           "msg_id": "m-" + _secrets.token_hex(6),
                           "from_account": caller,
                           "to_account": None,
                           "kind": "hoi",
                           "task_id": task_id,
                           "body": "%s đã từ chối việc %s"
                                   % (caller, task.get("title") or ""),
                           "created_at": now,
                           "report_role": None,
                           "room": ROOM_CHUNG,
                           "mentions": None,
                           # (v0.6.0, T3h — D3) Tin hoi do hub tu
                           # sinh (thong bao tu choi) mang
                           # source="hub".
                           "source": HUB_SOURCE}
                    seq += 1
                    self._append_event_locked(events, seq, {
                        "at": now, "kind": "message", "task_id": task_id,
                        "msg_id": msg["msg_id"], "record": msg})
                return task, False
            else:
                history_note = note if isinstance(note, str) else None
            entry = {"at": now, "by": caller,
                     "from_status": from_status, "to_status": new_status,
                     "note": history_note,
                     "from_assigned_to": list(assignees),
                     "to_assigned_to": list(assignees)}
            # Lech T3 (d), T3m: chu nhan/nguoi giao huy viec co
            # action rieng "huy" — khong dung chung voi "tu-choi"
            # cua nguoi lam viec (nhanh tu choi o tren).
            if to_status == "huy" \
                    and caller_role in ("assigned_from", "owner"):
                entry["action"] = "huy"
            history = list(task.get("history") or [])
            history.append(entry)
            task = dict(task)
            task["schema_version"] = TASK_SCHEMA_VERSION
            task["status"] = new_status
            task["reported_by"] = reported_by
            task["refused_by"] = refused_by
            task["updated_at"] = now
            task["history"] = history
            if (from_status, to_status) == ("da-bao-xong", "dang-lam"):
                # Tra lai viec chung (Q-V040-4): tat ca bao xong lai.
                task["reported_by"] = []
            seq += 1
            event = {"at": now, "kind": "task_status",
                     "task_id": task_id, "client_key": client_key,
                     "to_status": to_status, "record": dict(task),
                     "history_entry": entry}
            if report_by is not None:
                event["report_by"] = report_by
            self._append_event_locked(events, seq, event)
            tasks[task_id] = task
            self._write_tasks_locked(tasks)
            return task, False

    # -- chuyen tay (R5 — dung o T3, store san sang tu T1) ---------------
    def reassign_task(self, task_id, new_assigned_to, by,
                      allow_over_cap=False):
        """Chuyen tay o moi trang thai chua xong: thay TOAN BO danh
        sach nguoi lam viec (v0.4.0: form chon nhieu, 1..5 nguoi),
        reset ve ``moi``, ``seen_at`` ve ``null``, ``reported_by`` /
        ``refused_by`` ve rong, xoa muc seen cua viec do.
        ``new_assigned_to`` nhan chuoi (v1) hoac danh sach (v2).
        ``allow_over_cap=True`` (spec #227, sua lech goi gop 22/11):
        mien tran 5 cho danh sach da mo rong tu "khong tick ai =
        tat ca" — giong Q-FIX-02 cho marker "@tất cả".
        """
        new_assignees = _normalize_assignees(
            new_assigned_to, allow_over_cap=allow_over_cap)
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            task = tasks.get(task_id)
            if task is None:
                raise CenterError(404, "task_not_found")
            if task.get("status") in TERMINAL_STATUSES:
                raise CenterError(400, "bad_transition")
            seq, _floor = self._read_seq_locked(events)
            now = now_iso()
            assignees = _as_assignee_list(task.get("assigned_to"))
            entry = {"at": now, "by": by,
                     "from_status": task.get("status"),
                     "to_status": "moi",
                     "note": None,
                     "from_assigned_to": list(assignees),
                     "to_assigned_to": list(new_assignees)}
            history = list(task.get("history") or [])
            history.append(entry)
            task = dict(task)
            task["schema_version"] = TASK_SCHEMA_VERSION
            task["assigned_to"] = new_assignees
            task["reported_by"] = []
            task["refused_by"] = []
            task["status"] = "moi"
            task["updated_at"] = now
            task["seen_at"] = None
            task["history"] = history
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "task_reassigned", "task_id": task_id,
                "record": dict(task), "history_entry": entry})
            tasks[task_id] = task
            self._write_tasks_locked(tasks)
            seen = self._read_seen_locked()
            changed = False
            for account in list(seen):
                if task_id in seen[account]:
                    del seen[account][task_id]
                    changed = True
                if not seen[account]:
                    del seen[account]
            if changed:
                self._write_seen_locked(seen)
            return task

    def remove_assignee(self, account_id, by="owner"):
        """Go 1 tai khoan khoi danh sach nguoi lam viec cua moi viec
        chua xong (Q-V040-2 — tai khoan bi tam ngung/go giua chung):
        giu ``history`` + bao cao da lam (``reported_by`` cua ho go
        theo); trang thai viec KHONG doi, khong tu chuyen cho ai
        khac; viec khong con ai thi thanh viec mo coi "can chuyen
        tay" (Q-AM-06). Tra ve {"removed_from": [...task_id...],
        "orphan": [...task_id...]}. Moi viec bi go ghi 1 su kien
        ``task_status`` (from==to==trang thai hien tai) de feed keo
        ve ban ghi moi."""
        if not isinstance(account_id, str) or not account_id:
            raise CenterError(400, "bad_assigned_to")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            seq, _floor = self._read_seq_locked(events)
            now = now_iso()
            removed_from = []
            orphan = []
            seen = self._read_seen_locked()
            seen_changed = False
            for task_id, task in list(tasks.items()):
                if task.get("status") in TERMINAL_STATUSES:
                    continue
                assignees = _as_assignee_list(task.get("assigned_to"))
                if account_id not in assignees:
                    continue
                new_assignees = [a for a in assignees
                                 if a != account_id]
                new_reported = [a for a in (task.get("reported_by") or [])
                                if a != account_id]
                entry = {"at": now, "by": by,
                         "from_status": task.get("status"),
                         "to_status": task.get("status"),
                         "note": ("%s đã ngưng tham gia — gỡ khỏi danh "
                                  "sách người làm việc (Q-V040-2)"
                                  % account_id),
                         "from_assigned_to": list(assignees),
                         "to_assigned_to": list(new_assignees)}
                history = list(task.get("history") or [])
                history.append(entry)
                task = dict(task)
                task["schema_version"] = TASK_SCHEMA_VERSION
                task["assigned_to"] = new_assignees
                task["reported_by"] = new_reported
                task["updated_at"] = now
                task["history"] = history
                seq += 1
                self._append_event_locked(events, seq, {
                    "at": now, "kind": "task_status", "task_id": task_id,
                    "to_status": task.get("status"),
                    "record": dict(task), "history_entry": entry})
                tasks[task_id] = task
                removed_from.append(task_id)
                if not new_assignees:
                    orphan.append(task_id)
                if account_id in seen and task_id in seen[account_id]:
                    del seen[account_id][task_id]
                    if not seen[account_id]:
                        del seen[account_id]
                    seen_changed = True
            if removed_from:
                self._write_tasks_locked(tasks)
            if seen_changed:
                self._write_seen_locked(seen)
            return {"removed_from": removed_from, "orphan": orphan}

    # -- sua / xoa viec (1.4.0, thiet ke sua-xoa-viec-toa-soan) --------
    def _toa_soan_final_blocked_locked(self, task, tasks):
        """(1.4.0) Vi ngu khoa FINAL theo truyen (§4.3): tra
        (blocked, reason). Bi chan khi truyen cua viec co
        passed["C"] theo _gate_states HOAC co file FINAL trong so
        cua CHINH truyen do (giao tap toan cuc locked_file_ids voi
        file cua truyen — N1; truyen khac co FINAL khong chan
        truyen nay), HOAC file dinh kem cua chinh viec nam trong
        tap khoa toan cuc (F-09). Chi goi khi da giu khoa.

        (07/12, P1-1) FAIL-CLOSED: neu viec thuoc Toa soan
        (tieu de khop TOASOAN, hoac nam trong cay viec cua mot
        viec TOASOAN) nhung KHONG nam trong cay viec cua bat ky
        truyen nao duoc _analyze nhan dien — thi khong duoc coi
        nhu truyen thuong. Chan xoa khi (a) cay viec/slug cua no
        co bang chung FINAL (file *_FINAL.md, *-GIAN-KHUNG_FINAL.md
        hoac *-MA-BAM-FINAL.md gan voi cay viec hoac voi slug do),
        hoac (b) chinh no la viec me TOASOAN khong duoc nhan dien
        (khong xac minh duoc truyen nao, khong dam chac an toan).
        Tra reason "final_locked_unrecognized" de lop goi bao ro
        trong detail thay vi chan cam.

        (08/12, F7) Voi truyen da nhan dien, tra ly do RIENG theo
        tung truong hop (cung thu tu uu tien voi reader
        build_story_view §3.5): "gate_c" khi da qua cong C,
        "final_in_ledger" khi co FINAL trong so hop le,
        "final_attachment" khi file dinh kem cua chinh viec nam
        trong tap khoa toan cuc (F-09). Ma loi o lop goi van la
        "final_locked"; chi detail.lock_reason la ly do rieng de
        UI hien dung cau."""
        reader = self._toa_soan_reader()
        snapshot = self._toa_soan_snapshot_locked(ledger_text_only=True)
        stories, _unrecognized = reader._analyze(snapshot)
        task_id = task.get("task_id")
        for story in stories.values():
            if task_id not in getattr(story, "tree_task_ids", set()):
                continue
            _gates, passed, _warnings = reader._gate_states(story)
            _ledger, _broken, story_locked = reader._ledger_state(story)
            story_locked = set(story_locked or set())
            if passed.get("C"):
                return True, "gate_c"
            if story_locked:
                return True, "final_in_ledger"
            break
        locked_global = reader.locked_file_ids(snapshot)
        task_file_ids = {
            msg.get("file_id") for msg in snapshot.get("messages") or []
            if msg.get("task_id") == task_id and msg.get("file_id")}
        if task_file_ids & locked_global:
            return True, "final_attachment"
        blocked, reason = self._toa_soan_unrecognized_final_locked(
            reader, snapshot, stories, task)
        if blocked:
            return True, reason
        return False, None

    @staticmethod
    def _toa_soan_unrecognized_final_locked(reader, snapshot, stories,
                                            task):
        """(07/12, P1-1) Khoa FINAL fail-closed cho viec Toa soan
        khong duoc nhan dien. Tra (blocked, reason); reason la
        "final_locked_unrecognized" khi chan, None khi khong chan.

        Viec duoc xet khi no thuoc Toa soan — tieu de khop
        BROAD_TASK_RE, hoac co to tien / con chau khop — nhung
        khong nam trong cay viec cua truyen da nhan dien nao.
        Chan khi co bang chung FINAL gan voi cay viec hoac slug
        cua no, hoac khi chinh no la viec me TOASOAN khong duoc
        nhan dien (khong xac minh duoc truyen). Viec con/chuong
        khong co bang chung FINAL thi van xoa duoc (don dep viec
        dat ten sai), de khong khoa cung viec don dep hop le."""
        task_id = task.get("task_id")
        recognized_ids = set()
        for story in stories.values():
            recognized_ids.update(
                getattr(story, "tree_task_ids", set()) or set())
        if task_id in recognized_ids:
            return False, None
        snap_tasks = {}
        for item in snapshot.get("tasks") or []:
            if isinstance(item, dict) and item.get("task_id"):
                snap_tasks[item["task_id"]] = item
        title = task.get("title") or ""
        related = bool(reader.BROAD_TASK_RE.match(title))
        ancestors = []
        seen = {task_id}
        cursor = task
        while isinstance(cursor, dict):
            parent_id = cursor.get("parent_task_id")
            if not parent_id or parent_id in seen \
                    or parent_id not in snap_tasks:
                break
            seen.add(parent_id)
            cursor = snap_tasks[parent_id]
            ancestors.append(cursor)
            if reader.BROAD_TASK_RE.match(cursor.get("title") or ""):
                related = True
        children_map = {}
        for item in snap_tasks.values():
            parent_id = item.get("parent_task_id")
            if parent_id:
                children_map.setdefault(parent_id, []).append(item)
        descendants = []
        stack = [task_id]
        while stack:
            current = stack.pop()
            for child in children_map.get(current) or []:
                child_id = child.get("task_id")
                if child_id in seen:
                    continue
                seen.add(child_id)
                descendants.append(child)
                stack.append(child_id)
                if reader.BROAD_TASK_RE.match(
                        child.get("title") or ""):
                    related = True
        if not related:
            return False, None
        slugs = set()
        regexes = (reader.PARENT_TITLE_RE, reader.GATE_TITLE_RE,
                   reader.GIAN_KHUNG_TITLE_RE, reader.CHAPTER_TITLE_RE,
                   reader.KIEM_LO_TITLE_RE)
        for item in [task] + ancestors + descendants:
            item_title = item.get("title") or ""
            for regex in regexes:
                match = regex.match(item_title)
                if match:
                    slugs.add(match.group(1))
                    break
        tree_ids = {task_id}
        tree_ids.update(item.get("task_id") for item in ancestors)
        tree_ids.update(item.get("task_id") for item in descendants)
        for item in snap_tasks.values():
            item_title = item.get("title") or ""
            for regex in regexes:
                match = regex.match(item_title)
                if match and match.group(1) in slugs:
                    tree_ids.add(item.get("task_id"))
                    break
        files_by_id = {}
        for item in snapshot.get("files") or []:
            if isinstance(item, dict) and item.get("file_id"):
                files_by_id[item["file_id"]] = item
        linked_file_ids = {
            msg.get("file_id") for msg in snapshot.get("messages") or []
            if msg.get("file_id")}
        tree_file_ids = {
            msg.get("file_id") for msg in snapshot.get("messages") or []
            if msg.get("task_id") in tree_ids and msg.get("file_id")}

        def _is_final_name(name):
            if not isinstance(name, str):
                return False
            return "_FINAL.md" in name or "MA-BAM-FINAL.md" in name

        for file_id in linked_file_ids:
            meta = files_by_id.get(file_id)
            if meta is None or meta.get("deleted"):
                continue
            name = meta.get("file_name") or ""
            for slug in slugs:
                if reader._final_file_re(slug).match(name) \
                        or reader._gian_khung_final_re(slug).match(name) \
                        or name == "%s-MA-BAM-FINAL.md" % slug:
                    return True, "final_locked_unrecognized"
        for file_id in tree_file_ids:
            meta = files_by_id.get(file_id)
            if meta is None or meta.get("deleted"):
                continue
            if _is_final_name(meta.get("file_name")):
                return True, "final_locked_unrecognized"
        parent_match = reader.PARENT_TITLE_RE.match(title)
        if parent_match and not task.get("parent_task_id"):
            # (08/12, N1 — phan bien dot 2) Mien tru hep don
            # trung slug: viec me la 1 trong >= 2 viec me du dieu
            # kien (owner, khong parent_task_id) cung slug thi
            # owner duoc xoa mem / xoa han 1 trong 2 de viec con
            # lai nhan dien duoc. Chi chay SAU cac kiem bang chung
            # FINAL o tren (co FINAL thi da chan, khong toi day).
            # Dem ca viec da-xoa de duong xoa han sau xoa mem van
            # mo (viec da xoa mem van la viec me khong nhan dien
            # cho toi khi ban ghi bien mat).
            slug = parent_match.group(1)
            eligible = []
            for item in snap_tasks.values():
                if not isinstance(item, dict):
                    continue
                if item.get("parent_task_id"):
                    continue
                if reader._task_sender(item) != "owner":
                    continue
                item_match = reader.PARENT_TITLE_RE.match(
                    item.get("title") or "")
                if item_match and item_match.group(1) == slug:
                    eligible.append(item)
            if len(eligible) >= 2:
                return False, None
            return True, "final_locked_unrecognized"
        return False, None

    @staticmethod
    def _check_title_slug(task, new_title):
        """(1.4.0) Giu slug + ma viec khi doi tieu de (§3.2):
        viec me giu slug; viec con giu slug + ma (cong/chuong/
        kiem-lo); doi slug hoac doi ma -> 400 slug_immutable.
        Viec khong phai Toa soan sua tu do."""
        from pc.center import toa_soan_reader as reader
        old_title = task.get("title") or ""
        old_parent = reader.PARENT_TITLE_RE.match(old_title)
        if old_parent and not task.get("parent_task_id"):
            new_parent = reader.PARENT_TITLE_RE.match(new_title or "")
            if not new_parent \
                    or new_parent.group(1) != old_parent.group(1):
                raise CenterError(400, "slug_immutable")
            return
        for regex in (reader.GATE_TITLE_RE,
                      reader.GIAN_KHUNG_TITLE_RE,
                      reader.CHAPTER_TITLE_RE,
                      reader.KIEM_LO_TITLE_RE):
            old_match = regex.match(old_title)
            if not old_match:
                continue
            new_match = regex.match(new_title or "")
            if not new_match:
                raise CenterError(400, "slug_immutable")
            # Nhom cuoi la phan ten tu do sau ma — chi so sanh
            # cac nhom truoc no (slug + ma).
            if old_match.groups()[:-1] != new_match.groups()[:-1]:
                raise CenterError(400, "slug_immutable")
            return

    @staticmethod
    def _latest_event_seq(events, task_id, kind):
        """Seq cua event kind cho truoc gan nhat cua viec, hoac None.
        (07/12, P2-1) Dung lam moc the he dedupe cho chu ky
        xoa -> khoi phuc."""
        latest = None
        for row in events:
            if row.get("kind") != kind:
                continue
            if row.get("task_id") != task_id:
                continue
            seq = row.get("seq")
            if isinstance(seq, int) and (latest is None or seq > latest):
                latest = seq
        return latest

    @staticmethod
    def _dedupe_task_event(events, task_id, kind, client_key,
                           fingerprint, generation):
        """(1.4.0) Dedupe chung cho update/delete/restore theo mau
        change_status + the he GC-E01: cung key + cung noi dung
        (fingerprint) tu the he hien tai tro di -> True (trung);
        cung key + noi dung khac -> 409 client_key_conflict.

        (07/12, P2-1) The he khong chi la lan tra lai gan nhat:
        chu ky xoa -> khoi phuc cung reset the he — update reset
        tai task_deleted/task_restored gan nhat, delete reset tai
        task_restored gan nhat, restore reset tai task_deleted
        gan nhat. Neu khong, xoa lai cung key sau khi khoi phuc
        bi bao duplicate=True trong khi viec van song."""
        for row in events:
            if row.get("kind") != kind:
                continue
            if row.get("task_id") != task_id:
                continue
            if row.get("client_key") != client_key:
                continue
            if not isinstance(row.get("seq"), int) \
                    or row["seq"] < generation:
                continue
            if row.get("fingerprint") == fingerprint:
                return True
            raise CenterError(409, "client_key_conflict")
        return False

    def update_task(self, task_id, caller, caller_role, fields,
                    note=None, client_key=None, replay=False):
        """(1.4.0) Sua viec — DUONG DUY NHAT doi due_at (§3.8).

        ``fields`` chi chua cac khoa co mat moi sua (title/body/
        due_at). Chi moi/da-nhan/dang-lam duoc sua; da-bao-xong
        phai tra ve dang-lam truoc (409 task_closed). Giu slug
        (§3.2), rang buoc han me/con + han o tuong lai + cam xoa
        han ve null (§3.3). Note bat buoc khi sua title viec me
        Toa soan. Idempotency ke thua the he GC-E01, mo rong
        (07/12, P2-1): the he reset ca tai lan xoa-mem/khoi-phuc
        gan nhat, khong chi tai lan tra lai. Tra ve
        (task, duplicate). ``client_key=None`` -> sinh khoa tam
        (duong set_task_due cu, khong dedupe).
        (PB2-2, 08/12/2026) ``replay=True``: dang phat lai lich su
        tu hub phu — mien kiem ``due_in_past`` vi han da hop le luc
        sua tren LEADER, chi troi qua trong luc failover keo dai.
        Cac kiem khac (dinh dang han, han me/con, task_closed...)
        giu nguyen. Chi receiver goi voi replay=True khi co marker
        replay da xac thuc (THIET-KE §6.1); duong thuong luon False."""
        if caller_role not in ("owner", "assigned_from"):
            raise CenterError(403, "forbidden",
                              code="not_allowed_to_edit")
        if client_key is None:
            client_key = _secrets.token_hex(16)
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        if not isinstance(fields, dict) or not fields:
            raise CenterError(400, "missing_fields")
        if set(fields) - {"title", "body", "due_at"}:
            raise CenterError(400, "bad_field")
        if note is not None and not isinstance(note, str):
            raise CenterError(400, "bad_note")
        if isinstance(note, str) and len(note) > MAX_NOTE_LEN:
            raise CenterError(400, "note_too_long")
        new_title = fields.get("title")
        if "title" in fields:
            if not isinstance(new_title, str) or not new_title.strip():
                raise CenterError(400, "missing_title")
            if len(new_title) > MAX_TITLE_LEN:
                raise CenterError(400, "title_too_long")
        new_body = fields.get("body")
        if "body" in fields:
            if not isinstance(new_body, str):
                raise CenterError(400, "bad_body")
            if len(new_body) > MAX_TASK_BODY_LEN:
                raise CenterError(400, "body_too_long")
        due_present = "due_at" in fields
        new_due = fields.get("due_at")
        if due_present:
            if new_due is None:
                # Cam xoa han ve null (Q-V060-37).
                raise CenterError(400, "due_null_forbidden")
            if not isinstance(new_due, str) \
                    or parse_iso_timestamp(new_due) is None:
                raise CenterError(400, "bad_due_at")
        for text in (new_title, new_body, note):
            if isinstance(text, str) \
                    and find_secret_like(text) is not None:
                raise CenterError(400, "blocked_secret_pattern")
        fingerprint = json.dumps(
            {key: fields[key] for key in sorted(fields)},
            sort_keys=True, ensure_ascii=False)
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            task = tasks.get(task_id)
            if task is None:
                raise CenterError(404, "task_not_found")
            seq, _floor = self._read_seq_locked(events)
            # (07/12, P2-1) The he dedupe: lan tra lai gan nhat
            # HOAC lan xoa-mem/khoi-phuc gan nhat — chu ky
            # xoa -> khoi phuc reset dedupe cua update.
            generation = max(
                self._latest_return_seq(events, task_id) or 0,
                self._latest_event_seq(events, task_id,
                                       "task_deleted") or 0,
                self._latest_event_seq(events, task_id,
                                       "task_restored") or 0)
            if self._dedupe_task_event(
                    events, task_id, "task_updated", client_key,
                    fingerprint, generation):
                return task, True
            # (08/12, F4, §14.2) Khong doi han viec thuoc truyen
            # da xoa mem — chi chan khi han moi that su khac han
            # cu (so theo PHUT, khong so epoch/giay: form "Sua
            # viec" chi co do chinh xac phut nen gui lai han cu
            # van lech vai chuc giay — so epoch se chan oan ca sua
            # title/body khong doi han; doi han that su luon lech
            # it nhat 1 phut nen van bi chan). Mien khi replay=True
            # (phat lai lich su, nhu mien due_in_past cua PB2-2).
            # Dat sau dedupe de replay yeu cau truoc luc xoa van
            # tra duplicate.
            if due_present and not replay:
                old_due = parse_iso_timestamp(task.get("due_at"))
                new_due_parsed = parse_iso_timestamp(new_due)
                old_min = None if old_due is None else int(
                    old_due.timestamp() // 60)
                new_min = None if new_due_parsed is None else int(
                    new_due_parsed.timestamp() // 60)
                if old_min != new_min:
                    deleted = \
                        self._read_deleted_stories_best_effort_locked()
                    if deleted:
                        mapping = self._deleted_story_task_slugs(
                            tasks, deleted, self._toa_soan_reader())
                        if task_id in mapping:
                            raise CenterError(409, "story_deleted")
            status = task.get("status")
            if status not in ("moi", "da-nhan", "dang-lam"):
                raise CenterError(409, "task_closed")
            if "title" in fields:
                self._check_title_slug(task, new_title)
                from pc.center import toa_soan_reader as reader
                # (08/12, N2) Viec thuong doi tieu de thanh viec
                # me TOASOAN: chan khi slug dang bi xoa mem hoac
                # da co viec me live khac. Ngoai le: chinh viec
                # me cua truyen dang bi xoa duoc doi ten hien thi
                # (giu slug — _check_title_slug da chan doi slug).
                new_parent = reader.PARENT_TITLE_RE.match(
                    new_title or "")
                if new_parent:
                    self._check_parent_slug_available_locked(
                        reader, tasks, new_parent.group(1),
                        allow_deleted_parent_task_id=task_id,
                        exclude_task_id=task_id)
                if reader.PARENT_TITLE_RE.match(task.get("title") or "") \
                        and not task.get("parent_task_id") \
                        and new_title != task.get("title") \
                        and not (isinstance(note, str) and note.strip()):
                    raise CenterError(400, "note_required")
            now = now_iso()
            if due_present:
                parsed = parse_iso_timestamp(new_due)
                # (PB2-2) Replay phat lai lich su: han hop le luc sua
                # tren LEADER, chi troi qua trong luc failover — mien
                # kiem due_in_past, giu nguyen cac kiem han khac.
                if not replay and parsed <= datetime.now(timezone.utc):
                    raise CenterError(400, "due_in_past")
                parent_id = task.get("parent_task_id")
                if parent_id:
                    parent = tasks.get(parent_id)
                    if parent is not None:
                        parent_due = parse_iso_timestamp(
                            parent.get("due_at"))
                        if parent_due is not None \
                                and parsed > parent_due:
                            raise CenterError(
                                400, "child_due_exceeds_parent")
                else:
                    child_dues = [
                        parse_iso_timestamp(item.get("due_at"))
                        for item in tasks.values()
                        if isinstance(item, dict)
                        and item.get("parent_task_id") == task_id
                        and item.get("status") not in TERMINAL_STATUSES
                        and parse_iso_timestamp(item.get("due_at"))
                        is not None]
                    if child_dues and parsed < max(child_dues):
                        raise CenterError(400, "parent_due_before_child")
            changes = {}
            for key, new_value in (("title", new_title),
                                   ("body", new_body),
                                   ("due_at", new_due)):
                if key not in fields:
                    continue
                old_value = task.get(key)
                if old_value != new_value:
                    changes[key] = {"old": old_value, "new": new_value}
            if not changes:
                return task, False
            if note is not None and note.strip():
                history_note = note
            else:
                parts = []
                if "due_at" in changes:
                    old_due = changes["due_at"]["old"]
                    if old_due is None:
                        parts.append("Đặt hạn: %s" % new_due)
                    else:
                        parts.append("Đổi hạn: %s → %s"
                                     % (old_due, new_due))
                if "title" in changes:
                    parts.append("Sửa tiêu đề")
                if "body" in changes:
                    parts.append("Sửa nội dung")
                history_note = "; ".join(parts) or "Sửa việc"
            assignees = _as_assignee_list(task.get("assigned_to"))
            # (GC-E05, tuong thich) Doi CHI han thi giu action cu
            # "doi-han" nhu set_task_due cu; sua kem truong khac
            # thi action "sua-viec".
            action = "doi-han" if set(changes) == {"due_at"} \
                else "sua-viec"
            entry = {"at": now, "by": caller,
                     "from_status": status, "to_status": status,
                     "note": history_note,
                     "from_assigned_to": list(assignees),
                     "to_assigned_to": list(assignees),
                     "action": action, "changes": changes}
            if "due_at" in changes:
                entry["old_due_at"] = changes["due_at"]["old"]
                entry["new_due_at"] = changes["due_at"]["new"]
            history = list(task.get("history") or [])
            history.append(entry)
            task = dict(task)
            task["schema_version"] = TASK_SCHEMA_VERSION
            for key, change in changes.items():
                task[key] = change["new"]
            task["updated_at"] = now
            task["history"] = history
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "task_updated", "task_id": task_id,
                "client_key": client_key, "fingerprint": fingerprint,
                "record": dict(task), "changes": changes,
                "by": caller, "note": note, "history_entry": entry})
            tasks[task_id] = task
            self._write_tasks_locked(tasks)
            return task, False

    def delete_task(self, task_id, caller, caller_role, reason,
                    client_key=None):
        """(1.4.0) Xoa mem viec -> trang thai "da-xoa" (§4).
        Chi owner / assigned_from; assigned_to -> 403. Ly do
        (note) bat buoc. Chan khi viec da dong, con viec con
        dang song, hoac truyen bi khoa FINAL. Tra (task, duplicate).
        """
        if caller_role not in ("owner", "assigned_from"):
            raise CenterError(403, "forbidden",
                              code="not_allowed_to_delete")
        if client_key is None:
            client_key = _secrets.token_hex(16)
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        if not isinstance(reason, str) or not reason.strip():
            raise CenterError(400, "note_required")
        if len(reason) > MAX_NOTE_LEN:
            raise CenterError(400, "note_too_long")
        if find_secret_like(reason) is not None:
            raise CenterError(400, "blocked_secret_pattern")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            task = tasks.get(task_id)
            if task is None:
                raise CenterError(404, "task_not_found")
            seq, _floor = self._read_seq_locked(events)
            # (07/12, P2-1) The he dedupe cua delete reset tai
            # task_restored gan nhat: xoa lai cung key sau khi
            # khoi phuc la yeu cau moi, khong phai trung.
            generation = self._latest_event_seq(
                events, task_id, "task_restored") or 0
            if self._dedupe_task_event(
                    events, task_id, "task_deleted", client_key,
                    reason, generation):
                return task, True
            status = task.get("status")
            if status == "da-xoa":
                raise CenterError(409, "already_deleted")
            if status in TERMINAL_STATUSES:
                raise CenterError(409, "task_closed")
            live_children = sum(
                1 for item in tasks.values()
                if isinstance(item, dict)
                and item.get("parent_task_id") == task_id
                and item.get("status") not in TERMINAL_STATUSES)
            if live_children:
                raise CenterError(409, "has_live_children",
                                  detail={"live_children": live_children})
            blocked, lock_reason = self._toa_soan_final_blocked_locked(
                task, tasks)
            if blocked:
                raise CenterError(
                    403, "final_locked",
                    detail={"lock_reason": lock_reason})
            now = now_iso()
            assignees = _as_assignee_list(task.get("assigned_to"))
            entry = {"at": now, "by": caller,
                     "from_status": status, "to_status": "da-xoa",
                     "note": reason,
                     "from_assigned_to": list(assignees),
                     "to_assigned_to": list(assignees),
                     "action": "xoa-mem"}
            history = list(task.get("history") or [])
            history.append(entry)
            task = dict(task)
            task["schema_version"] = TASK_SCHEMA_VERSION
            task["status"] = "da-xoa"
            task["status_before_delete"] = status
            task["deleted_by"] = caller
            task["deleted_at"] = now
            task["delete_reason"] = reason
            task["updated_at"] = now
            task["history"] = history
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "task_deleted", "task_id": task_id,
                "client_key": client_key, "fingerprint": reason,
                "record": dict(task), "by": caller, "reason": reason,
                "history_entry": entry})
            tasks[task_id] = task
            self._write_tasks_locked(tasks)
            return task, False

    def restore_task(self, task_id, caller, caller_role, note=None,
                     client_key=None):
        """(1.4.0) Khoi phuc viec da-xoa ve trang thai truoc khi
        xoa (§5). Chi owner / assigned_from. Viec con mo coi
        (me khong con trong snapshot) -> 404 parent_task_not_found.
        Me khoi phuc trong khi con van da-xoa: cho phep, con o
        lai da-xoa. (08/12, PB2-3, phuong an (A) chu nhan chot
        09:39: restore_task KHONG kiem FINAL khi viec dang
        da-xoa — khoi phuc khong pha huy, nhat quan quyet (2)
        cho truyen (restore_story da bo kiem FINAL). Neu kiem
        o day, viec da-xoa ma bang chung FINAL xuat hien sau
        se ket vinh vien: khoi phuc 403 va xoa han cung 403.
        Xoa han (hard_delete_task) van kiem FINAL nhu cu.)
        Tra (task, duplicate)."""
        if caller_role not in ("owner", "assigned_from"):
            raise CenterError(403, "forbidden",
                              code="not_allowed_to_restore")
        if client_key is None:
            client_key = _secrets.token_hex(16)
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        if note is not None and not isinstance(note, str):
            raise CenterError(400, "bad_note")
        if isinstance(note, str) and len(note) > MAX_NOTE_LEN:
            raise CenterError(400, "note_too_long")
        if isinstance(note, str) \
                and find_secret_like(note) is not None:
            raise CenterError(400, "blocked_secret_pattern")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            task = tasks.get(task_id)
            if task is None:
                raise CenterError(404, "task_not_found")
            seq, _floor = self._read_seq_locked(events)
            # (07/12, P2-1) The he dedupe cua restore reset tai
            # task_deleted gan nhat: khoi phuc lai cung key sau
            # khi xoa lai la yeu cau moi, khong phai trung.
            generation = self._latest_event_seq(
                events, task_id, "task_deleted") or 0
            if self._dedupe_task_event(
                    events, task_id, "task_restored", client_key,
                    note or "", generation):
                return task, True
            if task.get("status") != "da-xoa":
                raise CenterError(409, "not_deleted")
            parent_id = task.get("parent_task_id")
            if parent_id and parent_id not in tasks:
                raise CenterError(404, "parent_task_not_found")
            # (08/12, PB2-3, phuong an (A)) KHONG kiem FINAL o day:
            # duong nay chi chay khi viec dang da-xoa (kiem o
            # tren), khoi phuc khong pha huy nen khong vi pham
            # Q3. Xoa han van kiem FINAL nhu cu (xem
            # hard_delete_task).
            now = now_iso()
            new_status = task.get("status_before_delete") or "moi"
            assignees = _as_assignee_list(task.get("assigned_to"))
            entry = {"at": now, "by": caller,
                     "from_status": "da-xoa", "to_status": new_status,
                     "note": note,
                     "from_assigned_to": list(assignees),
                     "to_assigned_to": list(assignees),
                     "action": "khoi-phuc-viec"}
            history = list(task.get("history") or [])
            history.append(entry)
            task = dict(task)
            task["schema_version"] = TASK_SCHEMA_VERSION
            task["status"] = new_status
            task["status_before_delete"] = None
            task["deleted_by"] = None
            task["deleted_at"] = None
            task["delete_reason"] = None
            task["updated_at"] = now
            task["history"] = history
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "task_restored", "task_id": task_id,
                "client_key": client_key, "fingerprint": note or "",
                "record": dict(task), "by": caller, "note": note,
                "history_entry": entry})
            tasks[task_id] = task
            self._write_tasks_locked(tasks)
            return task, False

    def hard_delete_task(self, task_id, caller, caller_role="owner",
                         reason=None):
        """(1.4.0) Xoa han viec (§6): CHI owner qua UI, CHI tu
        trang thai da-xoa, KHONG co API/receiver. Xoa ban ghi
        khoi snapshot, giu nguyen events + append tombstone
        kind task_hard_deleted (ai xoa, khi nao). File dinh kem
        KHONG xoa theo. client_key cua viec van giu trong dedupe
        tao viec (su kien task_created cu van con): tao lai cung
        key — cung noi dung hay khac noi dung — deu 409
        client_key_conflict (07/12, P2-2: key chet theo viec,
        khong tra ve ban ghi ghost); muon tao lai viec thi dung
        client_key moi. Tra ban ghi viec vua xoa."""
        if caller_role != "owner":
            raise CenterError(403, "forbidden",
                              code="not_allowed_to_hard_delete")
        if reason is not None and not isinstance(reason, str):
            raise CenterError(400, "bad_note")
        if isinstance(reason, str) and len(reason) > MAX_NOTE_LEN:
            raise CenterError(400, "note_too_long")
        if isinstance(reason, str) \
                and find_secret_like(reason) is not None:
            raise CenterError(400, "blocked_secret_pattern")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            task = tasks.get(task_id)
            if task is None:
                raise CenterError(404, "task_not_found")
            if task.get("status") != "da-xoa":
                raise CenterError(409, "not_deleted")
            blocked, lock_reason = self._toa_soan_final_blocked_locked(
                task, tasks)
            if blocked:
                raise CenterError(
                    403, "final_locked",
                    detail={"lock_reason": lock_reason})
            children = [tid for tid, item in tasks.items()
                        if isinstance(item, dict)
                        and item.get("parent_task_id") == task_id]
            if children:
                raise CenterError(409, "has_children",
                                  detail={"children": len(children)})
            seq, _floor = self._read_seq_locked(events)
            now = now_iso()
            tombstone_reason = reason or task.get("delete_reason")
            removed = dict(task)
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "task_hard_deleted",
                "task_id": task_id,
                "client_key": task.get("client_key"),
                "record": {"task_id": task_id,
                           "title": task.get("title"),
                           "deleted_by": caller,
                           "deleted_at": now,
                           "reason": tombstone_reason,
                           "status_before_delete":
                               task.get("status_before_delete")},
                "by": caller, "reason": tombstone_reason})
            del tasks[task_id]
            self._write_tasks_locked(tasks)
            return removed

    # -- xoa mem / khoi phuc truyen Toa soan (1.5.0) ------------------
    def _read_deleted_stories_locked(self):
        """Doc registry truyen da xoa mem (CHI goi khi da giu khoa).

        (1.5.0, §3.4) Fail-closed: file chua co -> {}; JSON hop le
        -> dict; file co nhung JSON hong / khong phai dict / muc
        khong phai dict -> raise CenterError(500,
        "deleted_registry_broken"). KHONG dung _read_json roi coi
        nhu rong (fail-open lang le, R5)."""
        if not self.deleted_stories_path.exists():
            return {}
        try:
            with open(self.deleted_stories_path, "r",
                      encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError, UnicodeDecodeError):
            raise CenterError(500, "deleted_registry_broken")
        if not isinstance(data, dict):
            raise CenterError(500, "deleted_registry_broken")
        for value in data.values():
            if not isinstance(value, dict):
                raise CenterError(500, "deleted_registry_broken")
        return data

    def _write_deleted_stories_locked(self, data):
        _write_json_atomic(self.deleted_stories_path, data)

    def toa_soan_deleted_stories(self):
        """Ban sao registry truyen da xoa mem (cho UI + reader +
        kiem slug o create_task)."""
        with self._locked():
            data = self._read_deleted_stories_locked()
        return {slug: dict(entry) for slug, entry in data.items()}

    @staticmethod
    def _deleted_story_task_slugs(tasks, registry, reader):
        """{task_id: slug} cho moi viec thuoc cay truyen da xoa mem.

        (08/12, F3/F4/F5 — phan bien dot 2, §14.1) Thuan tuy:
        khong doc file, khong giu khoa; CHI goi khi dang giu khoa.
        (a) _analyze(include_deleted=True) tren snapshot toi thieu
        -> tree_task_ids cua truyen co slug trong registry; (b)
        quet tieu de 5 regex truyen khop slug trong registry (bat
        viec cong sai nguoi nhan / viec me khong nhan dien ma
        _analyze khong gan vao cay); (c) khep parent_task_id toi
        fixpoint. Registry rong -> {} ngay, khong chay _analyze."""
        if not registry:
            return {}
        snapshot = {
            "tasks": [_normalize_task(t) for t in tasks.values()
                      if isinstance(t, dict)],
            "messages": [], "files": [],
            "deleted_stories": registry}
        stories, _unrecognized = reader._analyze(
            snapshot, include_deleted=True)
        out = {}
        for slug, story in stories.items():
            if slug not in registry:
                continue
            for task_id in story.tree_task_ids or set():
                out[task_id] = slug
        patterns = (reader.PARENT_TITLE_RE, reader.GATE_TITLE_RE,
                    reader.GIAN_KHUNG_TITLE_RE, reader.CHAPTER_TITLE_RE,
                    reader.KIEM_LO_TITLE_RE)
        for task in tasks.values():
            if not isinstance(task, dict):
                continue
            task_id = task.get("task_id")
            if not task_id or task_id in out:
                continue
            title = task.get("title") or ""
            for pattern in patterns:
                match = pattern.match(title)
                if match and match.group(1) in registry:
                    out[task_id] = match.group(1)
                    break
        changed = True
        while changed:
            changed = False
            for task in tasks.values():
                if not isinstance(task, dict):
                    continue
                task_id = task.get("task_id")
                if not task_id or task_id in out:
                    continue
                parent_id = task.get("parent_task_id")
                if parent_id in out:
                    out[task_id] = out[parent_id]
                    changed = True
        return out

    def _read_deleted_stories_best_effort_locked(self):
        """Doc registry, hong thi tra {} thay vi raise (CHI goi khi
        da giu khoa). (08/12, F3/F4, §14.1) CHI dung cho kiem dong
        bang cay da xoa: registry hong khong duoc lam vo toan bo
        hub (moi change_status/create_task deu 500). Cac duong
        truyen chinh thuc (delete/restore/purge, kiem slug_deleted
        / duplicate_slug) van fail-closed 500 theo §3.4."""
        try:
            return self._read_deleted_stories_locked()
        except CenterError:
            return {}

    def toa_soan_deleted_task_slugs(self):
        """{task_id: slug} viec thuoc cay truyen da xoa mem (cho UI:
        banner trang chi tiet, chip + dem tab Trung tam). Registry
        hong -> {} (chi phuc vu hien thi/dem)."""
        with self._locked():
            tasks = self._read_tasks_locked()
            registry = self._read_deleted_stories_best_effort_locked()
            return self._deleted_story_task_slugs(
                tasks, registry, self._toa_soan_reader())

    def _check_parent_slug_available_locked(
            self, reader, tasks, slug, allow_deleted_parent_task_id=None,
            exclude_task_id=None):
        """(08/12, N1/N2 — phan bien dot 2) Kiem slug truoc khi
        tao / doi tieu de thanh viec me TOASOAN. CHI goi khi dang
        giu khoa. Slug trong registry -> 409 slug_deleted (tru
        viec me cua chinh truyen dang bi xoa, cho phep doi ten
        hien thi giu slug); da co viec me live du dieu kien
        (owner, khong parent_task_id) cung slug -> 409
        duplicate_slug. Viec me cu dang da-xoa khong tinh la
        live nen tao moi thay the duoc."""
        deleted = self._read_deleted_stories_locked()
        if slug in deleted:
            if deleted[slug].get("parent_task_id") \
                    != allow_deleted_parent_task_id:
                raise CenterError(409, "slug_deleted")
        for task in tasks.values():
            if not isinstance(task, dict):
                continue
            if task.get("task_id") == exclude_task_id:
                continue
            if task.get("parent_task_id"):
                continue
            if reader._task_sender(task) != "owner":
                continue
            if task.get("status") in TERMINAL_STATUSES:
                continue
            match = reader.PARENT_TITLE_RE.match(
                task.get("title") or "")
            if match and match.group(1) == slug:
                raise CenterError(409, "duplicate_slug")

    def _resolve_story_parent_locked(self, tasks, slug):
        """(1.5.0, §4.1) Phan giai viec me duy nhat cua slug, soi
        dung tieu chi _analyze: ung vien tho khop PARENT_TITLE_RE;
        du dieu kien = khong parent_task_id + nguoi giao la owner;
        live = khong thuoc TERMINAL_STATUSES (fallback toan nhom
        neu khong co live). Tra viec me duy nhat; loi theo bang
        §4.4."""
        reader = self._toa_soan_reader()
        raw = []
        for task in tasks.values():
            if not isinstance(task, dict):
                continue
            match = reader.PARENT_TITLE_RE.match(
                task.get("title") or "")
            if match and match.group(1) == slug:
                raw.append(task)
        if not raw:
            raise CenterError(404, "story_not_found")
        eligible = [task for task in raw
                    if not task.get("parent_task_id")
                    and reader._task_sender(task) == "owner"]
        if not eligible:
            raise CenterError(403, "final_locked_unrecognized")
        live = [task for task in eligible
                if task.get("status") not in TERMINAL_STATUSES] \
            or eligible
        if len(live) > 1:
            raise CenterError(409, "duplicate_slug")
        return live[0]

    @staticmethod
    def _latest_story_event_seq(events, kind, slug):
        """Seq cua event truyen kind cho truoc gan nhat cua slug,
        hoac None. (1.5.0, R4) Moc the he dedupe cho chu ky
        xoa -> khoi phuc, theo mau _latest_event_seq."""
        latest = None
        for row in events:
            if row.get("kind") != kind:
                continue
            if (row.get("record") or {}).get("slug") != slug:
                continue
            seq = row.get("seq")
            if isinstance(seq, int) \
                    and (latest is None or seq > latest):
                latest = seq
        return latest

    @staticmethod
    def _dedupe_story_event(events, kind, slug, client_key,
                            fingerprint, generation):
        """(1.5.0, R4) Nhu _dedupe_task_event nhung quet theo
        (kind, record.slug, client_key); event truyen khong co
        task_id nen khong tai dung helper cu. Tra dong event
        trung neu co, None neu khong; cung key + noi dung khac
        -> 409 client_key_conflict."""
        for row in events:
            if row.get("kind") != kind:
                continue
            if (row.get("record") or {}).get("slug") != slug:
                continue
            if row.get("client_key") != client_key:
                continue
            if not isinstance(row.get("seq"), int) \
                    or row["seq"] < generation:
                continue
            if row.get("fingerprint") == fingerprint:
                return row
            raise CenterError(409, "client_key_conflict")
        return None

    def delete_story(self, slug, caller, caller_role, reason,
                     client_key=None):
        """(1.5.0) Xoa mem truyen: chi an khoi danh sach, KHONG doi
        trang thai bat ky viec nao (§2.2). Chi owner qua UI. Chan
        FINAL theo vi ngu thu hep (§4, quyet (1)): qua cong C hoac
        co file FINAL da vao so hop le. Tra (entry, duplicate)."""
        if caller_role != "owner":
            raise CenterError(403, "forbidden",
                              code="not_allowed_to_delete_story")
        if client_key is None:
            client_key = _secrets.token_hex(16)
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        if not isinstance(reason, str) or not reason.strip():
            raise CenterError(400, "note_required")
        if len(reason) > MAX_NOTE_LEN:
            raise CenterError(400, "note_too_long")
        if find_secret_like(reason) is not None:
            raise CenterError(400, "blocked_secret_pattern")
        reader = self._toa_soan_reader()
        if not isinstance(slug, str) or not reader.SLUG_RE.match(slug):
            raise CenterError(404, "story_not_found")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            registry = self._read_deleted_stories_locked()
            seq, _floor = self._read_seq_locked(events)
            # The he dedupe cua delete reset tai story_restored
            # HOAC story_purged gan nhat (08/12, N3): purge dong
            # han chu ky cu — xoa lai cung key sau purge la yeu
            # cau moi, khong phai trung (mau P2-1 cua 1.4.0).
            generation = max(
                self._latest_story_event_seq(
                    events, "story_restored", slug) or 0,
                self._latest_story_event_seq(
                    events, "story_purged", slug) or 0)
            dup_row = self._dedupe_story_event(
                events, "story_deleted", slug, client_key,
                reason, generation)
            if dup_row is not None:
                if slug not in registry:
                    # (08/12, N4) Append event da xong nhung ghi
                    # registry crash truoc do -> ghi bu muc
                    # registry tu ban ghi event roi moi tra trung.
                    record = dup_row.get("record") or {}
                    registry[slug] = {
                        "deleted_by": record.get("by"),
                        "deleted_at": dup_row.get("at"),
                        "reason": record.get("reason"),
                        "parent_task_id":
                            record.get("parent_task_id")}
                    self._write_deleted_stories_locked(registry)
                return dict(registry.get(slug) or {}), True
            if slug in registry:
                raise CenterError(409, "already_deleted")
            parent = self._resolve_story_parent_locked(tasks, slug)
            blocked, lock_reason = \
                self._toa_soan_final_blocked_locked(parent, tasks)
            if blocked:
                error = ("final_locked_unrecognized"
                         if lock_reason == "final_locked_unrecognized"
                         else "final_locked")
                raise CenterError(
                    403, error, detail={"lock_reason": lock_reason})
            now = now_iso()
            entry = {"deleted_by": caller, "deleted_at": now,
                     "reason": reason,
                     "parent_task_id": parent.get("task_id")}
            # (08/12, N4) Append event TRUOC, ghi registry SAU
            # (mau 1.4.0: delete_task append roi moi ghi tasks) —
            # crash o giua chi de lai event ma registry chua doi
            # (truyen van hien), khong dut chuoi bang chung.
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "story_deleted",
                "client_key": client_key, "fingerprint": reason,
                "record": {"slug": slug,
                           "parent_task_id": parent.get("task_id"),
                           "reason": reason, "by": caller},
                "by": caller, "reason": reason})
            registry[slug] = entry
            self._write_deleted_stories_locked(registry)
            return dict(entry), False

    def restore_story(self, slug, caller, caller_role, note=None,
                      client_key=None):
        """(1.5.0) Khoi phuc truyen da xoa mem: go slug khoi
        registry, truyen hien lai dung trang thai cu. KHONG kiem
        FINAL (§4, quyet (2)). Tra (entry, duplicate)."""
        if caller_role != "owner":
            raise CenterError(403, "forbidden",
                              code="not_allowed_to_restore_story")
        if client_key is None:
            client_key = _secrets.token_hex(16)
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        if note is not None and not isinstance(note, str):
            raise CenterError(400, "bad_note")
        if isinstance(note, str) and len(note) > MAX_NOTE_LEN:
            raise CenterError(400, "note_too_long")
        if isinstance(note, str) \
                and find_secret_like(note) is not None:
            raise CenterError(400, "blocked_secret_pattern")
        reader = self._toa_soan_reader()
        if not isinstance(slug, str) or not reader.SLUG_RE.match(slug):
            raise CenterError(404, "story_not_found")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            registry = self._read_deleted_stories_locked()
            seq, _floor = self._read_seq_locked(events)
            # The he dedupe cua restore reset tai story_deleted
            # gan nhat (mau P2-1 cua 1.4.0).
            generation = self._latest_story_event_seq(
                events, "story_deleted", slug) or 0
            dup_row = self._dedupe_story_event(
                events, "story_restored", slug, client_key,
                note or "", generation)
            if dup_row is not None:
                if slug in registry:
                    # (08/12, N4) Append event da xong nhung go
                    # registry crash truoc do -> go bu roi tra trung.
                    del registry[slug]
                    self._write_deleted_stories_locked(registry)
                return dict(dup_row.get("record") or {}), True
            entry = registry.get(slug)
            if entry is None:
                raise CenterError(409, "not_deleted")
            parent_id = entry.get("parent_task_id")
            if not parent_id or parent_id not in tasks:
                # Giu nguyen muc registry (§4.2): go xong truyen
                # van khong hien lai ma dau "da xoa" mat lang le.
                raise CenterError(404, "parent_task_not_found")
            parent = tasks[parent_id]
            if parent.get("status") == "da-xoa":
                # Giu nguyen muc registry (§4.2): khoi phuc viec
                # me truoc (muc Viec da xoa, 1.4.0) roi khoi phuc
                # truyen.
                raise CenterError(409, "parent_deleted")
            # (08/12, N2) Kiem lai viec me con phan giai duoc
            # thanh truyen nay truoc khi go registry: trung slug
            # (409 duplicate_slug), khong con viec me (404),
            # khong nhan dien (403) thi giu registry; phan giai
            # ra viec khac viec da ghi -> 409 parent_unrecognized.
            resolved = self._resolve_story_parent_locked(tasks, slug)
            if resolved.get("task_id") != parent_id:
                raise CenterError(409, "parent_unrecognized")
            now = now_iso()
            # (08/12, N4) Append event TRUOC, go registry SAU
            # (mau 1.4.0) — xem delete_story.
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "story_restored",
                "client_key": client_key, "fingerprint": note or "",
                "record": {"slug": slug, "parent_task_id": parent_id,
                           "note": note, "by": caller},
                "by": caller, "note": note})
            del registry[slug]
            self._write_deleted_stories_locked(registry)
            return dict(entry), False

    def purge_deleted_story(self, slug, caller, caller_role,
                            client_key=None):
        """(1.5.0) Go muc registry mo coi — viec me da bi xoa han
        (§4.2). CHI go muc registry, khong phai xoa han truyen.
        Tra (entry, duplicate)."""
        if caller_role != "owner":
            raise CenterError(403, "forbidden",
                              code="not_allowed_to_purge_story")
        if client_key is None:
            client_key = _secrets.token_hex(16)
        if not isinstance(client_key, str) or not client_key.strip():
            raise CenterError(400, "missing_client_key")
        reader = self._toa_soan_reader()
        if not isinstance(slug, str) or not reader.SLUG_RE.match(slug):
            raise CenterError(404, "story_not_found")
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            registry = self._read_deleted_stories_locked()
            seq, _floor = self._read_seq_locked(events)
            generation = self._latest_story_event_seq(
                events, "story_deleted", slug) or 0
            dup_row = self._dedupe_story_event(
                events, "story_purged", slug, client_key, "", generation)
            if dup_row is not None:
                entry = registry.get(slug)
                if entry is not None:
                    # (08/12, N4) Append event da xong nhung go
                    # registry crash truoc do -> go bu (chi khi
                    # viec me van khong con; viec me con thi event
                    # purge cu da loi thoi, giu registry).
                    parent_id = entry.get("parent_task_id")
                    if not parent_id or parent_id not in tasks:
                        del registry[slug]
                        self._write_deleted_stories_locked(registry)
                return dict(dup_row.get("record") or {}), True
            entry = registry.get(slug)
            if entry is None:
                raise CenterError(409, "not_deleted")
            parent_id = entry.get("parent_task_id")
            if parent_id and parent_id in tasks:
                raise CenterError(409, "parent_exists")
            now = now_iso()
            # (08/12, N4) Append event TRUOC, go registry SAU
            # (mau 1.4.0) — xem delete_story.
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "story_purged",
                "client_key": client_key, "fingerprint": "",
                "record": {"slug": slug, "parent_task_id": parent_id,
                           "reason": "parent_gone", "by": caller},
                "by": caller, "reason": "parent_gone"})
            del registry[slug]
            self._write_deleted_stories_locked(registry)
            return dict(entry), False

    def set_task_due(self, task_id, due_at, by="owner", allow_change=False):
        """Dat / doi han cho viec (Q-V040-3 + GC-E05).

        (1.4.0, §3.8) HAM MONG — moi luat doi han deu qua
        ``update_task`` (duong duy nhat cho due_at): han o tuong
        lai, rang buoc han me/con, cam sua o da-bao-xong (409
        task_closed), cam xoa han ve null. Wrapper nay KHONG tu
        kiem luat rieng, chi giu 2 hanh vi cu cua chinh no:
        dinh dang sai -> 400 bad_due_at (kiem truoc ca
        due_already_set), va allow_change=False ma viec da co
        han -> 400 due_already_set.
        """
        parsed = parse_iso_timestamp(due_at)
        if parsed is None:
            raise CenterError(400, "bad_due_at")
        if not allow_change:
            current = self.get_task(task_id)
            if current is not None                     and current.get("due_at") is not None:
                raise CenterError(400, "due_already_set")
        task, _duplicate = self.update_task(
            task_id, by, "owner", {"due_at": due_at}, note=None,
            client_key=None)
        return task

    # -- tin nhan ---------------------------------------------------------
    def append_message(self, from_account, kind, to_account, task_id,
                       body, msg_id, file_id=None, room=None,
                       mentions=None, client_key=None, source=None):
        """Ghi 1 tin (dedupe theo msg_id). Tra ve (message, duplicate).

        Tin hub tu sinh (v0.6.0, T3h — D3): chi duong noi bo cua hub
        truyen ``source="hub"`` (ghi truong source vao ban ghi);
        duong receiver/UI khong truyen -> ban ghi khong co truong
        source (= khong phai tin hub). Tin ``hoi`` that moi ghi xoa
        muc typing cua dung tai khoan do o dung phong do (DESIGN
        §3.9 buoc 8).

        Phong (v0.3.0, T3c): ``room`` mac dinh ``"chung"``; sai mau
        -> 400 ``bad_room``; kiem tra quyen phong (403) do lop goi
        (receiver/UI) thuc hien truoc — store chi ghi dung phong da
        duoc kiem tra. ``mentions`` (v0.3.0, T3d — NS-02): may chu
        TU TACH tu ``body`` tai day (1 cho duy nhat, ca duong UI
        lan receiver dung chung); tham so ``mentions`` cua lop goi
        (neu truyen) KHONG duoc tin — chi kiem tra kieu (sai kieu
        -> 400 ``bad_mentions``) roi bo qua, ghi theo ket qua tach
        tu body. Qua MAX_MENTIONS -> 400 ``too_many_mentions``;
        mention khong ton tai thi bo khoi danh sach, giu nguyen chu
        "@..." trong body (Q-V030-1). ``schema_version`` theo quy
        tac v4 (D1(h): = 4 khi ``to_account`` la danh sach, ke ca
        danh sach 1 nguoi; chuoi cu giu luat cu; hang
        SCHEMA_VERSION = 1 van danh cho tin hub tu sinh, khong
        doi). ``to_account`` (v0.6.0, T3l — D1(j)): chuoi cu hoac
        danh sach toi da 5; phan tu sai mau hoac qua 5 -> 400
        ``bad_to_account``. Danh sach rong ``[]`` chuan hoa ve
        ``None`` ngay tai diem vao (NS-L3, AUDIT-V060 §2: gui
        chung, khong phai tin v4 — schema ve 1, fingerprint
        khop ``None``). Kiem tra ton tai/tham gia/thao luan
        cua tung phan tu do lop goi (receiver/UI) thuc hien truoc
        — store chi kiem tra mau + tran.

        Tin kem file (v0.2.5, schema v2): ``file_id`` phai ton tai va
        do chinh nguoi gui tai len (sidecar ``uploaded_by`` khop) —
        sai thi 400 ``unknown_file_id`` (NS-06: lan dau bi 400 thi
        duoc gui lai cung ``msg_id`` voi ``file_id`` da sua, vi tin
        chua tung duoc ghi; lan dau da thanh cong thi dedupe tra ban
        da luu, khong duoc dung lai ``msg_id``). Tin co file thi
        ``body`` duoc rong (tin chi co file); tin vua khong ``body``
        vua khong ``file`` -> 400. Chi ``hoi``/``bao-cao`` duoc kem
        file (NS-07 — ``giao-viec`` da bi chan o POSTABLE_MESSAGE_KINDS).

        Tag sinh viec (P2, thu hep 28/11/2026): chi tin ``hoi``
        cua CHU NHAN o khung chung, co mentions hop le + co chu va
        KHONG ghi ``to_account``, moi tao 1 viec chung trong CUNG
        1 lan giu khoa (tin seq N -> viec N+1 -> tin ``giao-viec``
        N+2). Tag cua tai khoan Muse chi nhac ten; tin da ghi ro
        ``to_account`` (ke ca chu nhan qua o "Gui cho:") cung chi
        nhac ten. Gui lai cung ``msg_id`` ma viec chu nhan chua
        tao (chet giua chung) -> tao bu viec cho tin da luu
        (CHAN-1).
        Tin UI khong co ``msg_id`` do nguoi gui sinh: form mang truong
        an ``client_key`` de dedupe gui lai form sau loi (cung
        ``client_key`` + cung noi dung -> tra ban da co +
        ``duplicate: true``; khac noi dung -> 409 — nhu dedupe
        ``client_key`` tao viec, V2-NS-09).

        V3-GC-01/2B-NS-03: tin ``bao-cao`` chi tinh la bao xong khi la
        tin DAU TIEN cua chinh nguoi gui do co seq lon hon seq cua su
        kien bao cao gan nhat cua chinh nguoi do (theo tung nguoi);
        tin sau la bao tien do bo sung (``report_role`` = "progress"),
        khong doi trang thai.
        """
        # (NS-L3, AUDIT-V060 §2) Danh sach rong [] = gui chung:
        # chuan hoa ve None NGAY tai diem vao (truoc moi kiem tra,
        # bam dedupe va luu) de schema ve 1 va fingerprint khop
        # None. KHONG sua trong _as_to_account_list() — receiver
        # dung None lam tin hieu loi o duong kiem tra to_account.
        if to_account == []:
            to_account = None
        if not isinstance(msg_id, str) or not MSG_ID_RE.match(msg_id):
            raise CenterError(400, "bad_msg_id")
        if kind not in POSTABLE_MESSAGE_KINDS:
            raise CenterError(400, "kind_not_allowed")
        if not isinstance(body, str):
            raise CenterError(400, "bad_body")
        if len(body) > MAX_MESSAGE_BODY_LEN:
            raise CenterError(400, "body_too_long")
        if file_id is not None and not isinstance(file_id, str):
            raise CenterError(400, "unknown_file_id")
        # (v0.6.0, T3l — D1(j), SPEC TT6) ``to_account``: chuoi cu
        # (v1-v3) van chap nhan nhu danh sach 1 nguoi; danh sach v4
        # toi da 5 nguoi (tran MAX_MENTIONS) — qua 5 hoac phan tu
        # sai mau -> 400 ``bad_to_account``. Gia tri goc duoc giu
        # nguyen khi luu (chuoi van la chuoi, danh sach van la danh
        # sach — test T3i ghim hanh vi nay); ben ghi MOI (outbox)
        # luon gui danh sach.
        try:
            _to_account_list = _as_to_account_list(to_account)
        except ValueError:
            raise CenterError(400, "bad_to_account")
        if _to_account_list is not None:
            if len(_to_account_list) > MAX_MENTIONS:
                raise CenterError(400, "bad_to_account")
            for _target in _to_account_list:
                if not isinstance(_target, str) \
                        or not ACCOUNT_ID_RE.match(_target):
                    raise CenterError(400, "bad_to_account")
        if task_id is not None and not isinstance(task_id, str):
            raise CenterError(400, "bad_task_id")
        if client_key is not None and (
                not isinstance(client_key, str)
                or not client_key.strip()):
            raise CenterError(400, "bad_client_key")
        if source is not None and (
                not isinstance(source, str) or not source):
            raise CenterError(400, "bad_source")
        room = parse_room(room)
        if mentions is not None and (
                not isinstance(mentions, list)
                or any(not isinstance(item, str) for item in mentions)):
            raise CenterError(400, "bad_mentions")
        # T3d (NS-02): mentions do may chu tu tach tu body — gia tri
        # lop goi truyen vao (neu co) chi duoc kiem tra kieu o tren,
        # khong duoc tin. Danh sach tai khoan lay tu accounts.json
        # tren hub (thieu file -> rong: chi "owner" con hop le).
        mentions = parse_mentions(body, read_accounts(self.root))
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            seq, _floor = self._read_seq_locked(events)
            for row in events:
                if row.get("kind") != "message":
                    continue
                # Dedupe gui lai form UI theo client_key (v0.4.0).
                if client_key is not None \
                        and row.get("client_key") == client_key:
                    old = row.get("record") or {}
                    old_fp = _fingerprint_message(old)
                    new_fp = _fingerprint_message({
                        "kind": kind, "body": body, "room": room,
                        "task_id": task_id, "to_account": to_account,
                        "file_id": file_id})
                    if old_fp != new_fp:
                        raise CenterError(409, "client_key_conflict")
                    repaired = self._repair_tag_task_locked(
                        events, tasks, seq, old)
                    if repaired is not None:
                        seq = repaired
                    return old, True
                if row.get("msg_id") == msg_id:
                    stored = row.get("record") or {}
                    # Gui lai cung msg_id: tin da co — kiem tra duong
                    # bu viec tu tag (CHAN-1) roi moi tra.
                    repaired = self._repair_tag_task_locked(
                        events, tasks, seq, stored)
                    if repaired is not None:
                        seq = repaired
                    return stored, True
            if task_id is not None and task_id not in tasks:
                raise CenterError(404, "task_not_found")
            file_meta = None
            if file_id is not None:
                file_meta = self._read_file_meta_locked(file_id)
                if file_meta is None \
                        or file_meta.get("uploaded_by") != from_account:
                    raise CenterError(400, "unknown_file_id")
            if not body and file_meta is None:
                raise CenterError(400, "bad_body")
            now = now_iso()
            report_role = None
            if kind == "bao-cao" and task_id is not None:
                report_role = self._classify_bao_cao_locked(
                    events, task_id, seq + 1, from_account)
            elif kind == "bao-cao":
                report_role = "progress"
            message = {"schema_version": message_schema_version(
                           room, mentions, file_meta is not None,
                           to_account),
                       "msg_id": msg_id,
                       "from_account": from_account,
                       "to_account": to_account,
                       "kind": kind,
                       "task_id": task_id,
                       "body": body,
                       "file": file_meta,
                       "created_at": now,
                       "report_role": report_role,
                       "room": room,
                       "mentions": mentions}
            if source is not None:
                # (v0.6.0, T3h — D3) Chi ghi truong source khi duong
                # noi bo cua hub truyen vao; tin thuong khong co
                # truong nay (= khong phai tin hub).
                message["source"] = source
            seq += 1
            self._append_event_locked(events, seq, {
                "at": now, "kind": "message", "task_id": task_id,
                "msg_id": msg_id, "record": dict(message),
                "client_key": client_key})
            # Tin hoi that moi ghi -> xoa tin hieu "dang tra loi"
            # cua dung tai khoan do o dung phong do (DESIGN §3.9
            # buoc 8). Tin cua chu nhan (from_account="owner")
            # khong co muc typing nen xoa la no-op.
            if kind == "hoi":
                self._clear_typing_locked(from_account, room)
            message = dict(message)
            message["seq"] = seq
            # Tag sinh viec: cung 1 lan giu khoa. Chi tag cua chu
            # nhan khong ghi to_account moi sinh viec; tag Muse va
            # tag da ghi ro nguoi nhan chi nhac ten.
            if kind == "hoi" and room == ROOM_CHUNG and mentions \
                    and body.strip() \
                    and not _tag_task_suppressed(
                        from_account, to_account):
                assignees = self._filter_tag_assignees(
                    mentions, from_account, read_accounts(self.root))
                if assignees:
                    try:
                        _task, seq = self._create_tag_task_locked(
                            events, tasks, seq, from_account, body,
                            msg_id, assignees)
                    except CenterError as exc:
                        # (08/12, N2) Tag sinh ra viec me trung
                        # slug dang bi xoa / da co -> bo qua viec
                        # tao viec, tin van duoc luu.
                        # (08/12, F3) Them story_deleted: tag sinh
                        # ra viec con / cong cua truyen da xoa mem
                        # cung bo qua, tin van duoc luu.
                        if exc.error not in ("slug_deleted",
                                             "duplicate_slug",
                                             "story_deleted"):
                            raise
            return message, False

    @staticmethod
    def _is_report_event(row, account_id):
        """Su kien bao cao cua rieng ``account_id`` (CHAN-2): su kien
        ``task_status`` ma nguoi bao la ``account_id`` va muc dich
        yeu cau la ``da-bao-xong``. Su kien moi co truong
        ``report_by`` + ``to_status``; su kien cu (truoc T3e) suy tu
        history (by + to_status ``da-bao-xong``)."""
        if row.get("kind") != "task_status":
            return False
        history = row.get("history_entry") or {}
        reporter = row.get("report_by") or history.get("by")
        if reporter != account_id:
            return False
        target = row.get("to_status")
        if target is None:
            target = (row.get("record") or {}).get("status")
        return target == "da-bao-xong"

    @staticmethod
    def _latest_return_seq(events, task_id):
        """Seq cua lan tra lai (``da-bao-xong -> dang-lam``) gan nhat
        cua viec, hoac None. Ghe p noi chi dung su kien bao cao MOI
        sau lan tra lai nay (GC-02)."""
        latest = None
        for row in events:
            if row.get("kind") != "task_status":
                continue
            if row.get("task_id") != task_id:
                continue
            history = row.get("history_entry") or {}
            if history.get("from_status") == "da-bao-xong" \
                    and history.get("to_status") == "dang-lam":
                latest = row["seq"]
        return latest

    @staticmethod
    def _classify_bao_cao_locked(events, task_id, next_seq, from_account):
        """2B-NS-03 (CHAN-2): "completion" neu la tin bao-cao DAU
        TIEN cua chinh ``from_account`` co seq lon hon seq cua su
        kien bao cao gan nhat cua chinh nguoi do (chi xet su kien
        sau lan tra lai gan nhat); nguoc lai "progress"."""
        return_seq = CenterStore._latest_return_seq(events, task_id)
        report_seq = None
        for row in events:
            if return_seq is not None and row["seq"] <= return_seq:
                continue
            if row.get("task_id") != task_id:
                continue
            if CenterStore._is_report_event(row, from_account):
                report_seq = row["seq"]
        if report_seq is None:
            return "progress"
        if next_seq <= report_seq:
            # Tin bao-cao toi TRUOC su kien bao cao (gui lai lech thu
            # tu): tinh la bao tien do, phai gui lai tin khac sau moi
            # tinh la bao xong (2B-NS-03).
            return "progress"
        for row in events:
            if row.get("kind") != "message":
                continue
            if row.get("task_id") != task_id:
                continue
            record = row.get("record") or {}
            if record.get("kind") == "bao-cao" \
                    and record.get("from_account") == from_account \
                    and report_seq < row["seq"] < next_seq:
                return "progress"
        return "completion"

    def classify_bao_cao(self, task_id, msg_seq, from_account):
        """Phan loai 1 tin bao-cao da ghi (doc, khong ghi) theo tung
        nguoi gui (2B-NS-03)."""
        events = self.read_events()
        # Gia lap: tin dang xet chua co trong events — dung seq truyen
        # vao de so sanh voi su kien bao cao gan nhat cua chinh nguoi
        # gui do.
        return self._classify_bao_cao_locked(
            events, task_id, msg_seq, from_account)

    def task_report_match(self, task_id):
        """Trang thai bao cao theo tung nguoi lam viec (de UI gan co
        "bao cao chua khop trang thai" — doc 10 §6.4: UI tinh tu
        events.jsonl, khong luu co rieng). Tra ve {account_id:
        {"reported": bool, "matched": bool, "report_seq": int|None}}
        cho moi nguoi trong danh sach assigned_to hien tai."""
        task = self.get_task(task_id)
        if task is None:
            return {}
        events = self.read_events()
        return_seq = self._latest_return_seq(events, task_id)
        reported_by = task.get("reported_by") or []
        out = {}
        for account in _as_assignee_list(task.get("assigned_to")):
            report_seq = None
            for row in events:
                if return_seq is not None and row["seq"] <= return_seq:
                    continue
                if row.get("task_id") != task_id:
                    continue
                if self._is_report_event(row, account):
                    report_seq = row["seq"]
            matched = False
            if report_seq is not None:
                for row in events:
                    if row.get("kind") != "message":
                        continue
                    if row.get("task_id") != task_id:
                        continue
                    record = row.get("record") or {}
                    if record.get("kind") == "bao-cao" \
                            and record.get("from_account") == account \
                            and row["seq"] > report_seq:
                        matched = True
                        break
            out[account] = {"reported": account in reported_by,
                            "matched": matched,
                            "report_seq": report_seq}
        return out

    # -- phong rieng (v0.3.0, T3c — SPEC TT17, DESIGN §8.2) ------------
    def list_rooms(self, accounts):
        """Danh sach phong cho chu nhan tren UI: khung chung + 1 phong
        rieng/tai khoan. Phong xuat hien khi tai khoan tham gia xong
        (P8); chua tham gia thi KHONG co phong; tai khoan da tam
        ngung/go nhung con tin trong phong thi phong thanh LUU TRU
        (chi chu nhan xem lai, khong gui them). ``accounts`` la dict
        tu ``read_accounts`` (account_id -> record)."""
        rooms = [{"room": ROOM_CHUNG, "account_id": None,
                  "display_name": "Khung chung", "archived": False}]
        rooms_with_messages = set()
        for row in self.read_events():
            if row.get("kind") != "message":
                continue
            record = row.get("record") or {}
            msg_room = record.get("room") or ROOM_CHUNG
            if msg_room.startswith("dm:"):
                rooms_with_messages.add(msg_room)
        ordered = sorted(
            accounts,
            key=lambda aid: (accounts[aid].get("display_name") or aid)
            .lower())
        for account_id in ordered:
            record = accounts[account_id] or {}
            dm_room = "dm:" + account_id
            participating = bool(record.get("center_participating"))
            if participating or dm_room in rooms_with_messages:
                rooms.append({
                    "room": dm_room,
                    "account_id": account_id,
                    "display_name":
                        record.get("display_name") or account_id,
                    "archived": not participating,
                })
        return rooms

    def file_visible_rooms(self, file_id):
        """Tap phong cua cac tin tham chieu file (theo quyen tin).
        Tra ve None neu khong co tin nao tham chieu (file chua co tin
        — NS-14: chi nguoi tai len + chu nhan tai duoc)."""
        rooms = set()
        for row in self.read_events():
            if row.get("kind") != "message":
                continue
            record = row.get("record") or {}
            file_meta = record.get("file")
            if isinstance(file_meta, dict) \
                    and file_meta.get("file_id") == file_id:
                rooms.add(record.get("room") or ROOM_CHUNG)
        return rooms or None

    # -- kho nhap theo phong (P9 — drafts.json) ------------------------
    def _read_drafts(self):
        data = _read_json(self.drafts_path)
        drafts = {}
        if isinstance(data, dict) and isinstance(data.get("owner"), dict):
            for room, text in data["owner"].items():
                if isinstance(room, str) and isinstance(text, str):
                    drafts[room] = text
        return drafts

    def _write_drafts(self, drafts):
        _write_json_atomic(self.drafts_path,
                           {"version": 1, "owner": drafts})

    def get_draft(self, room):
        """Ban nhap dang go do cua phong (chi chu — file da chon
        khong giu duoc qua chuyen phong, P9). Phong chua co nhap -> "".
        """
        return self._read_drafts().get(parse_room(room), "")

    def save_draft(self, room, body):
        """Luu nhap phong (chi chu); nhap rong/trang -> xoa muc."""
        room = parse_room(room)
        if not isinstance(body, str):
            raise CenterError(400, "bad_draft")
        with self._locked():
            drafts = self._read_drafts()
            if body.strip():
                drafts[room] = body
            else:
                drafts.pop(room, None)
            self._write_drafts(drafts)

    def delete_draft(self, room):
        """Xoa nhap phong (goi sau khi gui tin xong trong phong do)."""
        room = parse_room(room)
        with self._locked():
            drafts = self._read_drafts()
            if room in drafts:
                del drafts[room]
                self._write_drafts(drafts)

    # -- moc da doc + huy hieu chua doc (P7 — read_state.json;
    # luat da doc MOI v0.6.0/T3i thay NS-08 cu: chi bam vien
    # "N tin moi" moi danh dau, phuc vu fragment KHONG tu danh
    # dau — xem mark_room_read + ui_app.py:1778) --
    def _read_state(self):
        data = _read_json(self.read_state_path)
        state = {}
        if isinstance(data, dict) and isinstance(data.get("owner"), dict):
            for room, seq in data["owner"].items():
                if isinstance(room, str) and isinstance(seq, int) \
                        and not isinstance(seq, bool) and seq >= 0:
                    state[room] = seq
        return state

    def _write_read_state(self, state):
        _write_json_atomic(self.read_state_path,
                           {"version": 1, "owner": state})

    def get_read_watermark(self, room):
        """Moc seq da doc cua chu nhan trong phong (mac dinh 0)."""
        return self._read_state().get(parse_room(room), 0)

    def mark_room_read(self, room, seq):
        """Cap nhat moc da doc cua chu nhan cho phong — CHI TANG,
        khong giam. Tra ve moc moi.

        LUAT DA DOC MOI (v0.6.0, T3i — thay NS-08 cu): phuc vu
        fragment chat KHONG tu danh dau da doc — chi goi ham nay
        khi chu nhan bam vien "N tin moi" (POST /center/mark-read).
        """
        room = parse_room(room)
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
            return self.get_read_watermark(room)
        with self._locked():
            state = self._read_state()
            if seq > state.get(room, 0):
                state[room] = seq
                self._write_read_state(state)
            return state.get(room, 0)

    def room_unread_counts(self):
        """{room: so tin chua doc cua chu nhan} — tin co seq > moc
        da doc cua phong VA from_account != "owner" (khong dem tin
        chinh chu nhan gui). Chi chu nhan co huy hieu (tai khoan
        khong dung UI, khong co moc doc)."""
        state = self._read_state()
        counts = {}
        entries = self._read_event_index()
        deleted = self._deleted_message_seqs(entries)
        for entry in entries:
            if entry.get("kind") != "message" or entry["seq"] in deleted:
                continue
            room = entry.get("room") or ROOM_CHUNG
            counts.setdefault(room, 0)
            if entry.get("from_account") == "owner":
                continue
            if entry["seq"] > state.get(room, 0):
                counts[room] += 1
        return counts

    def rooms_with_unread_owner_mention(self):
        """{room} co tin mentions chua "owner" ma seq con sau moc
        da doc cua phong — de UI hien huy hieu "@" rieng ben canh
        huy hieu so (T3d, P7). Tin chinh chu nhan gui khong tinh
        (chu nhan da biet minh viet gi); chi chu nhan co huy hieu
        (tai khoan khong dung UI)."""
        state = self._read_state()
        rooms = set()
        entries = self._read_event_index()
        deleted = self._deleted_message_seqs(entries)
        for entry in entries:
            if entry.get("kind") != "message" or entry["seq"] in deleted:
                continue
            if "owner" not in (entry.get("mentions") or []):
                continue
            if entry.get("from_account") == "owner":
                continue
            room = entry.get("room") or ROOM_CHUNG
            if entry["seq"] > state.get(room, 0):
                rooms.add(room)
        return rooms

    # -- file dinh kem (v0.2.5, Q-C7 — doc 10 §5.7, DESIGN §10) ---------
    def _file_dirs(self):
        """(02/12) Cac thu muc kho file theo thu tu uu tien: thu muc
        nguoi dung chon (file_store_dir) truoc, thu muc mac dinh
        center/files sau — file cu o duong dan truoc van doc/xoa
        duoc, file moi ghi vao thu muc dang chon."""
        dirs = []
        configured = load_center_config(self.root).get("file_store_dir")
        if configured:
            dirs.append(Path(configured))
        default = self.center_dir / "files"
        if default not in dirs:
            dirs.append(default)
        return dirs

    def _find_file_dir(self, file_id):
        for directory in self._file_dirs():
            if (directory / ("%s.meta.json" % file_id)).exists() \
                    or (directory / file_id).exists():
                return directory
        return self._file_dirs()[0]

    def file_bytes_path(self, file_id):
        """Duong dan bytes cua file (ten CHI la file_id — ten goc
        KHONG bao gio thanh duong dan, chong path traversal)."""
        return self._find_file_dir(file_id) / file_id

    def _file_meta_path(self, file_id):
        return self._find_file_dir(file_id) / ("%s.meta.json" % file_id)

    @staticmethod
    def _validate_file_name(file_name):
        """Kiem tra ten file goc: rong / qua 200 ky tu / chua ky tu
        dieu khien (CR/LF) / khop mau secret R6 -> CenterError 400.
        Ten khong bao gio dung lam duong dan (chi de hien thi)."""
        if not isinstance(file_name, str) or not file_name:
            raise CenterError(400, "bad_file_name")
        if len(file_name) > MAX_FILE_NAME_LEN:
            raise CenterError(400, "bad_file_name")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in file_name):
            raise CenterError(400, "bad_file_name")
        label = find_secret_like(file_name)
        if label is not None:
            raise CenterError(400, "blocked_secret_pattern")

    def _read_file_meta_locked(self, file_id):
        """Doc sidecar + kiem tra bytes ton tai (da giu khoa hoac
        doc don). Tra ve dict metadata, hoac None khi khong ton tai
        / sai mau / sidecar hong / thieu bytes (file do coi nhu
        khong ton tai — 404 chung)."""
        if not isinstance(file_id, str) or not FILE_ID_RE.match(file_id):
            return None
        meta = _read_json(self._file_meta_path(file_id))
        if not isinstance(meta, dict):
            return None
        if meta.get("file_id") != file_id:
            return None
        if meta.get("deleted"):
            return meta
        try:
            info = os.lstat(self.file_bytes_path(file_id))
        except OSError:
            return None
        import stat as _stat
        if not _stat.S_ISREG(info.st_mode):
            return None
        return meta

    def get_file_meta(self, file_id):
        """Metadata file (sidecar), hoac None. Doc khong can khoa
        (sidecar ghi tmp+rename — doc duoc ban hoan chinh)."""
        return self._read_file_meta_locked(file_id)

    def _store_total_bytes_locked(self):
        """Tong dung luong bytes file trong kho (chi tinh file bytes
        dung mau file_id; bo qua sidecar + file tmp). Kiem tra nhanh
        moi lan tai len (UCT-09)."""
        total = 0
        entries = []
        seen_ids = set()
        for directory in self._file_dirs():
            try:
                found = list(directory.iterdir())
            except OSError:
                continue
            for entry in found:
                if entry.name in seen_ids:
                    continue
                seen_ids.add(entry.name)
                entries.append(entry)
        for entry in entries:
            if not FILE_ID_RE.match(entry.name):
                continue
            try:
                if entry.is_file() and not entry.is_symlink():
                    total += entry.stat().st_size
            except OSError:
                continue
        return total

    def save_file(self, uploaded_by, file_name, data):
        """Luu 1 file dinh kem vao kho. Tra ve metadata dict.

        thu tu kiem tra (khong luu gi khi loi): rong -> 400
        ``empty_file``; qua 200 MB/file -> 413 ``file_too_large``
        (PERMANENT); ten file sai/mau secret -> 400; tong kho day
        4 GB -> 413 ``store_full`` (RETRYABLE — kho day la tam
        thoi, don kho xong gui lai duoc). Tu v0.5.0 (SPEC TT19):
        truoc khi quyet 413, neu tong kho >= nguong tu don
        (mac dinh 80%) thi don ngay trong luong nay roi tinh lai
        tong — chi 413 khi tong + file moi > 4 GB. Ghi bytes
        tmp+rename (600) roi sidecar tmp+rename (600); chi khi ca 2
        xong moi tra ``file_id``. Moi ghi giu ``store.lock`` (tranh
        2 lan tai len cung luc lam lech tong dung luong kho).
        """
        if not isinstance(data, (bytes, bytearray)):
            raise CenterError(400, "bad_file")
        data = bytes(data)
        if len(data) == 0:
            raise CenterError(400, "empty_file")
        if len(data) > MAX_FILE_BYTES:
            raise CenterError(413, "file_too_large")
        self._validate_file_name(file_name)
        if not isinstance(uploaded_by, str) or not uploaded_by:
            raise CenterError(400, "bad_uploaded_by")
        file_id = "f-" + _secrets.token_hex(6)
        sha256 = hashlib.sha256(data).hexdigest()
        meta = {"file_id": file_id,
                "file_name": file_name,
                "file_size": len(data),
                "sha256": sha256,
                "uploaded_by": uploaded_by,
                "uploaded_at": now_iso()}
        # Tu don khi kho gan day (v0.5.0, SPEC TT19 — CHAN-1 da sua):
        # neu tong kho >= nguong (mac dinh 80% kho 2 GB) thi don ngay
        # trong luong tai len, TRUOC KHI quyet 413; don xong tinh lai
        # tong — chi tu choi 413 khi tong + file moi > 2 GB (khong
        # xoa file dang dung). Don goi ban NOI BO _prune_locked() /
        # _prune_files_locked() (da giu khoa); CAM goi thang
        # prune()/prune_files() public tu trong nay — 2 ham public tu
        # giu store.lock ben trong, goi tu trong save_file se treo
        # vinh vien (flock lay lan 2 tren fd khac — NS-01).
        config = load_center_config(self.root)
        with self._locked():
            write_dir = self._file_dirs()[0]
            write_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(write_dir, 0o700)
            except OSError:
                pass
            total = self._store_total_bytes_locked()
            threshold = config["prune_near_full_fraction"] \
                * MAX_FILE_STORE_BYTES
            if total >= threshold:
                # GC-F02: tu don cung truyen cursor (doc 1 lan trong
                # lan don nay, goi ban NOI BO _prune_locked — da giu
                # khoa, CAM goi prune()/prune_all() public o day).
                pruned = self._prune_locked(
                    max_age_days=config["prune_retention_days"],
                    cursors=load_center_cursors(self.root))
                files_pruned = self._prune_files_locked()
                result = self._merge_prune_results(pruned, files_pruned)
                self._write_prune_state_locked(result, "near_full")
                total = self._store_total_bytes_locked()
            if total + len(data) > MAX_FILE_STORE_BYTES:
                raise CenterError(413, "store_full")
            target = write_dir / file_id
            tmp_path = write_dir / (file_id + ".tmp")
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                         0o600)
            try:
                os.write(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            os.replace(tmp_path, target)
            _write_json_atomic(self._file_meta_path(file_id), meta)
        return dict(meta)

    def _mark_file_deleted_locked(self, file_id):
        meta = self._read_file_meta_locked(file_id)
        try:
            self.file_bytes_path(file_id).unlink()
        except OSError:
            pass
        if isinstance(meta, dict):
            meta = dict(meta); meta["deleted"] = True
            meta["deleted_at"] = now_iso()
            _write_json_atomic(self._file_meta_path(file_id), meta)
        return meta

    def delete_message(self, seq=None, msg_id=None):
        with self._locked():
            entries = self._read_event_index()
            target = next((e for e in entries if e.get("kind") == "message"
                           and (e.get("seq") == seq or e.get("msg_id") == msg_id)), None)
            if target is None:
                raise CenterError(404, "message_not_found")
            row = self._read_event_at(target)
            record = (row or {}).get("record") or {}
            target_file_id = target.get("file_id") or (
                (record.get("file") or {}).get("file_id")
                if isinstance(record.get("file"), dict) else None)
            if target_file_id:
                _t, _f, locked_ids, _s, _c = \
                    self._toa_soan_protected_locked()
                if target_file_id in locked_ids:
                    raise CenterError(409, "final_locked_message")
            task_id = record.get("task_id")
            if task_id:
                task = self._read_tasks_locked().get(task_id) or {}
                if task.get("status") not in TERMINAL_STATUSES:
                    raise CenterError(409, "open_task_message")
            events = self._read_events_locked()
            current_seq, _floor = self._read_seq_locked(events)
            tombstone = {"kind": "message_deleted", "at": now_iso(),
                         "record": {"deleted_seq": target["seq"],
                                    "msg_id": target.get("msg_id")}}
            self._append_event_locked(events, current_seq + 1, tombstone)
            file_id = target.get("file_id")
            if file_id:
                self._mark_file_deleted_locked(file_id)
            return {"deleted_seq": target["seq"]}

    def _file_message_link_locked(self, events, file_id):
        """Tin nhan gan file_id (seq/msg_id/room/task_id) hoac None."""
        for row in events:
            if row.get("kind") != "message":
                continue
            record = row.get("record") or {}
            file_meta = record.get("file")
            if isinstance(file_meta, dict) \
                    and file_meta.get("file_id") == file_id:
                return {"seq": row.get("seq"),
                        "msg_id": row.get("msg_id"),
                        "room": record.get("room"),
                        "task_id": record.get("task_id")
                        or row.get("task_id")}
        return None

    def _file_open_task_locked(self, events, tasks, file_id):
        """task_id dang mo gan voi file, hoac None (02/12: chan xoa
        file gan viec dang mo, cung luat delete_message)."""
        link = self._file_message_link_locked(events, file_id)
        if not link or not link.get("task_id"):
            return None
        task = tasks.get(link["task_id"]) or {}
        if task.get("status") not in TERMINAL_STATUSES:
            return link["task_id"]
        return None

    def list_files(self):
        """(02/12) Liet ke kho file tu sidecar: ten, dung luong,
        nguoi gui, ngay, phong/tin gan kem, trang thai. Moi nhat
        truoc. File da xoa van liet ke voi deleted=True."""
        with self._locked():
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            _t, _f, locked_ids, _s, _c = \
                self._toa_soan_protected_locked()
            rows = []
            entries = []
            seen_names = set()
            for directory in self._file_dirs():
                try:
                    found = list(directory.iterdir())
                except OSError:
                    continue
                for entry in found:
                    if entry.name in seen_names:
                        continue
                    seen_names.add(entry.name)
                    entries.append((entry, directory))
            for path, store_dir in entries:
                name = path.name
                if not name.endswith(".meta.json"):
                    continue
                file_id = name[:-len(".meta.json")]
                if not FILE_ID_RE.match(file_id):
                    continue
                meta = _read_json(path)
                if not isinstance(meta, dict) \
                        or meta.get("file_id") != file_id:
                    continue
                link = self._file_message_link_locked(events, file_id)
                rows.append({
                    "file_id": file_id,
                    "file_name": meta.get("file_name"),
                    "file_size": meta.get("file_size"),
                    "uploaded_by": meta.get("uploaded_by"),
                    "uploaded_at": meta.get("uploaded_at"),
                    "deleted": bool(meta.get("deleted")),
                    "room": (link or {}).get("room"),
                    "msg_id": (link or {}).get("msg_id"),
                    "seq": (link or {}).get("seq"),
                    "task_id": (link or {}).get("task_id"),
                    "open_task_id": self._file_open_task_locked(
                        events, tasks, file_id),
                    # (03/12) Vi tri luu that cua file: thu muc
                    # chua sidecar + co phai thu muc mac dinh
                    # center/files hay khong.
                    "store_dir": str(store_dir),
                    "store_is_default": (
                        store_dir == self.center_dir / "files"),
                    "final_locked": file_id in locked_ids,
                    "sha256": meta.get("sha256"),
                })
            rows.sort(key=lambda item: item.get("uploaded_at") or "",
                      reverse=True)
            return rows

    # -- module Toa soan (06/12/2026) -----------------------------------
    @staticmethod
    def _toa_soan_reader():
        from pc.center import toa_soan_reader
        return toa_soan_reader

    def _toa_soan_files_meta_locked(self):
        rows = []
        seen = set()
        for directory in self._file_dirs():
            try:
                entries = list(directory.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.name in seen or not entry.name.endswith(
                        ".meta.json"):
                    continue
                seen.add(entry.name)
                file_id = entry.name[:-len(".meta.json")]
                if not FILE_ID_RE.match(file_id):
                    continue
                meta = _read_json(entry)
                if not isinstance(meta, dict) \
                        or meta.get("file_id") != file_id:
                    continue
                rows.append({
                    "file_id": file_id,
                    "file_name": meta.get("file_name"),
                    "sha256": meta.get("sha256"),
                    "file_size": meta.get("file_size"),
                    "uploaded_by": meta.get("uploaded_by"),
                    "uploaded_at": meta.get("uploaded_at"),
                    "deleted": bool(meta.get("deleted")),
                    "content_exists": self.file_bytes_path(
                        file_id).exists(),
                    "recomputed_sha256": None,
                    "text": None,
                    "changed": False,
                })
        return rows

    def _toa_soan_snapshot_locked(self, ledger_text_only=False):
        """Ban chup du lieu Toa soan — CHI goi khi da giu khoa."""
        reader = self._toa_soan_reader()
        events = self._read_events_locked()
        tasks = self._read_tasks_locked()
        deleted_seqs = set()
        for row in events:
            if row.get("kind") == "message_deleted":
                deleted_seqs.add(
                    (row.get("record") or {}).get("deleted_seq"))
        messages = []
        for row in events:
            if row.get("kind") != "message":
                continue
            record = row.get("record") or {}
            file_meta = record.get("file")
            messages.append({
                "seq": row.get("seq"),
                "msg_id": row.get("msg_id"),
                "task_id": record.get("task_id") or row.get("task_id"),
                "from_account": record.get("from_account"),
                "body": record.get("body") or "",
                "file_id": file_meta.get("file_id")
                if isinstance(file_meta, dict) else None,
                "created_at": record.get("created_at"),
                "deleted": row.get("seq") in deleted_seqs,
            })
        files = self._toa_soan_files_meta_locked()
        if ledger_text_only:
            for item in files:
                name = item.get("file_name") or ""
                if not name.endswith("-MA-BAM-FINAL.md"):
                    continue
                try:
                    item["text"] = self.file_bytes_path(
                        item["file_id"]).read_bytes().decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    item["text"] = None
        seq, _floor = self._read_seq_locked(events)
        return {"tasks": [_normalize_task(t) for t in tasks.values()],
                "messages": messages, "files": files,
                "latest_seq": seq}

    def toa_soan_snapshot(self):
        """Ban chup hai giai doan (thiet ke 3.2): sao chep truong can
        thiet trong mot lan giu khoa, bam + doc noi dung ngoai khoa,
        doi chieu lai thong tin file khong doi sau khi bam."""
        reader = self._toa_soan_reader()
        with self._locked():
            snapshot = self._toa_soan_snapshot_locked()
        for item in snapshot["files"]:
            if item.get("deleted") or not item.get("content_exists"):
                continue
            if not reader._any_story_file_name(item.get("file_name")):
                continue
            try:
                data = self.file_bytes_path(item["file_id"]).read_bytes()
            except OSError:
                item["content_exists"] = False
                continue
            item["recomputed_sha256"] = hashlib.sha256(data).hexdigest()
            if len(data) <= 4 * 1024 * 1024:
                try:
                    item["text"] = data.decode("utf-8")
                except UnicodeDecodeError:
                    item["text"] = None
        with self._locked():
            current = {f["file_id"]: f
                       for f in self._toa_soan_files_meta_locked()}
        for item in snapshot["files"]:
            now_meta = current.get(item["file_id"])
            if now_meta is None \
                    or now_meta.get("sha256") != item.get("sha256") \
                    or now_meta.get("file_size") != item.get("file_size") \
                    or now_meta.get("deleted") != item.get("deleted"):
                item["changed"] = True
                item["recomputed_sha256"] = None
        # (1.5.0, §3.2) Tiem registry truyen da xoa vao snapshot
        # huong UI. Registry hong -> raise 500 fail-closed (§3.4).
        # KHONG tiem trong _toa_soan_snapshot_locked: ham khoa FINAL
        # va _toa_soan_protected_locked dung ham do va se vo theo.
        with self._locked():
            snapshot["deleted_stories"] = \
                self._read_deleted_stories_locked()
        return snapshot

    def _toa_soan_protected_locked(self):
        reader = self._toa_soan_reader()
        snapshot = self._toa_soan_snapshot_locked(ledger_text_only=True)
        task_ids, file_ids, stories, candidates = \
            reader.protected_sets(snapshot)
        locked_ids = reader.locked_file_ids(snapshot)
        return task_ids, file_ids, locked_ids, stories, candidates

    def toa_soan_waiting_gates(self):
        reader = self._toa_soan_reader()
        with self._locked():
            snapshot = self._toa_soan_snapshot_locked(
                ledger_text_only=True)
            # (1.5.0, §3.2) Tiem them o day vi ham nay dung snapshot
            # thang tu _toa_soan_snapshot_locked, khong qua wrapper
            # toa_soan_snapshot() — neu khong, huy hieu "Cong cho"
            # van tinh truyen da xoa.
            snapshot["deleted_stories"] = \
                self._read_deleted_stories_locked()
        return reader.count_waiting_gates(snapshot)

    def delete_file_owner(self, file_id):
        if not isinstance(file_id, str) or not FILE_ID_RE.match(file_id):
            raise CenterError(400, "bad_file_id")
        with self._locked():
            if self._read_file_meta_locked(file_id) is None:
                raise CenterError(404, "file_not_found")
            _t, _f, locked_ids, _s, _c = self._toa_soan_protected_locked()
            if file_id in locked_ids:
                raise CenterError(409, "final_locked")
            events = self._read_events_locked()
            tasks = self._read_tasks_locked()
            if self._file_open_task_locked(events, tasks, file_id):
                raise CenterError(409, "open_task_file")
            current_seq, _floor = self._read_seq_locked(events)
            self._append_event_locked(events, current_seq + 1, {
                "kind": "file_deleted", "at": now_iso(),
                "record": {"deleted_file_id": file_id}})
            self._mark_file_deleted_locked(file_id)
            return {"deleted_file_id": file_id}

    def delete_files_owner(self, file_ids):
        """(02/12) Xoa hang loat: tung file qua delete_file_owner de
        dau xoa dong bo tung file; file bi chan/khong ton tai duoc
        ghi rieng, khong dung ca loat."""
        result = {"deleted": [], "blocked": [], "missing": [],
                  "locked": []}
        seen = set()
        for file_id in file_ids or []:
            if not isinstance(file_id, str) or file_id in seen:
                continue
            seen.add(file_id)
            try:
                self.delete_file_owner(file_id)
                result["deleted"].append(file_id)
            except CenterError as exc:
                if exc.error == "final_locked":
                    result["locked"].append(file_id)
                elif exc.error == "open_task_file":
                    result["blocked"].append(file_id)
                else:
                    result["missing"].append(file_id)
        return result

    def delete_file(self, file_id):
        """Xoa bytes + sidecar cua 1 file (khi phat hien secret trong
        file — NS-09 — hoac khi ghi tin tham chieu loi). Tra ve True
        neu xoa duoc it nhat 1 phan. Ban ghi tin trong events.jsonl
        (append-only) GIU NGUYEN — luc do tai ve tra 404 chung."""
        if not isinstance(file_id, str) or not FILE_ID_RE.match(file_id):
            return False
        deleted = False
        with self._locked():
            for path in (self.file_bytes_path(file_id),
                         self._file_meta_path(file_id)):
                try:
                    path.unlink()
                    deleted = True
                except FileNotFoundError:
                    continue
                except OSError:
                    continue
        return deleted

    def _referenced_file_ids_locked(self, events):
        """Tap file_id duoc tin nhan trong events tham chieu."""
        referenced = set()
        for row in events:
            if row.get("kind") != "message":
                continue
            record = row.get("record") or {}
            file_meta = record.get("file")
            if isinstance(file_meta, dict):
                file_id = file_meta.get("file_id")
                if isinstance(file_id, str):
                    referenced.add(file_id)
        return referenced

    def _delete_file_pair_locked(self, file_id):
        """Xoa cap bytes+sidecar (da giu khoa). Tra ve so byte giai
        phong (0 neu khong co gi de xoa)."""
        freed = 0
        target = self.file_bytes_path(file_id)
        try:
            freed = target.stat().st_size
        except OSError:
            freed = 0
        for path in (target, self._file_meta_path(file_id)):
            try:
                path.unlink()
            except OSError:
                continue
        return freed

    def prune_files(self, now=None):
        """Quet don file dinh kem — xoa file khong co tin nao tham
        chieu ma da qua 7 ngay (tinh tu ``uploaded_at`` trong sidecar;
        file do chua co sidecar thi tinh tu mtime bytes). File co tin
        tham chieu song theo tin do (tin bi prune -> xoa file o ham
        ``prune``). Tra ve thong ke.

        Tu v0.5.0 (SPEC TT19): 1 lan don day du chay qua
        ``prune_all()`` (prune su kien + prune file trong 1 lan giu
        khoa); ham nay giu lai cho CLI ``prune-files`` + tuong thich
        nguoc."""
        with self._locked():
            return self._prune_files_locked(now=now)

    def _prune_files_locked(self, now=None):
        """Quet don file — CHI goi khi DA GIU ``store.lock`` (khong
        lay khoa lai). Dung trong ``prune_all()`` + ``save_file()``
        (tu don khi kho gan day) de tranh deadlock do flock lay lan 2
        tren fd khac (NS-01 — lay khoa lan 2 treo vinh vien)."""
        if now is None:
            now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=FILE_UNREFERENCED_MAX_AGE_DAYS)
        events = self._read_events_locked()
        referenced = self._referenced_file_ids_locked(events)
        _t, protected_files, _l, _s, _c = \
            self._toa_soan_protected_locked()
        deleted = 0
        kept = 0
        freed = 0
        entries = []
        seen_names = set()
        for directory in self._file_dirs():
            try:
                found = list(directory.iterdir())
            except OSError:
                continue
            for entry in found:
                if entry.name in seen_names:
                    continue
                seen_names.add(entry.name)
                entries.append(entry)
        for entry in entries:
            if entry.suffix == ".json" and entry.name.endswith(
                    ".meta.json"):
                continue  # sidecar xoa kem bytes, khong xet rieng
            if not FILE_ID_RE.match(entry.name):
                continue
            file_id = entry.name
            if file_id in referenced or file_id in protected_files:
                kept += 1
                continue
            stamp = None
            meta = _read_json(self._file_meta_path(file_id))
            if isinstance(meta, dict):
                stamp = parse_iso_timestamp(meta.get("uploaded_at"))
            if stamp is None:
                try:
                    stamp = datetime.fromtimestamp(
                        entry.stat().st_mtime, tz=timezone.utc)
                except OSError:
                    stamp = None
            if stamp is not None and stamp >= cutoff:
                kept += 1
                continue
            freed += self._delete_file_pair_locked(file_id)
            deleted += 1
        return {"deleted": deleted, "kept": kept,
                "freed_bytes": freed}

    # -- seen_at ----------------------------------------------------------
    def record_seen(self, account_id, task_ids, now=None):
        """Ghi seen_at cho lan fetch dau tien (C-2).

        CHI ghi cho viec co assigned_to == account_id va seen_at con
        null. Moc = thoi diem store commit xong ghi. Tra ve danh sach
        task_id vua duoc ghi moc (rong = khong co gi moi).
        """
        if now is None:
            now = now_iso()
        newly = []
        with self._locked():
            tasks = self._read_tasks_locked()
            seen = self._read_seen_locked()
            account_seen = seen.setdefault(account_id, {})
            changed = False
            for task_id in task_ids or []:
                task = tasks.get(task_id)
                if task is None:
                    continue
                if account_id not in _as_assignee_list(
                        task.get("assigned_to")):
                    continue
                if task_id in account_seen:
                    continue
                account_seen[task_id] = now
                task = dict(task)
                task["seen_at"] = now
                tasks[task_id] = task
                newly.append(task_id)
                changed = True
            if changed:
                self._write_seen_locked(seen)
                self._write_tasks_locked(tasks)
        return newly

    # -- rebuild ----------------------------------------------------------
    def rebuild_tasks_state(self):
        """Rebuild snapshot tu events.jsonl (GC-13).

        Tai hien trang thai tung viec theo thu tu seq; seen_at lay tu
        seen_state.json NHUNG chi giu moc sau lan chuyen tay gan nhat
        (nguon moc: history.at — 2B-GC-04); dong thoi bu tin
        giao-viec cho viec mo coi + quet tin tag thieu viec de tao
        viec bu (CHAN-1, §5.4). Tra ve thong ke.
        """
        with self._locked():
            events = self._read_events_locked()
            tasks = {}
            for row in events:
                kind = row.get("kind")
                if kind == "task_created":
                    record = row.get("record") or {}
                    if record.get("task_id"):
                        tasks[record["task_id"]] = _normalize_task(record)
                elif kind in ("task_status", "task_reassigned",
                               "task_updated", "task_deleted",
                               "task_restored"):
                    record = row.get("record") or {}
                    if record.get("task_id"):
                        tasks[record["task_id"]] = _normalize_task(record)
                elif kind in ("task_archived", "task_hard_deleted"):
                    record = row.get("record") or {}
                    archived_id = record.get("task_id") or row.get("task_id")
                    if archived_id:
                        tasks.pop(archived_id, None)
            seen = self._read_seen_locked()
            dropped = 0
            for task_id, task in tasks.items():
                handover_at = None
                for entry in task.get("history") or []:
                    if not isinstance(entry, dict):
                        continue
                    old_list = _as_assignee_list(
                        entry.get("from_assigned_to"))
                    new_list = _as_assignee_list(
                        entry.get("to_assigned_to"))
                    if old_list != new_list:
                        stamp = parse_iso_timestamp(entry.get("at"))
                        if stamp is not None and (
                                handover_at is None or stamp > handover_at):
                            handover_at = stamp
                candidates = []
                for account, per_task in list(seen.items()):
                    stamp_text = per_task.get(task_id)
                    if stamp_text is None:
                        continue
                    stamp = parse_iso_timestamp(stamp_text)
                    if stamp is None:
                        del per_task[task_id]
                        dropped += 1
                        continue
                    if handover_at is not None and stamp <= handover_at:
                        # Moc cu hon lan chuyen tay gan nhat: bo.
                        del per_task[task_id]
                        dropped += 1
                        continue
                    candidates.append((stamp, stamp_text))
                if candidates:
                    task["seen_at"] = min(candidates)[1]
                else:
                    task["seen_at"] = None
            for account in list(seen):
                if not seen[account]:
                    del seen[account]
            self._write_seen_locked(seen)
            self._write_tasks_locked(tasks)
            seq = max((row["seq"] for row in events), default=0)
            repaired = 0
            for task_id, task in tasks.items():
                before = seq
                new_seq = self._ensure_assign_message_locked(
                    events, seq, task)
                if new_seq is not None:
                    seq = new_seq
                    repaired += 1
            # Quet tin tag thieu viec (CHAN-1, §5.4): tin hoi o khung
            # chung co mentions ma khong co viec nao voi source_msg_id
            # tuong ung -> tao viec bu (loc tai thoi diem rebuild).
            tag_repaired = 0
            have_source = {t.get("source_msg_id") for t in tasks.values()
                           if t.get("source_msg_id")}
            accounts = read_accounts(self.root)
            for row in list(events):
                if row.get("kind") != "message":
                    continue
                record = row.get("record") or {}
                if record.get("kind") != "hoi":
                    continue
                if (record.get("room") or ROOM_CHUNG) != ROOM_CHUNG:
                    continue
                mentions = record.get("mentions") or []
                if not mentions:
                    continue
                body = record.get("body") or ""
                if not body.strip():
                    continue
                msg_id = row.get("msg_id")
                if not isinstance(msg_id, str) \
                        or not MSG_ID_RE.match(msg_id):
                    continue
                if msg_id in have_source:
                    continue
                # Tag Muse, hoac tin da ghi ro to_account, chi
                # nhac ten — rebuild khong tao viec bu cho tin nay.
                if _tag_task_suppressed(
                        record.get("from_account"),
                        record.get("to_account")):
                    continue
                assignees = self._filter_tag_assignees(
                    mentions, record.get("from_account"), accounts)
                if not assignees:
                    continue
                try:
                    _task, seq = self._create_tag_task_locked(
                        events, tasks, seq, record.get("from_account"),
                        body, msg_id, assignees, orphan_repair=True)
                except CenterError as exc:
                    # (08/12, N2) Tag sinh ra viec me trung slug
                    # dang bi xoa / da co -> bo qua dong tin nay,
                    # tiep tuc quet rebuild.
                    # (08/12, F3) Them story_deleted: tag sinh ra
                    # viec con / cong cua truyen da xoa mem cung
                    # bo qua dong tin nay.
                    if exc.error not in ("slug_deleted",
                                         "duplicate_slug",
                                         "story_deleted"):
                        raise
                    continue
                have_source.add(msg_id)
                tag_repaired += 1
            _floor = self._read_seq_locked(events)[1]
            self._write_seq_locked(seq, _floor)
            return {"tasks": len(tasks), "events": len(events),
                    "seen_dropped": dropped, "orphan_repaired": repaired,
                    "tag_repaired": tag_repaired}

    # -- prune ------------------------------------------------------------
    def prune(self, max_events=PRUNE_MAX_EVENTS,
              max_age_days=PRUNE_MAX_AGE_DAYS, cursors=None,
              last_fetch_at=None, now=None):
        """Cat tia events.jsonl (SUY LUAN): toi da ``max_events`` su
        kien moi nhat + toi da ``max_age_days`` ngay.

        Chi cat su kien co seq <= watermark (min cursor cac tai khoan
        da keo trong 30 ngay gan nhat; tai khoan im lang qua 30 ngay
        bi loai khoi min — NS-10). Chua co cursor thi chi cat theo
        tuoi. Truoc khi cat, chep sang archive/ (ca viec + tin).
        VieC xong/huy qua 30 ngay duoc chep snapshot sang archive
        (ban sao luu tru; snapshot song van giu de tra GET).
        Tra ve thong ke.

        Tu v0.5.0 (SPEC TT19): 1 lan don day du chay qua
        ``prune_all()`` (prune su kien + prune file trong 1 lan giu
        khoa) — ham nay la wrapper giu khoa roi goi ban noi bo."""
        with self._locked():
            return self._prune_locked(
                max_events=max_events, max_age_days=max_age_days,
                cursors=cursors, last_fetch_at=last_fetch_at, now=now)

    def _prune_locked(self, max_events=PRUNE_MAX_EVENTS,
                      max_age_days=PRUNE_MAX_AGE_DAYS, cursors=None,
                      last_fetch_at=None, now=None):
        """Cat tia events.jsonl — CHI goi khi DA GIU ``store.lock``
        (khong lay khoa lai). Xem ``prune()`` ve luat cat/archive.
        Dung trong ``prune_all()`` + ``save_file()`` (NS-01)."""
        if now is None:
            now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=max_age_days)
        events = self._read_events_locked()
        tasks = self._read_tasks_locked()
        seq, floor = self._read_seq_locked(events)
        watermark = None
        if cursors:
            active = []
            for account, cursor_seq in cursors.items():
                if not isinstance(cursor_seq, int):
                    continue
                last = None
                if last_fetch_at:
                    last = parse_iso_timestamp(
                        last_fetch_at.get(account))
                if last is not None and (now - last).days > 30:
                    continue  # im lang qua 30 ngay: loai khoi min
                active.append(cursor_seq)
            if active:
                watermark = min(active)
        cut = []
        keep = []
        # Cat theo so luong: chi cat su kien cu nhat co seq <=
        # watermark (neu co watermark); khong co watermark thi
        # KHONG cat theo so luong (an toan hon mat tin).
        over_budget = 0
        if watermark is not None and len(events) > max_events:
            over_budget = len(events) - max_events
        open_task_ids = {
            tid for tid, task in tasks.items()
            if task.get("status") not in TERMINAL_STATUSES}
        protected_tasks, protected_files, _l, _s, _c = \
            self._toa_soan_protected_locked()
        for row in events:
            stamp = parse_iso_timestamp(row.get("at"))
            too_old = stamp is not None and stamp < cutoff
            row_file_id = ((row.get("record") or {}).get("file")
                           or {}).get("file_id") \
                if isinstance((row.get("record") or {}).get("file"),
                              dict) else None
            row_protected = (
                (row.get("task_id") or (row.get("record") or {}).get(
                    "task_id")) in protected_tasks
                or row_file_id in protected_files)
            if row_protected:
                too_old = False
            # (Dot 2 HUB-03/04, 28/11) Cat theo tuoi cung phai qua
            # watermark va khong cat su kien cua viec dang mo.
            if too_old and watermark is not None \
                    and row["seq"] > watermark:
                too_old = False
            row_task = row.get("task_id") or (
                (row.get("record") or {}).get("task_id"))
            if row_task in open_task_ids:
                too_old = False
            over_count = over_budget > 0 \
                and row["seq"] <= watermark \
                and row_task not in open_task_ids \
                and not row_protected
            if too_old or over_count:
                cut.append(row)
                if over_count:
                    over_budget -= 1
            else:
                keep.append(row)
        # Gioi han so luong: neu van vuot tran ma khong co
        # watermark thi KHONG cat them (an toan hon mat tin).
        if not cut:
            return {"cut": 0, "kept": len(keep), "watermark": watermark,
                    "archived_tasks": 0, "archive_file": None,
                    "files_deleted": 0}
        stamp_tag = now.strftime("%Y%m%d-%H%M%S")
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.archive_dir, 0o700)
        except OSError:
            pass
        archive_path = self.archive_dir / (
            "events-%s.jsonl" % stamp_tag)
        with open(archive_path, "a", encoding="utf-8") as handle:
            for row in cut:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(archive_path, 0o600)
        except OSError:
            pass
        # Archive snapshot viec xong/huy qua 30 ngay (ban sao).
        archived_tasks = 0
        task_archive_path = self.archive_dir / (
            "tasks-%s.jsonl" % stamp_tag)
        with open(task_archive_path, "a",
                  encoding="utf-8") as handle:
            for task in tasks.values():
                if task.get("status") not in TERMINAL_STATUSES:
                    continue
                updated = parse_iso_timestamp(task.get("updated_at"))
                if updated is not None and updated < cutoff:
                    handle.write(json.dumps(
                        task, ensure_ascii=False) + "\n")
                    archived_tasks += 1
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(task_archive_path, 0o600)
        except OSError:
            pass
        # Ghi lai events con lai (tmp+rename) + floor_seq.
        tmp_path = self.events_path.with_suffix(".jsonl.tmp")
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     0o600)
        try:
            for row in keep:
                os.write(fd, (json.dumps(row, ensure_ascii=False)
                              + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_path, self.events_path)
        try:
            self.event_index_path.unlink()
        except OSError:
            pass
        new_floor = max((row["seq"] for row in cut), default=floor)
        self._write_seq_locked(seq, new_floor)
        # Don file (v0.2.5): tin bi prune -> file cua tin do bi
        # xoa (metadata trong ban ghi tin da archive van giu,
        # bytes khong archive). Chi xoa file KHONG con tin nao
        # giu lai tham chieu (cung file_id co the gan 2 tin).
        kept_refs = self._referenced_file_ids_locked(keep)
        cut_refs = self._referenced_file_ids_locked(cut)
        files_deleted = 0
        for file_id in sorted(cut_refs - kept_refs):
            if file_id in protected_files:
                continue
            existed = (self.file_bytes_path(file_id).exists()
                       or self._file_meta_path(file_id).exists())
            self._delete_file_pair_locked(file_id)
            if existed:
                files_deleted += 1
        return {"cut": len(cut), "kept": len(keep),
                "watermark": watermark,
                "archived_tasks": archived_tasks,
                "archive_file": archive_path.name,
                "files_deleted": files_deleted}

    # -- don dep tu dong (v0.5.0, T3f — SPEC TT19, DESIGN §3.8) --------
    def _merge_prune_results(self, pruned, files_pruned):
        """Gop thong ke 1 lan don ve dang ghi prune_state.json."""
        return {"files_deleted": pruned.get("files_deleted", 0)
                + files_pruned.get("deleted", 0),
                "bytes_freed": files_pruned.get("freed_bytes", 0),
                "tasks_archived": pruned.get("archived_tasks", 0),
                "events_pruned": pruned.get("cut", 0),
                "errors": []}

    def _write_prune_state_locked(self, result, trigger, now=None):
        """Ghi data/center/prune_state.json (tmp+rename, 600) — CHI
        goi khi da giu store.lock. Chi lan don moi ghi file nay;
        UI chi doc de hien "Lan don cuoi" (DESIGN §6)."""
        if now is None:
            now = datetime.now(timezone.utc)
        state = {"last_prune_at": now.isoformat(),
                 "last_prune_trigger": trigger,
                 "last_prune_result": result}
        _write_json_atomic(self.center_dir / "prune_state.json", state,
                           mode=0o600)
        return state

    def prune_all(self, max_age_days=None, trigger="manual", now=None,
                  cursors=None):
        """1 lan don day du (SPEC TT19): prune su kien + prune file
        trong 1 LAN GIU ``store.lock`` (su kien truoc, file sau — file
        cua tin vua bi prune duoc xoa trong cung lan don), ghi
        ``prune_state.json``.

        ``max_age_days`` None -> lay ``prune_retention_days`` tu
        center.json. ``trigger``: "schedule" | "near_full" | "manual".
        ``cursors``: dict {account_id: seq} tu
        ``load_center_cursors`` (watermark = min cursor — GC-F02);
        None -> khong co du kien, chi cat theo tuoi.
        Tra ve thong ke gop (khong gom watermark/archive_file)."""
        if now is None:
            now = datetime.now(timezone.utc)
        if max_age_days is None:
            max_age_days = load_center_config(
                self.root)["prune_retention_days"]
        if trigger not in PRUNE_TRIGGER_VALUES:
            raise ValueError("trigger don dep khong hop le: %s" % trigger)
        with self._locked():
            pruned = self._prune_locked(max_age_days=max_age_days,
                                        cursors=cursors, now=now)
            files_pruned = self._prune_files_locked(now=now)
            result = self._merge_prune_results(pruned, files_pruned)
            self._write_prune_state_locked(result, trigger, now=now)
            return {"trigger": trigger,
                    "events_pruned": result["events_pruned"],
                    "tasks_archived": result["tasks_archived"],
                    "files_deleted": result["files_deleted"],
                    "bytes_freed": result["bytes_freed"],
                    "errors": result["errors"]}

    def reset_messages_and_files(self, now=None):
        """Dat lai tin nhan + file ve trong (chu nhan yeu cau rieng).

        Luu tru toan bo su kien tin nhan vao ``archive/`` truoc khi
        cat khoi ``events.jsonl``; giu nguyen su kien viec, snapshot
        viec, tai khoan va ``center_seq`` (so thu tu khong lui, tin
        moi tiep tuc tu seq cu + 1 de con tro cac tai khoan khong bi
        stale). Xoa toan bo cap bytes+sidecar trong kho file. Tu
        choi khi con viec dang mo de khong lam mat ngu canh dang lam.
        Tra ve thong ke, khong chua noi dung tin/file.
        """
        if now is None:
            now = datetime.now(timezone.utc)
        with self._locked():
            tasks = self._read_tasks_locked()
            open_tasks = [tid for tid, task in tasks.items()
                          if task.get("status") not in TERMINAL_STATUSES]
            if open_tasks:
                raise CenterError(409, "open_tasks_exist")
            _t, _f, _l, story_count, candidate_count = \
                self._toa_soan_protected_locked()
            if story_count or candidate_count:
                raise CenterError(
                    409, "story_data_protected",
                    detail={"stories": story_count,
                            "candidates": candidate_count})
            events = self._read_events_locked()
            seq, _floor = self._read_seq_locked(events)
            messages = [row for row in events
                        if row.get("kind") == "message"]
            keep = [row for row in events
                    if row.get("kind") != "message"]
            archive_file = None
            if messages:
                stamp_tag = now.strftime("%Y%m%d-%H%M%S")
                self.archive_dir.mkdir(parents=True, exist_ok=True)
                try:
                    os.chmod(self.archive_dir, 0o700)
                except OSError:
                    pass
                archive_path = self.archive_dir / (
                    "messages-reset-%s.jsonl" % stamp_tag)
                with open(archive_path, "a", encoding="utf-8") as handle:
                    for row in messages:
                        handle.write(json.dumps(row, ensure_ascii=False)
                                     + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                try:
                    os.chmod(archive_path, 0o600)
                except OSError:
                    pass
                archive_file = archive_path.name
            tmp_path = self.events_path.with_suffix(".jsonl.tmp")
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                         0o600)
            try:
                for row in keep:
                    os.write(fd, (json.dumps(row, ensure_ascii=False)
                                  + "\n").encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp_path, self.events_path)
            try:
                self.event_index_path.unlink()
            except OSError:
                pass
            new_floor = keep[0]["seq"] if keep else seq
            self._write_seq_locked(seq, new_floor)
            files_deleted = 0
            bytes_freed = 0
            entries = []
            for directory in self._file_dirs():
                try:
                    entries.extend(directory.iterdir())
                except OSError:
                    continue
            file_ids = set()
            for entry in entries:
                name = entry.name
                if name.endswith(".meta.json"):
                    file_ids.add(name[:-len(".meta.json")])
                elif FILE_ID_RE.match(name):
                    file_ids.add(name)
            file_archive_dir = self.archive_dir / (
                "files-reset-%s" % now.strftime("%Y%m%d-%H%M%S"))
            for file_id in sorted(file_ids):
                if not FILE_ID_RE.match(file_id):
                    continue
                existed = (self.file_bytes_path(file_id).exists()
                           or self._file_meta_path(file_id).exists())
                if existed:
                    file_archive_dir.mkdir(parents=True, exist_ok=True)
                    for src in (self.file_bytes_path(file_id),
                                self._file_meta_path(file_id)):
                        if src.exists():
                            (file_archive_dir / src.name).write_bytes(
                                src.read_bytes())
                bytes_freed += self._delete_file_pair_locked(file_id)
                if existed:
                    files_deleted += 1
            _write_json_atomic(self.typing_path, {})
            return {"messages_archived": len(messages),
                    "events_kept": len(keep),
                    "files_deleted": files_deleted,
                    "bytes_freed": bytes_freed,
                    "latest_seq": seq,
                    "archive_file": archive_file}

    def archive_terminal_tasks(self, now=None):
        """Luu tru viec da dong khoi danh sach hien thi (01/12).

        Ghi toan bo ban ghi viec terminal vao
        ``archive/tasks-archived-<moc gio>.jsonl`` (fsync, 600),
        ghi su kien ``task_archived`` cho tung viec de cac tai
        khoan dong bo xoa ban sao, roi bo viec khoi snapshot
        ``tasks_state.json``. Viec dang mo khong bi cham. Seq
        khong lui. Tra ve thong ke, khong chua noi dung viec.
        """
        if now is None:
            now = datetime.now(timezone.utc)
        with self._locked():
            tasks = self._read_tasks_locked()
            protected_tasks, _f, _l, _s, _c = \
                self._toa_soan_protected_locked()
            terminal = {
                tid: task for tid, task in tasks.items()
                if task.get("status") in TERMINAL_STATUSES
                and task.get("status") != "da-xoa"
                and tid not in protected_tasks}
            kept_story = sum(
                1 for tid, task in tasks.items()
                if task.get("status") in TERMINAL_STATUSES
                and tid in protected_tasks)
            if not terminal:
                return {"tasks_archived": 0, "tasks_remaining": len(tasks),
                        "archive_file": None,
                        "tasks_kept_story": kept_story}
            stamp_tag = now.strftime("%Y%m%d-%H%M%S")
            self.archive_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.archive_dir, 0o700)
            except OSError:
                pass
            archive_path = self.archive_dir / (
                "tasks-archived-%s.jsonl" % stamp_tag)
            with open(archive_path, "a", encoding="utf-8") as handle:
                for task_id in sorted(terminal):
                    handle.write(json.dumps(
                        terminal[task_id], ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(archive_path, 0o600)
            except OSError:
                pass
            events = self._read_events_locked()
            seq, floor = self._read_seq_locked(events)
            archived_at = now.isoformat()
            for task_id in sorted(terminal):
                seq += 1
                event = {
                    "at": archived_at,
                    "kind": "task_archived",
                    "task_id": task_id,
                    "record": {
                        "task_id": task_id,
                        "archived_at": archived_at,
                        "previous_status": terminal[task_id].get("status"),
                    },
                }
                self._append_event_locked(events, seq, event)
                events.append(dict(event, seq=seq))
            remaining = {
                tid: task for tid, task in tasks.items()
                if tid not in terminal}
            self._write_tasks_locked(remaining)
            return {"tasks_archived": len(terminal),
                    "tasks_remaining": len(remaining),
                    "archive_file": archive_path.name,
                    "latest_seq": seq,
                    "tasks_kept_story": kept_story}

    def store_total_bytes(self):
        """Tong dung luong kho file (tinh nhanh, giu khoa) — dung cho
        trang Cai dat chung + kiem tra truoc khi tai len."""
        with self._locked():
            return self._store_total_bytes_locked()


def main(argv=None):
    """CLI don dep kho trung tam (v0.5.0, SPEC TT19):

        python3 -m pc.center.center_store --root ~/multibot prune
        python3 -m pc.center.center_store --root ~/multibot prune-files

    ``prune`` = 1 lan don day du (su kien + file, ghi
    prune_state.json, trigger "manual"); ``prune-files`` = chi don
    file (tuong thich nguoc, T3b). Chi in thong ke JSON. Khong
    secret, khong noi dung file.
    """
    import argparse

    parser = argparse.ArgumentParser(
        description="Kho trung tam — don dep (T3f).")
    parser.add_argument("--root", default=None,
                        help="thu muc goc multibot (mac dinh ~/multibot/)")
    parser.add_argument("command",
                        choices=["prune", "prune-files",
                                 "reset-messages-files",
                                 "archive-terminal-tasks"],
                        help="lenh don dep")
    parser.add_argument("--confirm-reset", action="store_true",
                        help="xac nhan dat lai tin nhan + file ve trong")
    parser.add_argument("--cursors-file", default=None,
                        help="file trang thai fetch de lay cursor cac tai "
                        "khoan (mac dinh <root>/gateway-fetch-state.json); "
                        "file khong co thi chi cat theo tuoi, canh bao ra "
                        "stderr (GC-F02)")
    args = parser.parse_args(argv)
    root = Path(str(args.root or Path.home() / "multibot")).expanduser()
    store = CenterStore(root)
    if args.command == "prune":
        cursors = None
        state_path = Path(args.cursors_file).expanduser() \
            if args.cursors_file else root / "gateway-fetch-state.json"
        if not state_path.exists():
            sys.stderr.write(
                "canh bao: khong co file cursor %s — chi cat theo tuoi\n"
                % state_path)
        else:
            cursors = load_center_cursors(root, state_path=state_path)
        stats = store.prune_all(trigger="manual", cursors=cursors)
        print(json.dumps(stats, ensure_ascii=False))
        return 0
    if args.command == "prune-files":
        stats = store.prune_files()
        print(json.dumps(stats, ensure_ascii=False))
        return 0
    if args.command == "reset-messages-files":
        if not args.confirm_reset:
            sys.stderr.write(
                "tu choi: reset-messages-files can --confirm-reset\\n")
            return 2
        try:
            stats = store.reset_messages_and_files()
        except CenterError as exc:
            sys.stderr.write("tu choi: %s\\n" % exc.error)
            return 1
        print(json.dumps(stats, ensure_ascii=False))
        return 0
    if args.command == "archive-terminal-tasks":
        if not args.confirm_reset:
            sys.stderr.write(
                "tu choi: archive-terminal-tasks can --confirm-reset\\n")
            return 2
        stats = store.archive_terminal_tasks()
        print(json.dumps(stats, ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
