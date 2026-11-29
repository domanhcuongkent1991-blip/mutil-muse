#!/usr/bin/env python3
"""Khoa chung cho file trang thai chat trung tam (v0.6.0, sua sau
audit AUDIT-V060 NS-L1).

Hai duong ghi cung file ``center_chat_state/<account_id>.json`` —
``center_discussion.refresh_discussion_rounds`` (khoa
``discussion_rounds``) va ``center_chat_brief.mark_chat_replied``
(khoa ``rooms`` / moc ``replied_up_to_seq``) — truoc day cung
doc-sua-ghi khong khoa nen co the ghi de mat du lieu cua nhau.
Ca hai duong nay nay giu chung 1 lock file
``center_chat_state/<account_id>.lock`` trong suot chu trinh
doc-sua-ghi cua minh.

Mau khoa theo dung ``CenterStore._locked`` trong
``pc/center/center_store.py``: ``os.open`` (tao neu chua co,
quyen 0600) + ``fcntl.flock`` ``LOCK_EX`` + mo khoa + dong fd o
``finally``. Stdlib-only, khong goi mang, khong in secret.
"""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from shared import ids

CHAT_STATE_DIRNAME = "center_chat_state"


def chat_state_lock_path(root, account_id):
    """Duong dan lock file cua 1 tai khoan."""
    ids.validate_bot_id(account_id)
    return Path(root) / CHAT_STATE_DIRNAME / ("%s.lock" % account_id)


@contextmanager
def chat_state_lock(root, account_id):
    """Khoa doc quyen (flock) cho file trang thai chat cua 1 tai
    khoan. Giu trong suot chu trinh doc-sua-ghi; khong long nhau
    (khong goi ham nao ben trong cung giu khoa nay)."""
    root = Path(root)
    state_dir = root / CHAT_STATE_DIRNAME
    state_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(state_dir, 0o700)
    except OSError:
        pass
    lock_path = chat_state_lock_path(root, account_id)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
