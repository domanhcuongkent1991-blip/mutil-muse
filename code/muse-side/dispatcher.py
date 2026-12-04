"""Dispatcher phía Muse — SPEC F7/F8/F23, ``01`` §4/§8/§9, N5.

Chạy 1 chu kỳ (token-free, 10s): đọc file queue từng bot -> kiểm tra
cờ tạm dừng -> allowlist -> gom lane ``(bot_id, chat_id)`` FIFO ->
claim tin cũ nhất chưa claim -> kiểm tra giới hạn mềm D2 + worker cap
-> gọi worker -> ghi ledger. Thêm: re-wake theo chặng + cầu dao, thư
độc, boot-scan, đóng delegated, chạy retry delivery, lệnh hệ thống
F23 (token-free).

Hàm chạy 1 chu kỳ nhận thư mục gốc + các hàm tiêm vào (``deps``) để
test được không cần hook thật::

    deps = {
      "worker_fn": fn(bot_id, lane_items, ctx),
      "sender": Sender (hoặc None),
      "worker_ctx_extra": {"load_prompts":..., "load_memory":...,
                           "respond":..., "delay_ack_text":...},
      "log_fn": ..., "alert_fn": ...,
      "running_counts_fn": fn() -> (total, {bot_id: count}),
      "soft_limit_fn": fn(bot_id) -> int|None,
      "boot_id_fn": fn() -> str|None,
      "worker_cap_total": 3, "worker_cap_per_bot": 2,
    }

Luật lệ (ghi rõ số nào là SUY LUẬN):

- Tạm dừng cũ quá 15 phút (SUY LUẬN) mà không fetch được mới -> coi
  như KHÔNG tạm dừng + ghi log cảnh báo (DESIGN §9).
- Worker cap: 3 toàn hệ, tối đa 2/bot (SUY LUẬN — N5). Vượt thì
  backpressure: tin chờ, không bỏ.
- Cầu dao (G2, 21/11): tối đa 6 lần đánh thức lại/lane/30 phút -> lane
  ``parked`` + báo 1 lần. Đếm theo heartbeat (cũ quá 600 s mới đếm),
  không theo receipt; heartbeat mới thì reset đếm về 0. Lane đã park
  có đường mở lại: ``unpark_lane`` (tay qua ``multibot_lane.py unpark``,
  tự gỡ khi lane cạn hoặc khi việc delegated đóng xong).
- Thư độc: 1 id thất bại giống nhau >=3 lần -> park riêng id (ngoại
  lệ FIFO duy nhất, ghi rõ vào ledger).
- Boot-scan: marker boot mới -> claim heartbeat cũ >15 phút thành
  ``unknown``, không chạy lại mù.
- Delegated quá 24h (SUY LUẬN) không kết quả -> ``unknown`` + báo.
  `unknown_reported` chỉ chống báo lặp — kết quả tới muộn vẫn được
  gửi + đóng (G5, 21/11); boot-scan chỉ đánh dấu hồ sơ quá 24 giờ.
- D2: vượt ngưỡng mềm -> giữ tin, báo 1 lần/ngày, không đánh thức.
- Migrate Telegram (``03`` §5): bản ghi ``kind="migrate"`` xử lý
  riêng trước khi gom lane — đổi khóa journal + thêm chat mới vào
  bản sao allowlist + ghi ledger; bản sao allowlist sẽ bị fetcher
  ghi đè nếu phía PC chưa cập nhật nên luôn báo để người vận hành
  cập nhật allowlist gốc trên PC.
- Mở lại lane Telegram: lane bị chặn gửi (403) được mở lại khi có
  tin hợp lệ (qua allowlist) mới từ chat đó.
"""

from __future__ import annotations

import os
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import accounting
import allowlist
import claims
import delivery
import journal
import ledger
from muse_common import (
    append_jsonl,
    atomic_write_json,
    ensure_dir,
    iso_to_epoch,
    now_epoch,
    now_iso,
    read_json,
)
from shared import ids

# --- Hằng số (ghi rõ nguồn) ---
PAUSED_STALE_SECONDS = 900  # 15 phút, SUY LUẬN (DESIGN §9)
RECEIPT_STALL_SECONDS = 300  # >5 phút chưa receipt -> re-wake (01 §4)
HEARTBEAT_STALE_SECONDS = 600  # heartbeat cũ quá 10 phút mới tính kẹt (G2, 21/11: = 2 nhịp heartbeat ~5 phút/nhịp, nhỏ hơn lease 900 s)
CIRCUIT_MAX_REWAKES = 6  # tối đa 6 lần/lane/30 phút (01 §4)
CIRCUIT_WINDOW_SECONDS = 30 * 60
POISON_MAX_FAILURES = 3  # thư độc: >=3 lần (01 §4)
DELEGATED_MAX_AGE_SECONDS = 24 * 3600  # SUY LUẬN (01 §4)
STALE_AGE_SECONDS = 30 * 60  # D1: tin tồn >30 phút
WORKER_CAP_TOTAL = 3  # SUY LUẬN (N5)
WORKER_CAP_PER_BOT = 2  # SUY LUẬN (N5)

SYSTEM_COMMANDS = ("/status", "/help", "/start", "/new")

DEFAULT_COMMAND_REPLIES = {
    "/help": (
        "Tôi là trợ lý trong nhóm/chat này. Bạn có thể hỏi tôi bất cứ "
        "điều gì — tôi sẽ trả lời trong khả năng của mình. Lệnh: "
        "/new (bắt đầu đoạn mới), /status (chỉ chủ nhân)."
    ),
    "/start": (
        "Xin chào! Tôi đã sẵn sàng. Bạn cứ nhắn như bình thường, "
        "tôi sẽ trả lời. Gõ /help để xem tôi làm được gì."
    ),
    "/new": "Đã bắt đầu đoạn trò chuyện mới.",
}


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, bot_id, detail):
    print("ALERT kind=%s bot=%s detail=%s" % (kind, bot_id, detail), flush=True)


def _state_dir(root, name):
    return ensure_dir(Path(root) / "dispatcher-state" / name)


def _lane_label(bot_id, chat_id):
    return ids.sanitize_filename("%s__%s" % (bot_id, chat_id))


def _read_boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id", "r", encoding="utf-8") as handle:
            value = handle.read().strip()
            return value or None
    except OSError:
        return None


# --- Đọc queue ---

def _discover_bots(root):
    bots = set()
    queues_dir = Path(root) / "queues"
    if queues_dir.is_dir():
        for child in queues_dir.iterdir():
            if child.is_dir():
                try:
                    bots.add(ids.validate_bot_id(child.name))
                except ValueError:
                    continue
    delivery_dir = Path(root) / "delivery"
    if delivery_dir.is_dir():
        for child in delivery_dir.iterdir():
            if child.is_dir():
                try:
                    bots.add(ids.validate_bot_id(child.name))
                except ValueError:
                    continue
    return sorted(bots)


def _read_queue_files(root, bot_id, log_fn):
    """Đọc mọi file queue của bot, sắp xếp theo seq tăng dần."""
    directory = Path(root) / "queues" / bot_id
    items = []
    if not directory.is_dir():
        return items
    for path in sorted(directory.glob("*.json")):
        data = read_json(path)
        if not isinstance(data, dict):
            log_fn("dispatcher bot=%s: bo file queue hong %s" % (bot_id, path.name))
            continue
        record = data.get("record")
        if not isinstance(record, dict):
            log_fn("dispatcher bot=%s: bo file thieu record %s" % (bot_id, path.name))
            continue
        event_id = data.get("event_id") or record.get("event_id")
        if not event_id:
            continue
        seq = data.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            seq = 0
        items.append(
            {
                "path": path,
                "seq": seq,
                "event_id": str(event_id),
                "event_key": ids.event_key(bot_id, str(event_id)),
                "received_at": data.get("received_at") or record.get("received_at"),
                "record": record,
                "bot_id": bot_id,
                "platform": data.get("platform") or record.get("platform"),
            }
        )
    items.sort(key=lambda it: (it["seq"], it["event_key"]))
    return items


def _item_age_seconds(item, now):
    epoch = iso_to_epoch(item.get("received_at")) if item.get("received_at") else None
    if epoch is None:
        return 0
    return max(0.0, now - epoch)


# --- Tạm dừng ---

def _is_paused(root, bot_id, now, log_fn):
    """True khi bot đang tạm dừng theo cờ mới nhất. Cờ cũ quá 15 phút
    -> coi như KHÔNG tạm dừng + cảnh báo (DESIGN §9)."""
    data = read_json(Path(root) / "paused_state" / ("%s.json" % bot_id))
    if not isinstance(data, dict) or not data.get("paused"):
        return False
    fetched_at = iso_to_epoch(data.get("fetched_at")) if data.get("fetched_at") else None
    if fetched_at is None or (now - fetched_at) > PAUSED_STALE_SECONDS:
        log_fn(
            "dispatcher bot=%s: co tam dung cu qua 15 phut, coi nhu "
            "KHONG tam dung (uu tien tra loi)" % bot_id
        )
        return False
    return True


# --- Cầu dao / thư độc / parked ---

def _rewake_counter_path(root, lane_label):
    return _state_dir(root, "rewakes") / ("%s.json" % lane_label)


def _bump_rewake(root, lane_label, now):
    """Tăng đếm re-wake của lane trong cửa sổ 30 phút. Trả về số đếm
    hiện tại (sau khi tăng)."""
    path = _rewake_counter_path(root, lane_label)
    data = read_json(path)
    if isinstance(data, dict) and (now - float(data.get("window_start", 0))) < CIRCUIT_WINDOW_SECONDS:
        count = int(data.get("count") or 0) + 1
        window_start = data.get("window_start")
    else:
        count = 1
        window_start = now
    atomic_write_json(path, {"window_start": window_start, "count": count})
    return count


def _reset_rewake(root, lane_label):
    """Xóa file đếm re-wake của lane (G2, 21/11 — D-G2-4: heartbeat mới
    thì đếm lại từ 0). Trả True nếu vừa xóa file."""
    path = _rewake_counter_path(root, lane_label)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


def _park_lane(root, bot_id, lane_label, reason, now, log_fn, alert_fn,
               count=None):
    path = _state_dir(root, "parked_lanes") / ("%s.json" % lane_label)
    if path.exists():
        return False  # đã park rồi, không báo lại
    record = {"lane": lane_label, "reason": reason, "at": now_iso()}
    if count is not None:
        record["count"] = count  # số đếm lúc park, để chẩn đoán (G2, 21/11)
    atomic_write_json(path, record)
    alert_fn("lane_parked", bot_id, {"lane": lane_label, "reason": reason})
    log_fn("dispatcher: lane %s parked (%s)" % (lane_label, reason))
    return True


def _is_lane_parked(root, lane_label):
    return (_state_dir(root, "parked_lanes") / ("%s.json" % lane_label)).exists()


def _lane_is_drained(root, bot_id, lane_items, allow):
    """True khi MỌI item trong lane THÔ đều đã rơi vào 1 trong 4 bộ lọc
    của đoạn tính `pending`: terminal, held, id-parked, allowlist chặn
    (G2, 21/11 — D-G2-6(i)). Kiểm tra trên `lane_items` thô vì `pending`
    chưa tồn tại ở nhánh park. Lưu ý: `unknown` là HELD, không phải
    terminal. Lane rỗng thì không tính là cạn. Ngoại lệ (F1, đợt 1):
    item có chặng mới nhất là `parked` vì cầu dao
    (detail.reason == "circuit_breaker") thì KHÔNG tính là cạn — lane
    đó đang bị park vì kẹt, phải giữ park; `parked` vì thư độc
    (reason == "poison_id") vẫn tính là cạn như cũ."""
    if not lane_items:
        return False
    for item in lane_items:
        event_key = item["event_key"]
        if ledger.is_terminal(root, bot_id, event_key):
            # Flap park (F1, đợt 1): `parked` là terminal nên lane 1
            # event bị cầu dao park sẽ tự gỡ ở chu kỳ sau rồi park lại.
            # Chỉ chặng `parked` vì cầu dao mới giữ lane chưa cạn.
            entries = ledger.entries_for(root, bot_id, event_key)
            latest = entries[-1] if entries else None
            if (
                latest is not None
                and latest.get("stage") == "parked"
                and (latest.get("detail") or {}).get("reason")
                == "circuit_breaker"
            ):
                return False
            continue
        if ledger.is_held(root, bot_id, event_key):
            continue
        if _is_id_parked(root, event_key):
            continue
        if not allowlist.check(item["record"], allow).allowed:
            continue
        return False
    return True


def unpark_lane(root, lane_label, reason, log_fn, alert_fn):
    """Gỡ park 1 lane (G2, 21/11 — D-G2-6): xóa file park, reset đếm
    re-wake, ghi ledger `lane_unparked` (nếu quét được event đầu lane
    mà unpark thực sự mở lại — xem ghi chú dưới) + alert
    `lane_unparked` {lane, reason}. Trả True nếu vừa gỡ; không có file
    park thì trả False, không báo lỗi. Mọi lần unpark (tay hay tự
    động) đều qua hàm này nên đều có alert, không có đường gỡ lén;
    ledger `lane_unparked` chỉ ghi khi quét được event đầu lane mà
    unpark thực sự mở lại (xem ghi chú dưới).

    Ghi chú (lệch chữ thiết kế, có lý do): thiết kế ghi "lấy event
    đầu lane (seq nhỏ nhất)" để ghi ledger. Làm đúng chữ đó sẽ gắn
    `lane_unparked` cả vào event đã `done` (vd vừa đóng delegated
    xong) — chặng mới nhất của event đó thành `lane_unparked` (không
    phải terminal) nên chu kỳ sau dispatcher xử lý lại event đã xong,
    gây trả lời trùng. Vì vậy chỉ gắn vào event đầu tiên (theo seq)
    mà unpark thực sự mở lại: bỏ qua event đã xong
    (`done`/`blocked_no_allowlist`/`ignored_*`) hoặc đang giữ
    (`unknown`/`delegated`); event `parked` thì gắn được (đó chính là
    event kẹt cần mở lại). Không còn event nào để gắn thì chỉ alert,
    không ghi ledger.
    """
    path = _state_dir(root, "parked_lanes") / ("%s.json" % lane_label)
    if not path.exists():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    _reset_rewake(root, lane_label)
    bot_id = None
    first_event_key = None
    if "__" in lane_label:
        candidate = lane_label.split("__", 1)[0]
        try:
            bot_id = ids.validate_bot_id(candidate)
        except ValueError:
            bot_id = None
    if bot_id is not None:
        chat_id = lane_label.split("__", 1)[1]
        for item in _read_queue_files(root, bot_id, lambda m: None):
            if str(item["record"].get("chat_id")) != chat_id:
                continue
            stage = ledger.latest_stage(root, bot_id, item["event_key"])
            if stage in ("done", "blocked_no_allowlist"):
                continue
            if stage is not None and stage.startswith("ignored_"):
                continue
            if stage in ledger.HELD_STAGES:
                continue
            first_event_key = item["event_key"]
            break
    if bot_id is not None and first_event_key is not None:
        ledger.record(
            root, bot_id, first_event_key, "lane_unparked",
            detail={"lane": lane_label, "reason": reason},
        )
    alert_fn("lane_unparked", bot_id or "all",
             {"lane": lane_label, "reason": reason})
    log_fn("dispatcher: lane %s unparked (%s)" % (lane_label, reason))
    return True


def _park_id(root, bot_id, event_key, reason, log_fn, alert_fn):
    """Park riêng 1 id (thư độc) — ngoại lệ FIFO duy nhất."""
    path = _state_dir(root, "parked") / ("%s.json" % ids.sanitize_filename(event_key))
    if path.exists():
        return False
    atomic_write_json(path, {"event_key": event_key, "reason": reason, "at": now_iso()})
    ledger.record(root, bot_id, event_key, "parked", detail={"reason": reason})
    alert_fn("poison_id_parked", bot_id, {"event_key": event_key, "reason": reason})
    log_fn("dispatcher: id %s parked (%s)" % (event_key, reason))
    return True


def _is_id_parked(root, event_key):
    return (_state_dir(root, "parked") / ("%s.json" % ids.sanitize_filename(event_key))).exists()


def _fail_counts_path(root, bot_id):
    # Rieng/bot (sua vong 3): truoc day la 1 file chung
    # fail_counts.json — moi file trang thai deu phai mang bot_id.
    ids.validate_bot_id(bot_id)
    return ensure_dir(
        Path(root) / "dispatcher-state" / "fail_counts"
    ) / ("%s.json" % bot_id)


def _bump_failure(root, bot_id, event_key, now):
    path = _fail_counts_path(root, bot_id)
    data = read_json(path)
    if not isinstance(data, dict):
        data = {}
    entry = data.get(event_key)
    count = (int(entry.get("count") or 0) + 1) if isinstance(entry, dict) else 1
    data[event_key] = {"count": count, "last_at": now_iso()}
    atomic_write_json(path, data)
    return count


def _clear_failure(root, bot_id, event_key):
    path = _fail_counts_path(root, bot_id)
    data = read_json(path)
    if isinstance(data, dict) and event_key in data:
        del data[event_key]
        atomic_write_json(path, data)


# --- Boot-scan ---

def _bot_id_of_event_key(event_key):
    if "__" in event_key:
        candidate = event_key.split("__", 1)[0]
        try:
            return ids.validate_bot_id(candidate)
        except ValueError:
            return None
    return None


def _boot_scan(root, boot_id, now, log_fn, alert_fn):
    """Quét sau thay máy: claim hết hạn -> unknown (không chạy lại mù);
    delegated dở dang quá 24 giờ không kết quả -> unknown + báo
    (D-G5-3: hồ sơ trẻ hơn 24 giờ thì để yên cho _close_delegated)."""
    unknown_keys = []
    for info in claims.list_claims(root, now=now):
        if not info["expired"]:
            continue
        event_key = info["event_key"]
        holder = claims.holder_of(root, event_key) or {}
        bot_id = holder.get("bot_id") or _bot_id_of_event_key(event_key)
        if bot_id is None:
            continue
        # Việc delegated được theo dõi qua hồ sơ, không qua claim.
        if ledger.latest_stage(root, bot_id, event_key) == "delegated":
            claims.release(root, event_key)
            continue
        ledger.record(
            root, bot_id, event_key, "unknown",
            detail={"reason": "boot_scan_stale_claim"},
        )
        claims.release(root, event_key)
        unknown_keys.append(event_key)
    delegated_dir = Path(root) / "delegated"
    if delegated_dir.is_dir():
        for path in sorted(delegated_dir.glob("*.json")):
            profile = read_json(path)
            if not isinstance(profile, dict) or profile.get("unknown_reported"):
                continue
            result_path = profile.get("result_path")
            if result_path and Path(result_path).exists():
                continue
            # D-G5-3/D-G5-4: chỉ đánh dấu hồ sơ quá 24 giờ. Thiếu
            # created_at thì dùng mtime file làm tuổi dự phòng; không
            # đọc được mtime thì không đánh dấu (để _close_delegated
            # xử lý — hồ sơ không bị mất, chỉ chờ lâu hơn).
            created = None
            if profile.get("created_at"):
                created = iso_to_epoch(profile.get("created_at"))
            if created is None:
                try:
                    created = os.path.getmtime(path)
                except OSError:
                    created = None
            if created is None or (now - created) <= DELEGATED_MAX_AGE_SECONDS:
                continue
            bot_id = profile.get("bot_id")
            event_key = profile.get("event_key")
            if bot_id and event_key:
                ledger.record(
                    root, bot_id, event_key, "unknown",
                    detail={"reason": "boot_scan_delegated_no_result",
                            "task_id": profile.get("task_id")},
                )
                unknown_keys.append(event_key)
            profile["unknown_reported"] = True
            atomic_write_json(path, profile)
    if unknown_keys:
        alert_fn("boot_scan_unknown", "all", {"count": len(unknown_keys)})
        log_fn("dispatcher: boot-scan danh dau %d viec unknown" % len(unknown_keys))
    return unknown_keys


def _check_boot(root, deps, now, log_fn, alert_fn):
    boot_id_fn = deps.get("boot_id_fn") or _read_boot_id
    try:
        boot_id = boot_id_fn()
    except Exception:  # noqa: BLE001 - không đọc được boot_id thì bỏ qua boot-scan
        boot_id = None
    if not boot_id:
        return []
    marker_path = ensure_dir(Path(root) / "dispatcher-state") / "boot_marker.json"
    marker = read_json(marker_path)
    if isinstance(marker, dict) and marker.get("boot_id") == boot_id:
        return []
    is_first = not isinstance(marker, dict)
    atomic_write_json(marker_path, {"boot_id": boot_id, "seen_at": now_iso()})
    if is_first:
        return []
    log_fn("dispatcher: phat hien boot moi, chay boot-scan")
    return _boot_scan(root, boot_id, now, log_fn, alert_fn)


# --- Worker cap mặc định: đếm claim còn hạn ---

def _default_running_counts(root, now):
    total = 0
    per_bot = {}
    for info in claims.list_claims(root, now=now):
        if info["expired"]:
            continue
        holder = claims.holder_of(root, info["event_key"]) or {}
        bot_id = holder.get("bot_id") or _bot_id_of_event_key(info["event_key"])
        if bot_id is None:
            continue
        total += 1
        per_bot[bot_id] = per_bot.get(bot_id, 0) + 1
    return total, per_bot


# --- Lệnh hệ thống F23 ---

def _command_reply(config, command):
    """Text trả lời lệnh: ưu tiên bảng lệnh riêng của bot trong config
    (khóa system_commands), rồi mới dùng mặc định."""
    table = None
    if isinstance(config, dict):
        table = config.get("system_commands")
    if isinstance(table, dict):
        entry = table.get(command)
        if isinstance(entry, str) and entry:
            return entry
        if isinstance(entry, dict) and isinstance(entry.get("reply"), str):
            return entry["reply"]
    return DEFAULT_COMMAND_REPLIES.get(command)


def _handle_command(root, bot_id, item, command, allow, config, sender,
                    now, log_fn):
    """Xử lý 1 lệnh hệ thống (token-free). Trả về True nếu đã xử lý
    xong (done), False nếu hoãn lại chu kỳ sau."""
    event_key = item["event_key"]
    record = item["record"]
    chat_id = str(record.get("chat_id"))
    if command == "/status" and not allowlist.is_owner(allow, record.get("sender_id")):
        # Phòng thủ sâu: allowlist lớp 3 đã chặn, đây là lớp thứ hai.
        ledger.record(
            root, bot_id, event_key, "ignored_command_not_owner",
            detail={"command": command},
        )
        return True
    if sender is None:
        return False
    holder = "dispatcher:%d" % now
    if not claims.claim(root, bot_id, event_key, holder, now=now):
        return False
    ledger.record(root, bot_id, event_key, "claimed", detail={"command": command})
    try:
        if command == "/status":
            pending = len(_read_queue_files(root, bot_id, log_fn))
            paused = _is_paused(root, bot_id, now, log_fn)
            text = (
                "Trạng thái bot %s: đang chạy. Tạm dừng: %s. "
                "Tin trong hàng đợi: %d."
                % (bot_id, "có" if paused else "không", pending)
            )
        elif command == "/new":
            marker = {
                "at": now_iso(),
                "chat_id": chat_id,
                "event_key": event_key,
            }
            marker_path = ensure_dir(
                Path(root) / "session_markers" / bot_id
            ) / ("%s.jsonl" % ids.sanitize_filename(chat_id))
            append_jsonl(marker_path, marker)
            text = _command_reply(config, command)
        else:
            text = _command_reply(config, command)
        if text is None:
            text = DEFAULT_COMMAND_REPLIES.get(command, "")
        outcome = sender.send(
            {
                "bot_id": bot_id,
                "chat_id": chat_id,
                "kind": "text",
                "text": text,
                "event_key": event_key,
            }
        )
        delivery_ids = outcome.get("delivery_ids") or []
        if not delivery_ids:
            # Chưa vào sổ delivery (bị từ chối): hoãn lại, không done.
            claims.release(root, event_key)
            return False
        ledger.record(
            root, bot_id, event_key, "result_sent",
            detail={"delivery_id": delivery_ids[0], "command": command},
        )
        claims.ack(root, event_key)
        ledger.record(
            root, bot_id, event_key, "done",
            detail={"command": command},
        )
        return True
    except Exception as exc:  # noqa: BLE001 - lệnh lỗi thì bỏ giữ, thử lại sau
        log_fn(
            "dispatcher bot=%s: lenh %s loi class=%s"
            % (bot_id, command, type(exc).__name__)
        )
        claims.release(root, event_key)
        return False


# --- Đóng delegated ---

def _close_delegated(root, sender, now, log_fn, alert_fn):
    """Kiểm tra kết quả bàn giao mỗi chu kỳ. Trả về số việc đã đóng.

    Ngữ nghĩa (D-G5-1): `unknown` = "quá 24 giờ mà không có kết quả
    dùng được"; `unknown_reported` chỉ chống báo lặp, KHÔNG còn nghĩa
    "đã đóng, đừng đụng nữa" — hồ sơ đã báo unknown nhưng kết quả tới
    muộn vẫn được gửi + đóng (D-G5-2)."""
    if sender is None:
        return 0
    delegated_dir = Path(root) / "delegated"
    if not delegated_dir.is_dir():
        return 0
    closed = 0
    for path in sorted(delegated_dir.glob("*.json")):
        profile = read_json(path)
        if not isinstance(profile, dict):
            continue
        bot_id = profile.get("bot_id")
        task_id = profile.get("task_id")
        result_path = profile.get("result_path")
        if not bot_id or not task_id or not result_path:
            continue
        reported = bool(profile.get("unknown_reported"))
        # (1) Đọc kết quả TRƯỚC — cứu kết quả tới muộn bất kể `reported`.
        result = read_json(result_path)
        if isinstance(result, dict) and result.get("task_id", task_id) == task_id:
            text = result.get("text")
            event_keys = profile.get("event_keys") or [profile.get("event_key")]
            if isinstance(text, str) and text:
                outcome = sender.send(
                    {
                        "bot_id": bot_id,
                        "chat_id": str(profile.get("chat_id")),
                        "kind": result.get("kind", "text"),
                        "text": text,
                        "event_key": profile.get("event_key"),
                    }
                )
                delivery_ids = outcome.get("delivery_ids") or []
                for event_key in event_keys:
                    if not event_key:
                        continue
                    ledger.record(
                        root, bot_id, event_key, "result_sent",
                        detail={
                            "delivery_id": delivery_ids[0] if delivery_ids else None,
                            "task_id": task_id,
                        },
                    )
                    claims.ack(root, event_key)
                    ledger.record(
                        root, bot_id, event_key, "done",
                        detail={"task_id": task_id},
                    )
                try:
                    path.unlink()
                except OSError:
                    pass
                closed += 1
                # D-G2-6(ii): đóng xong việc delegated -> gỡ park lane
                # của event vừa đóng (nếu lane đang park).
                if profile.get("chat_id") is not None:
                    lane_label = _lane_label(bot_id, str(profile.get("chat_id")))
                    if _is_lane_parked(root, lane_label):
                        unpark_lane(root, lane_label, "delegated_done",
                                    log_fn, alert_fn)
                continue
            # (2) Có file kết quả nhưng không có text dùng được: báo
            # chỉ khi chưa báo.
            if not reported:
                ledger.record(
                    root, bot_id, profile.get("event_key"), "unknown",
                    detail={"reason": "delegated_result_no_text", "task_id": task_id},
                )
                profile["unknown_reported"] = True
                atomic_write_json(path, profile)
                alert_fn("delegated_bad_result", bot_id, {"task_id": task_id})
            continue
        # (3) Chưa có kết quả: quá 24h -> unknown + báo (chỉ khi chưa báo).
        created = iso_to_epoch(profile.get("created_at")) if profile.get("created_at") else None
        if created is not None and (now - created) > DELEGATED_MAX_AGE_SECONDS:
            if not reported:
                ledger.record(
                    root, bot_id, profile.get("event_key"), "unknown",
                    detail={"reason": "delegated_timeout_24h", "task_id": task_id},
                )
                profile["unknown_reported"] = True
                atomic_write_json(path, profile)
                alert_fn("delegated_timeout", bot_id, {"task_id": task_id})
    return closed


# --- Retry delivery ---

def _has_older_pending_same_group(root, bot_id, entry):
    """True nếu còn entry cũ hơn cùng ``group_id`` đang chờ gửi.

    "Cũ hơn" = đứng trước trong queue (thứ tự ghi vào queue; các
    chunk của 1 nhóm được ghi liên tiếp theo thứ tự, cùng
    ``created_ts`` nên phải dựa vào vị trí trong queue). Entry cũ
    đã có dòng "sent" trong send_log thì không chặn (nó đã tới,
    chỉ chưa kịp dọn khỏi queue). Entry không có ``group_id`` thì
    không thuộc nhóm chunk nào nên không bị chặn.
    """
    group_id = entry.get("group_id")
    if not group_id:
        return False
    for queued in delivery.load_queue(root, bot_id):
        if queued.get("delivery_id") == entry.get("delivery_id"):
            return False
        if queued.get("group_id") != group_id:
            continue
        if delivery.was_sent(root, bot_id, queued.get("delivery_id")):
            continue
        return True
    return False


def _run_retries(root, bots, sender, now, log_fn):
    """Quét delivery queue, gửi lại mục tới hạn qua Sender."""
    if sender is None:
        return 0
    attempted = 0
    for bot_id in bots:
        for entry in delivery.due_entries(root, bot_id, now=now):
            if delivery.was_sent(root, bot_id, entry["delivery_id"]):
                delivery.remove_entry(root, bot_id, entry["delivery_id"])
                continue
            if _has_older_pending_same_group(root, bot_id, entry):
                # Giữ thứ tự chunk: chunk cũ hơn cùng nhóm còn chờ
                # (chưa tới hạn, hoặc vừa thất bại còn lịch retry)
                # thì chunk này chưa được gửi — gửi trước sẽ lộn
                # thứ tự/cụt đầu.
                continue
            outcome = sender.send_queued(entry)
            attempted += 1
            if outcome.get("status") == "sent":
                journal.append_outgoing(
                    root, bot_id, entry.get("chat_id"),
                    entry.get("text") or entry.get("caption"),
                    delivery_id=entry.get("delivery_id"),
                    event_key=entry.get("event_key"),
                    kind=entry.get("kind", "text"),
                )
            if outcome.get("status") == "backoff":
                if outcome.get("blocked"):
                    deferred = dict(entry)
                    deferred["next_retry_ts"] = now + 300
                    delivery.update_entry(root, bot_id, deferred)
                    continue
                break  # backoff toàn bot (429): dừng bot này chu kỳ này
    return attempted


# --- Migrate Telegram + mở lại lane ---

def _extract_migrate_target(record):
    """Lấy chat_id mới từ bản ghi migrate.

    Đọc ``raw.message.migrate_to_chat_id`` (dạng poll thật) rồi tới
    ``raw.migrate_to_chat_id``. Trả về chuỗi hoặc None.
    """
    raw = record.get("raw")
    if not isinstance(raw, dict):
        return None
    message = raw.get("message")
    if isinstance(message, dict):
        value = message.get("migrate_to_chat_id")
        if value is not None and not isinstance(value, bool):
            return str(value)
    value = raw.get("migrate_to_chat_id")
    if value is not None and not isinstance(value, bool):
        return str(value)
    return None


def _add_chat_to_allowlist_copy(root, bot_id, old_chat_id, new_chat_id, allow):
    """Thêm chat mới vào bản sao allowlist phía Muse
    (``config/<bot_id>.json`` do fetcher đồng bộ). Chỉ thêm khi chat
    cũ có trong ``allowed_chats``. Đồng thời cập nhật dict ``allow``
    trong bộ nhớ để tin từ chat mới được xử lý ngay trong chu kỳ này.
    Bản sao này sẽ bị fetcher ghi đè ở chu kỳ sau nếu phía PC chưa
    cập nhật — người vận hành phải cập nhật allowlist gốc trên PC.
    Trả về True nếu đã thêm mới."""
    if allow is None:
        return False
    allowed = allow.get("allowed_chats")
    if not isinstance(allowed, list):
        return False
    known = [str(c) for c in allowed]
    if str(old_chat_id) not in known or str(new_chat_id) in known:
        return False
    path = Path(root) / "config" / ("%s.json" % bot_id)
    data = read_json(path)
    if not isinstance(data, dict):
        return False
    section = data.get("allowlist")
    if not isinstance(section, dict):
        return False
    current = section.get("allowed_chats")
    if not isinstance(current, list):
        return False
    if str(new_chat_id) in [str(c) for c in current]:
        return False
    current.append(new_chat_id)
    atomic_write_json(path, data)
    allowed.append(new_chat_id)
    return True


def _handle_migrate(root, bot_id, item, allow, log_fn, alert_fn):
    """Xử lý 1 bản ghi migrate (Telegram đổi chat_id, ``03`` §5):
    đổi khóa journal + thêm chat mới vào bản sao allowlist + ghi
    ledger. Lũy thừa: chạy lại không gây hại (journal rename lần 2
    là no-op, allowlist thêm trùng thì bỏ qua, ledger dùng
    record_once). Trả về True nếu bản ghi vừa được xử lý (False nếu
    đã xử lý từ chu kỳ trước)."""
    record = item["record"]
    event_key = item["event_key"]
    if ledger.latest_stage(root, bot_id, event_key) == "migrated":
        return False
    old_chat_id = str(record.get("chat_id"))
    new_chat_id = _extract_migrate_target(record)
    if new_chat_id is None:
        ledger.record_once(
            root, bot_id, event_key, "migrated",
            detail={"reason": "no_new_chat_id", "old_chat_id": old_chat_id},
        )
        log_fn(
            "dispatcher bot=%s: ban ghi migrate thieu chat_id moi, bo qua"
            % bot_id
        )
        return True
    moved = journal.migrate_chat(root, bot_id, old_chat_id, new_chat_id)
    allow_updated = _add_chat_to_allowlist_copy(
        root, bot_id, old_chat_id, new_chat_id, allow
    )
    ledger.record_once(
        root, bot_id, event_key, "migrated",
        detail={
            "old_chat_id": old_chat_id,
            "new_chat_id": new_chat_id,
            "journal_moved": moved,
            "allowlist_updated": allow_updated,
        },
    )
    log_fn(
        "dispatcher bot=%s: chat %s doi id -> %s (journal: %d dong, "
        "allowlist: %s)"
        % (bot_id, old_chat_id[:8], new_chat_id[:8], moved, allow_updated)
    )
    if allow_updated:
        alert_fn(
            "migrate_allowlist_pc_update",
            bot_id,
            {"old_chat_id": old_chat_id, "new_chat_id": new_chat_id},
        )
    return True


def _maybe_reopen_lane(root, bot_id, chat_id, event_key, log_fn):
    """Mở lại lane nếu đang bị chặn (có tin hợp lệ mới từ chat đó).
    Trả về True nếu vừa mở."""
    if delivery.unblock_chat(root, bot_id, chat_id):
        ledger.record(
            root, bot_id, event_key, "lane_reopened",
            detail={"chat_id": str(chat_id)},
        )
        log_fn(
            "dispatcher bot=%s: mo lai lane chat=%s (co tin moi)"
            % (bot_id, str(chat_id)[:8])
        )
        return True
    return False


def _check_token_budget_alerts(root, bot_ids, moment, alert_fn, log_fn):
    """Cảnh báo ngân sách token/lượt thức (bậc 0 mở rộng,
    04/12/2026): vượt ngưỡng đã đặt thì báo 1 lần/ngày/khóa qua
    alert_fn, không chặn thêm (giữ tin vẫn là việc của D2 khi chủ
    nhân đặt số chốt). Lỗi kiểm tra không được hỏng chu kỳ."""
    try:
        result = accounting.check_token_budget(
            root, bot_ids, moment=moment)
        for key in result["over"]:
            if not accounting.claim_budget_warning(
                    root, key, moment=moment):
                continue
            if key.startswith("bot:"):
                bot_id = key.split(":")[1]
                detail = dict(result["per_bot"].get(bot_id) or {})
            else:
                bot_id = "all"
                detail = {
                    "wakes_total": result["wakes_total"],
                    "tokens_x3_3_total": result["tokens_x3_3_total"],
                    "budget": result["budget"],
                }
            detail["date"] = result["date"]
            detail["coverage"] = result["coverage"]
            detail["factor"] = result["factor"]
            alert_fn("token_budget", bot_id, detail)
            log_fn("dispatcher: vuot ngan sach token (%s, ngay %s)"
                   % (key, result["date"]))
    except Exception as exc:  # noqa: BLE001 - canh bao la phu
        log_fn("dispatcher: kiem ngan sach token loi class=%s"
               % type(exc).__name__)


# --- Chu kỳ chính ---

def run_cycle(root, deps=None, now=None):
    """Chạy 1 chu kỳ dispatcher. Trả về dict thống kê (chỉ số đếm)."""
    deps = deps or {}
    root = Path(root)
    log_fn = deps.get("log_fn") or _default_log
    alert_fn = deps.get("alert_fn") or _default_alert
    sender = deps.get("sender")
    worker_fn = deps.get("worker_fn")
    worker_ctx_extra = deps.get("worker_ctx_extra") or {}
    if now is None:
        now_fn = deps.get("now_fn")
        now = now_fn() if callable(now_fn) else now_epoch()
    from datetime import datetime

    from muse_common import SAIGON_TZ

    cycle_moment = datetime.fromtimestamp(now, tz=SAIGON_TZ)
    cap_total = deps.get("worker_cap_total", WORKER_CAP_TOTAL)
    cap_per_bot = deps.get("worker_cap_per_bot", WORKER_CAP_PER_BOT)
    running_counts_fn = deps.get("running_counts_fn") or (
        lambda: _default_running_counts(root, now)
    )
    soft_limit_fn = deps.get("soft_limit_fn") or (
        lambda bot_id: accounting.soft_limit(root, bot_id)
    )

    summary = {
        "bots": 0,
        "lanes_woken": 0,
        "commands_handled": 0,
        "delegated_closed": 0,
        "retries_attempted": 0,
        "lanes_parked": 0,
        "ids_parked": 0,
        "boot_unknown": 0,
        "migrated": 0,
        "lanes_reopened": 0,
    }

    boot_unknown = _check_boot(root, deps, now, log_fn, alert_fn)
    summary["boot_unknown"] = len(boot_unknown)

    bots = _discover_bots(root)
    summary["bots"] = len(bots)

    for bot_id in bots:
        paused = _is_paused(root, bot_id, now, log_fn)
        allow = allowlist.load_allowlist(root, bot_id)
        config = allowlist.load_config(root, bot_id)
        if allow is not None:
            allowed_chats = allow.get("allowed_chats")
            if isinstance(allowed_chats, list):
                accounting.set_group_count(root, bot_id, len(allowed_chats))
        items = _read_queue_files(root, bot_id, log_fn)
        if not items:
            continue

        # Bản ghi migrate (Telegram đổi chat_id): xử lý riêng trước
        # khi gom lane — không qua allowlist/worker.
        live_items = []
        for item in items:
            if item["record"].get("kind") == "migrate":
                if _handle_migrate(root, bot_id, item, allow, log_fn, alert_fn):
                    summary["migrated"] += 1
            else:
                live_items.append(item)
        items = live_items
        if not items:
            continue

        # Gom lane (bot_id, chat_id), FIFO trong lane.
        lanes = {}
        for item in items:
            chat_id = item["record"].get("chat_id")
            if chat_id is None:
                log_fn("dispatcher bot=%s: bo tin thieu chat_id" % bot_id)
                continue
            lanes.setdefault(str(chat_id), []).append(item)

        for chat_id, lane_items in lanes.items():
            lane_label = _lane_label(bot_id, chat_id)
            if _is_lane_parked(root, lane_label):
                # D-G2-6(i): lane đã cạn (mọi item đều terminal/held/
                # id-parked/allowlist chặn) thì tự gỡ park rồi xử lý
                # tiếp như lane thường; chưa cạn thì bỏ qua.
                if _lane_is_drained(root, bot_id, lane_items, allow):
                    unpark_lane(root, lane_label, "lane_drained",
                                log_fn, alert_fn)
                else:
                    continue  # re-wake bỏ qua lane đang park/tạm dừng
            if paused:
                for item in lane_items:
                    if ledger.latest_stage(root, bot_id, item["event_key"]) is None:
                        ledger.record(root, bot_id, item["event_key"], "received")
                    ledger.record_once(
                        root, bot_id, item["event_key"], "paused_hold"
                    )
                continue

            pending = []
            reopened_checked = False
            for item in lane_items:
                event_key = item["event_key"]
                if ledger.latest_stage(root, bot_id, event_key) is None:
                    ledger.record(root, bot_id, event_key, "received")
                if ledger.is_terminal(root, bot_id, event_key):
                    continue
                if ledger.is_held(root, bot_id, event_key):
                    continue
                if _is_id_parked(root, event_key):
                    continue
                decision = allowlist.check(item["record"], allow)
                if not decision.allowed:
                    ledger.record_once(
                        root, bot_id, event_key, decision.stage,
                        detail={"reason": decision.reason},
                    )
                    continue
                if not reopened_checked:
                    reopened_checked = True
                    if _maybe_reopen_lane(
                        root, bot_id, chat_id, event_key, log_fn
                    ):
                        summary["lanes_reopened"] += 1
                command = allowlist.extract_command(item["record"])
                if command in SYSTEM_COMMANDS:
                    if pending:
                        # Lệnh sau tin thường: chờ chu kỳ sau (giữ FIFO).
                        break
                    if _handle_command(
                        root, bot_id, item, command, allow, config,
                        sender, now, log_fn,
                    ):
                        summary["commands_handled"] += 1
                    continue
                pending.append(item)
            if not pending:
                continue

            # Cầu dao (G2, 21/11 — D-G2-3/D-G2-4): lane đang kẹt (tin đầu
            # đã có người giữ, quá 5 phút chưa receipt) thì đếm re-wake
            # theo HEARTBEAT, không theo receipt; quá 6 lần/30 phút thì
            # park lane. Heartbeat mới (<=600 s) thì reset đếm về 0.
            # Việc dài >600 s trong 1 lần respond mà agent không
            # heartbeat lần nào thì vẫn bị đếm — đúng vì đó là việc
            # không còn dấu hiệu sống.
            first = pending[0]
            if claims.is_claimed(root, first["event_key"], now=now):
                entries = ledger.entries_for(root, bot_id, first["event_key"])
                claimed_at = None
                has_receipt = False
                for entry in entries:
                    if entry.get("stage") == "claimed":
                        claimed_at = iso_to_epoch(entry.get("at"))
                    if entry.get("stage") == "receipt_sent":
                        has_receipt = True
                claim_age = (
                    (now - claimed_at) if claimed_at is not None else None
                )
                # heartbeat_age lấy từ claims.list_claims; không có file
                # heartbeat thì rơi về claim_age (tuổi file claim).
                heartbeat_age = None
                for info in claims.list_claims(root, now=now):
                    if info["event_key"] == first["event_key"]:
                        heartbeat_age = info["heartbeat_age"]
                        break
                if (
                    heartbeat_age is not None
                    and heartbeat_age <= HEARTBEAT_STALE_SECONDS
                ):
                    _reset_rewake(root, lane_label)
                    log_fn(
                        "dispatcher: lane %s heartbeat moi "
                        "(heartbeat_age=%d), reset dem re-wake"
                        % (lane_label, heartbeat_age)
                    )
                    continue  # lane đang bận, chu kỳ sau xét lại
                if (
                    claimed_at is not None
                    and claim_age is not None
                    and claim_age > RECEIPT_STALL_SECONDS
                    and heartbeat_age is not None
                    and heartbeat_age > HEARTBEAT_STALE_SECONDS
                    and ledger.latest_stage(root, bot_id, first["event_key"])
                    != "delegated"
                ):
                    count = _bump_rewake(root, lane_label, now)
                    log_fn(
                        "dispatcher: lane %s ket (claim_age=%d "
                        "heartbeat_age=%d has_receipt=%s count=%d)"
                        % (lane_label, claim_age, heartbeat_age,
                           has_receipt, count)
                    )
                    if count > CIRCUIT_MAX_REWAKES:
                        if _park_lane(
                            root, bot_id, lane_label, "circuit_breaker",
                            now, log_fn, alert_fn, count=count,
                        ):
                            summary["lanes_parked"] += 1
                        ledger.record_once(
                            root, bot_id, first["event_key"], "parked",
                            detail={"reason": "circuit_breaker"},
                        )
                continue  # lane đang bận, chu kỳ sau xét lại

            # D2: giới hạn mềm — vượt thì giữ tin, báo 1 lần/ngày.
            limit = soft_limit_fn(bot_id)
            if limit is not None:
                over, _count, _lim = accounting.check_soft_limit(
                    root, bot_id, limit=limit, moment=cycle_moment
                )
                if over:
                    day = accounting.business_date(cycle_moment)
                    marker = _state_dir(root, "d2_alerted") / (
                        "%s__%s.json" % (bot_id, day)
                    )
                    if not marker.exists():
                        atomic_write_json(
                            marker, {"bot_id": bot_id, "date": day}
                        )
                        alert_fn(
                            "soft_limit",
                            bot_id,
                            {"limit": limit, "date": day},
                        )
                    continue

            # Worker cap — vượt thì backpressure, tin chờ.
            total_running, per_bot_running = running_counts_fn()
            if total_running >= cap_total or per_bot_running.get(bot_id, 0) >= cap_per_bot:
                log_fn(
                    "dispatcher: worker cap (total=%d bot=%d), lane %s cho"
                    % (total_running, per_bot_running.get(bot_id, 0), lane_label)
                )
                continue

            # Claim theo thứ tự seq: chỉ claim khi tin cũ nhất chưa ai giữ.
            candidate = claims.select_oldest_unclaimed(
                pending,
                lambda ek: claims.is_claimed(root, ek, now=now),
            )
            if candidate is None or candidate is not pending[0]:
                continue  # lane đang bận (tin cũ hơn đã có người giữ)
            was_rewake = any(
                any(
                    e.get("stage") == "claimed"
                    for e in ledger.entries_for(root, bot_id, it["event_key"])
                )
                for it in pending
            )
            holder = "dispatcher:%d" % int(now)
            claimed_keys = []
            claim_ok = True
            for item in pending:
                if claims.claim(root, bot_id, item["event_key"], holder, now=now):
                    claimed_keys.append(item["event_key"])
                    ledger.record(
                        root, bot_id, item["event_key"], "claimed",
                        detail={"holder": holder},
                    )
                else:
                    claim_ok = False
                    break
            if not claim_ok:
                for event_key in claimed_keys:
                    claims.release(root, event_key)
                continue

            # Nhánh 2 (D-G2-5): claim lại sau khi claim cũ hết hạn.
            # Đếm ở đây là có căn cứ — muốn claim lại được thì claim cũ
            # phải hết hạn, mà hết hạn đòi CẢ claim VÀ heartbeat đều cũ
            # quá 900 s, tức việc đã im lặng thật trước khi claim lại.
            # Không reset theo heartbeat ở nhánh này (không còn claim cũ
            # để đọc). Giới hạn (N2-02): nhánh 2 một mình KHÔNG park
            # được trong production — 6 lần claim lại cần >=4500 s >
            # cửa sổ đếm 1800 s, đếm tối đa 2; nhánh 2 chỉ góp đếm vào
            # bộ đếm chung, nhánh 1 mới là đường park chính.
            if was_rewake:
                count = _bump_rewake(root, lane_label, now)
                if count > CIRCUIT_MAX_REWAKES:
                    for event_key in claimed_keys:
                        claims.release(root, event_key)
                    if _park_lane(
                        root, bot_id, lane_label, "circuit_breaker",
                        now, log_fn, alert_fn, count=count,
                    ):
                        summary["lanes_parked"] += 1
                    # G4 (đợt 1): ghi ledger `parked` như nhánh 1 để
                    # chẩn đoán nhất quán (trước đây nhánh 2 chỉ ghi
                    # file park + release claim).
                    ledger.record_once(
                        root, bot_id, first["event_key"], "parked",
                        detail={"reason": "circuit_breaker"},
                    )
                    continue

            merged = any(_item_age_seconds(it, now) > STALE_AGE_SECONDS for it in pending)
            worker_ctx = {
                "root": root,
                "sender": sender,
                "now": now,
                "merged": merged,
            }
            worker_ctx.update(worker_ctx_extra)
            wake_id = "%s-%d" % (lane_label, int(now))
            est_tokens = None
            # D-G2-2(a): heartbeat lúc wake cho event đầu lane (đánh dấu
            # "vừa wake") — truyền tường minh `now` của dispatcher để
            # test dùng `now` giả tính heartbeat_age ổn định.
            claims.heartbeat(root, pending[0]["event_key"], now=now)
            try:
                if worker_fn is None:
                    raise RuntimeError("thieu worker_fn")
                result = worker_fn(bot_id, pending, worker_ctx)
                if isinstance(result, dict):
                    est_tokens = result.get("est_tokens")
                summary["lanes_woken"] += 1
                for item in pending:
                    _clear_failure(root, bot_id, item["event_key"])
            except Exception as exc:  # noqa: BLE001 - worker lỗi: đếm thư độc, không crash chu kỳ
                log_fn(
                    "dispatcher bot=%s lane=%s: worker loi class=%s"
                    % (bot_id, lane_label, type(exc).__name__)
                )
                oldest_key = pending[0]["event_key"]
                failures = _bump_failure(root, bot_id, oldest_key, now)
                if failures >= POISON_MAX_FAILURES:
                    claims.release(root, oldest_key)
                    if _park_id(
                        root, bot_id, oldest_key, "poison_id",
                        log_fn, alert_fn,
                    ):
                        summary["ids_parked"] += 1
            finally:
                accounting.record_wake(
                    root, bot_id, wake_id, lane_label,
                    "rewake" if was_rewake else "new",
                    est_tokens=est_tokens, moment=cycle_moment,
                )
                _check_token_budget_alerts(
                    root, bots, cycle_moment, alert_fn, log_fn)

    summary["delegated_closed"] = _close_delegated(
        root, sender, now, log_fn, alert_fn
    )
    summary["retries_attempted"] = _run_retries(
        root, bots, sender, now, log_fn
    )
    return summary
