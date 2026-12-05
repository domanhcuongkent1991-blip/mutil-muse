#!/usr/bin/env python3
"""Nhip tim van hanh ben phia Muse (05/12/2026, de xuat sau su co
04/12/2026 duoc chu nhan duyet).

Muc dich: sau khi may ao bi thay/khoi dong lai, van doc duoc cac moc
van hanh cuoi cung truoc khi may dung, de tach duoc khoang cham thanh
tung chang (may len -> plan_done dau -> poll dau) thay vi chi biet
"he ngung lang" nhu su co 14:52-21:35 ngay 04/12/2026.

Trang thai ben tai ``<root>/center_heartbeat/<account_id>.json``:

- ``boot_id``: ma lan khoi dong hien tai (tu
  ``/proc/sys/kernel/random/boot_id`` neu doc duoc).
- ``boot_first_seen_at``: epoch dau tien thay boot_id nay.
- ``last_plan_done_at`` / ``first_plan_done_at``: epoch chu ky lap
  ke hoach cuoi / dau tien trong boot hien tai.
- ``last_poll_ok_at`` / ``first_poll_ok_at``: epoch keo tin thanh
  cong cuoi / dau tien trong boot hien tai.
- ``previous_boot_last_plan_done_at``: moc plan_done cuoi cua boot
  truoc, de tinh khoang trong khi may dung.
- ``updated_at``: epoch lan ghi cuoi.

Ky luat ghi (python_race_discipline): mot file khoa flock rieng
``<account_id>.lock`` bao tron chu trinh doc-sua-ghi; ghi
tmp+rename cung thu muc kem fsync, quyen 600. Khong ghi noi dung
tin/viec, khong secret — chi moc thoi gian va ma boot.
"""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

import muse_common  # noqa: F401  (dua repo root len sys.path)
from muse_common import atomic_write_json, ensure_dir, now_epoch, read_json
from shared import ids

HEARTBEAT_DIRNAME = "center_heartbeat"
# Nguong canh bao nhip tim qua cu: chu ky lap ke hoach chay moi vai
# giay khi he song, nen 10 phut khong co plan_done la bat thuong.
STALE_AFTER_SECONDS = 600


def heartbeat_path(root, account_id):
    ids.validate_bot_id(account_id)
    return Path(root) / HEARTBEAT_DIRNAME / ("%s.json" % account_id)


def _lock_path(root, account_id):
    ids.validate_bot_id(account_id)
    return Path(root) / HEARTBEAT_DIRNAME / ("%s.lock" % account_id)


@contextmanager
def _heartbeat_lock(root, account_id):
    directory = ensure_dir(Path(root) / HEARTBEAT_DIRNAME)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    fd = os.open(_lock_path(root, account_id),
                 os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _empty_state(account_id):
    return {
        "account_id": account_id,
        "boot_id": None,
        "boot_first_seen_at": None,
        "first_plan_done_at": None,
        "last_plan_done_at": None,
        "first_poll_ok_at": None,
        "last_poll_ok_at": None,
        "previous_boot_last_plan_done_at": None,
        "updated_at": None,
    }


def _load_locked(root, account_id):
    data = read_json(heartbeat_path(root, account_id))
    state = _empty_state(account_id)
    if isinstance(data, dict):
        for key in state:
            if key in data:
                state[key] = data[key]
    state["account_id"] = account_id
    return state


def _save_locked(root, account_id, state, now):
    state["updated_at"] = now
    atomic_write_json(heartbeat_path(root, account_id), state)
    return state


def _apply_boot_locked(state, boot_id, now):
    """Cap nhat boot trong trang thai da giu khoa. Tra ve dict mo ta
    chuyen boot (``changed``, ``gap_seconds``) hoac None neu boot
    khong doi/khong doc duoc."""
    if not boot_id:
        return None
    if state.get("boot_id") == boot_id:
        return None
    previous_last = state.get("last_plan_done_at")
    gap = None
    if isinstance(previous_last, (int, float)) and previous_last > 0:
        gap = max(0.0, float(now) - float(previous_last))
    state["previous_boot_last_plan_done_at"] = previous_last
    state["boot_id"] = boot_id
    state["boot_first_seen_at"] = now
    state["first_plan_done_at"] = None
    state["first_poll_ok_at"] = None
    return {"changed": True, "gap_seconds": gap,
            "previous_boot_last_plan_done_at": previous_last}


def record_boot(root, account_id, boot_id, now=None):
    """Ghi nhan boot hien tai. Boot doi thi luu moc plan_done cuoi
    cua boot truoc va tra ve khoang trong (giay) de caller canh bao
    neu can. Tra ve dict chuyen boot hoac None."""
    now = now_epoch() if now is None else now
    with _heartbeat_lock(root, account_id):
        state = _load_locked(root, account_id)
        transition = _apply_boot_locked(state, boot_id, now)
        _save_locked(root, account_id, state, now)
        return transition


def record_plan_done(root, account_id, now=None, boot_id=None):
    """Ghi moc chu ky lap ke hoach vua xong. Tra ve trang thai sau
    ghi (kem ``boot_transition`` neu boot vua doi)."""
    now = now_epoch() if now is None else now
    with _heartbeat_lock(root, account_id):
        state = _load_locked(root, account_id)
        transition = _apply_boot_locked(state, boot_id, now)
        if state.get("first_plan_done_at") is None:
            state["first_plan_done_at"] = now
        state["last_plan_done_at"] = now
        _save_locked(root, account_id, state, now)
        result = dict(state)
        result["boot_transition"] = transition
        return result


def record_poll_ok(root, account_id, now=None, boot_id=None):
    """Ghi moc keo tin (poll) thanh cong. Tra ve trang thai sau ghi."""
    now = now_epoch() if now is None else now
    with _heartbeat_lock(root, account_id):
        state = _load_locked(root, account_id)
        transition = _apply_boot_locked(state, boot_id, now)
        if state.get("first_poll_ok_at") is None:
            state["first_poll_ok_at"] = now
        state["last_poll_ok_at"] = now
        _save_locked(root, account_id, state, now)
        result = dict(state)
        result["boot_transition"] = transition
        return result


def read_heartbeat(root, account_id):
    """Doc trang thai nhip tim (khong khoa: chiu duoc du lieu cuoi
    file hoi cu). Chua co file thi tra ve trang thai rong."""
    data = read_json(heartbeat_path(root, account_id))
    state = _empty_state(account_id)
    if isinstance(data, dict):
        for key in state:
            if key in data:
                state[key] = data[key]
    state["account_id"] = account_id
    return state


def boot_durations(state):
    """Do cac chang sau khi may len tu trang thai nhip tim:
    boot_first_seen -> plan_done dau, boot_first_seen -> poll dau.
    Thieu moc thi gia tri tuong ung la None."""
    boot_at = state.get("boot_first_seen_at")
    out = {"boot_to_first_plan_done_seconds": None,
           "boot_to_first_poll_ok_seconds": None}
    if isinstance(boot_at, (int, float)):
        first_plan = state.get("first_plan_done_at")
        if isinstance(first_plan, (int, float)):
            out["boot_to_first_plan_done_seconds"] = max(
                0.0, float(first_plan) - float(boot_at))
        first_poll = state.get("first_poll_ok_at")
        if isinstance(first_poll, (int, float)):
            out["boot_to_first_poll_ok_seconds"] = max(
                0.0, float(first_poll) - float(boot_at))
    return out


def stale_check(root, account_id, now=None,
                stale_after=STALE_AFTER_SECONDS):
    """Kiem tra nhip tim co qua cu khong. Tra ve None khi con tuoi
    hoac chua co moc plan_done nao (chua du bang chung de canh bao);
    tra ve dict {age_seconds, last_plan_done_at, boot_id} khi
    plan_done cuoi cu hon nguong."""
    now = now_epoch() if now is None else now
    state = read_heartbeat(root, account_id)
    last = state.get("last_plan_done_at")
    if not isinstance(last, (int, float)) or last <= 0:
        return None
    age = float(now) - float(last)
    if age <= stale_after:
        return None
    return {"age_seconds": age, "last_plan_done_at": last,
            "boot_id": state.get("boot_id"),
            "last_poll_ok_at": state.get("last_poll_ok_at")}
