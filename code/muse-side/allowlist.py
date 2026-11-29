"""Allowlist 3 lớp — DESIGN §8, SPEC F8.

Nguồn chân lý: file trên PC, fetcher đồng bộ về
``config/<bot_id>.json`` phía Muse (tmp+rename). Dispatcher chỉ đọc
bản phía Muse. Fail-closed: không có file (hoặc file hỏng) -> quyết
định ``blocked_no_allowlist``, không đánh thức worker.

Ba lớp theo đúng thứ tự: (1) chat -> (2) người gửi -> (3) lệnh/vai
trò. Ngoài 3 lớp, tin ``from_bot=true`` bị loại trước mọi lớp (người
gửi là bot khác). Tin bị loại ghi ledger ``ignored_*`` (hoặc
``blocked_no_allowlist``), không đánh thức.

Định dạng file: gateway ``/config`` trả ``{"allowlist": {...}}`` — các
trường allowlist nằm trong khóa ``allowlist``; module này cũng chấp
nhận file mà các trường nằm ngay ở cấp cao nhất (khoan dung khi đọc,
nghiêm khi kiểm tra).

Trường allowlist (DESIGN §8): ``bot_kind``, ``owner_sender_ids``,
``allowed_chats``, ``sender_roles`` (owner|member|blocked),
``default_sender_policy``, ``admin_commands_owner_only``,
``memory_tier_a_owner_only``, ``chat_control_commands_enabled``.

Quy ước khi trường vắng (ghi rõ để khỏi hiểu nhầm là fail-open mù):
- ``allowed_chats`` vắng -> không giới hạn theo chat (chỉ dựa vào lớp
  người gửi). ``allowed_chats`` là danh sách (kể cả rỗng) -> chat phải
  nằm trong danh sách (danh sách rỗng = không chat nào được phép).
- ``default_sender_policy`` vắng -> ``deny`` (fail-closed): người gửi
  lạ không có vai trò thì bị chặn, trừ chủ nhân trong
  ``owner_sender_ids`` (luôn qua lớp 2).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from muse_common import read_json
from shared import ids

# Lệnh quản trị: chỉ chủ nhân (F23: /status chỉ chủ nhân).
ADMIN_COMMANDS = ("/status",)

# Lệnh điều khiển chat: chỉ có hiệu lực khi
# chat_control_commands_enabled=true. Danh sách hẹp, ghi rõ ở đây
# (thiết kế không liệt kê tên lệnh điều khiển cụ thể).
CHAT_CONTROL_COMMANDS = ("/pause", "/resume")

# Lệnh hệ thống đã biết (F23). Lệnh lạ bắt đầu bằng "/" không nằm trong
# bảng này thì qua lớp 3 (để worker/dispatcher xử lý tiếp), không bị
# chặn ở allowlist.
SYSTEM_COMMANDS = ("/status", "/help", "/start", "/new")


@dataclass(frozen=True)
class Decision:
    """Quyết định allowlist: cho phép hay loại, kèm lý do."""

    allowed: bool
    reason: str  # "allowed" | "ignored_*" | "blocked_no_allowlist"
    stage: str  # chặng ledger tương ứng ("" khi allowed)
    detail: dict = None

    def __post_init__(self):
        if self.detail is None:
            object.__setattr__(self, "detail", {"reason": self.reason})


def _allowed():
    return Decision(allowed=True, reason="allowed", stage="")


def _denied(reason):
    return Decision(allowed=False, reason=reason, stage=reason)


def extract_command(record):
    """Trích lệnh hệ thống từ text/caption (F23: lệnh trong caption
    parse như trong text). Trả về tên lệnh thường (vd "/status") hoặc
    None. Lệnh là token đầu tiên bắt đầu bằng "/"; chấp nhận dạng
    "/status@TenBot" (cắt phần @...)."""
    if not isinstance(record, dict):
        return None
    for field in ("text", "caption"):
        value = record.get(field)
        if not isinstance(value, str):
            continue
        stripped = value.strip()
        if not stripped.startswith("/"):
            continue
        token = stripped.split(None, 1)[0]
        name = token.split("@", 1)[0].strip().lower()
        if name.startswith("/") and len(name) > 1:
            return name
        return None
    return None


def _allowlist_section(config_data):
    """Lấy phần allowlist từ file config: ưu tiên khóa "allowlist",
    nếu không có thì dùng toàn bộ file."""
    if not isinstance(config_data, dict):
        return None
    nested = config_data.get("allowlist")
    if isinstance(nested, dict):
        return nested
    return config_data


def load_allowlist(root, bot_id):
    """Đọc file allowlist đã đồng bộ của bot. Trả về dict phần
    allowlist, hoặc None khi thiếu file/hỏng (fail-closed)."""
    ids.validate_bot_id(bot_id)
    path = Path(root) / "config" / ("%s.json" % bot_id)
    data = read_json(path)
    if data is None:
        return None
    return _allowlist_section(data)


def load_config(root, bot_id):
    """Đọc toàn bộ file config đã đồng bộ (kể cả platform, bot_kind).
    Trả về dict hoặc None."""
    ids.validate_bot_id(bot_id)
    path = Path(root) / "config" / ("%s.json" % bot_id)
    data = read_json(path)
    return data if isinstance(data, dict) else None


def _as_str_set(values):
    out = set()
    if isinstance(values, (list, tuple)):
        for item in values:
            if isinstance(item, dict):
                item = item.get("chat_id", item.get("id"))
            if item is not None:
                out.add(str(item))
    return out


def is_owner(allowlist_data, sender_id):
    """True khi sender_id nằm trong owner_sender_ids."""
    if not isinstance(allowlist_data, dict):
        return False
    owners = _as_str_set(allowlist_data.get("owner_sender_ids"))
    return str(sender_id) in owners


def _sender_role(allowlist_data, sender_id):
    """Vai trò của người gửi: owner > sender_roles > default."""
    sender = str(sender_id)
    if is_owner(allowlist_data, sender):
        return "owner"
    roles = allowlist_data.get("sender_roles")
    if isinstance(roles, dict):
        role = roles.get(sender)
        if isinstance(role, str):
            return role.strip().lower()
    return None


def check(record, allowlist_data):
    """Kiểm tra 1 bản ghi chuẩn v1 theo 3 lớp. ``allowlist_data`` là
    dict phần allowlist (xem :func:`load_allowlist`); None nghĩa là
    không có file -> ``blocked_no_allowlist``.

    Trả về :class:`Decision`. Không bao giờ raise vì thiếu trường —
    thiếu trường thì fail-closed ở đúng lớp đó.
    """
    if allowlist_data is None:
        return _denied("blocked_no_allowlist")
    if not isinstance(record, dict):
        return _denied("ignored_invalid_record")

    # Loại trước 3 lớp: tin từ bot khác.
    if record.get("from_bot") is True:
        return _denied("ignored_from_bot")

    chat_id = record.get("chat_id")
    sender_id = record.get("sender_id")

    # Lớp 1: chat.
    allowed_chats = allowlist_data.get("allowed_chats")
    if isinstance(allowed_chats, (list, tuple)):
        if chat_id is None or str(chat_id) not in _as_str_set(allowed_chats):
            return _denied("ignored_chat")

    # Lớp 2: người gửi.
    role = _sender_role(allowlist_data, sender_id)
    if role == "blocked":
        return _denied("ignored_sender_blocked")
    if role in ("owner", "member"):
        pass
    else:
        policy = allowlist_data.get("default_sender_policy")
        policy = policy.strip().lower() if isinstance(policy, str) else "deny"
        if policy not in ("allow", "deny", "block"):
            policy = "deny"
        if policy != "allow":
            return _denied("ignored_sender")

    # Lớp 3: lệnh/vai trò.
    command = extract_command(record)
    if command is not None:
        if (
            command in ADMIN_COMMANDS
            and allowlist_data.get("admin_commands_owner_only", True) is True
            and role != "owner"
        ):
            return _denied("ignored_command_not_owner")
        if command in CHAT_CONTROL_COMMANDS and (
            allowlist_data.get("chat_control_commands_enabled", False)
            is not True
        ):
            return _denied("ignored_command_disabled")
    return _allowed()


def check_record(root, bot_id, record):
    """Tiện ích: nạp allowlist của bot rồi kiểm tra bản ghi."""
    return check(record, load_allowlist(root, bot_id))
