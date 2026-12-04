"""Sender duy nhất phía Muse — SPEC F12–F15, ``01`` §5, ``02`` §6.

Mọi lệnh gửi đều qua đây; worker CẤM gọi API nền tảng trực tiếp.
Thứ tự bắt buộc: ghi delivery TRƯỚC -> limiter -> gọi adapter ->
ghi send_log. Sau lỗi/timeout, trước khi gửi lại PHẢI kiểm tra
send_log (lần đầu có thể đã tới) + giữ khóa O_EXCL theo delivery_id.

Token: lấy qua đúng 1 hàm ``token_provider(bot_id)`` được tiêm vào
(test dùng provider giả; triển khai thật dùng Vault). CẤM fallback
sang token bot khác (F15): provider lỗi/trả rỗng -> thư chết với lý
do ``token_missing`` + báo, không thử token nào khác. Sender KHÔNG
đọc file secret trực tiếp, KHÔNG hard-code token.

Limiter Zalo 2 tầng CÙNG LÚC (02 §6 — nhịp TỰ ĐẶT, SUY LUẬN, ghi rõ
không phải giới hạn chính thức của Zalo): mỗi chat ≥1s giữa 2 tin VÀ
mỗi bot burst tối đa 3 tin/giây. Trạng thái limiter lưu bền theo bot
(``delivery/<bot_id>/limiter.json``) vì dispatcher/Sender chạy theo
từng chu kỳ hook — trạng thái chỉ-trong-bộ-nhớ sẽ mất mỗi chu kỳ.

429 khi gửi (02 §4): dừng gửi bot đó, backoff bắt đầu 60s gấp đôi tới
tối đa 1h (SUY LUẬN) + cảnh báo + cờ nghi quota. Trạng thái backoff
lưu bền (``delivery/<bot_id>/send_backoff.json``).

``typing`` (sendChatAction) là best-effort: không ghi delivery, không
retry — chỉ qua limiter và tôn trọng backoff.

Đồng bộ trả lời (GĐ3b, ``04`` §4): sau mỗi lần gửi đạt kết quả CUỐI
(đã gửi hoặc thư chết), Sender ghi thêm 1 dòng vào outbox trả lời
(``delivery/<bot_id>/reply_outbox.jsonl``) để syncer đẩy về PC cho UI
hiện toàn văn 2 chiều. Dòng outbox mang ``group_id`` từ entry
delivery (v0.4 — mọi chunk/phần của cùng 1 lần trả lời chung 1
``group_id``). Lần gửi thất bại nhưng còn lịch retry thì
KHÔNG ghi (receiver dedupe theo ``reply_key`` = ``delivery_id`` nên
dòng ``failed`` sẽ chặn dòng ``sent`` sau đó). Ghi outbox lỗi không
bao giờ làm hỏng lần gửi (xem ``_write_outbox``).

Định tuyến theo nền tảng (GĐ2): ``platform_resolver`` đọc
``config/<bot_id>.json`` (thiếu thì mặc định zalo + cảnh báo, giữ
nguyên hành vi GĐ0/GĐ1). Zalo giữ nguyên mọi luật trên. Telegram
(``03`` §4–§5): adapter tự áp limiter 3 tầng + cache file_id nên
Sender BỎ QUA limiter Zalo; đếm quota Zalo KHÔNG áp cho Telegram;
429 dùng đúng ``retry_after`` (chặn 3600s); 403 khi gửi thì chặn
lane đó tới khi có tin mới; ``migrate_to_chat_id`` thì viết lại
chat_id + thử lại 1 lần + ghi bản ghi migrate cho dispatcher.

GHI CHÚ: bước upload local_path -> URL công khai cho sendPhoto Zalo
CHƯA làm vòng này (không có helper upload trong phạm vi giao). Ảnh
chỉ gửi được khi lệnh gửi có ``file_url``; chỉ có ``local_path`` thì
adapter từ chối tại chỗ (PERMANENT) và thư chết có lý do rõ ràng.
Telegram thì ngược lại: gửi được file từ đĩa (multipart), không cần
helper upload.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import time
from pathlib import Path

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
import accounting
import delivery
import reply_outbox
import telegram_send
import zalo_send
from muse_common import (
    atomic_write_json,
    ensure_dir,
    epoch_to_iso,
    now_epoch,
    read_json,
    short_id,
)
from shared import ids
from shared.errors import ErrorClass
from shared.record import build_record
from shared.telegram_errors import MAX_RETRY_AFTER_SECONDS

# Nhịp phòng ngừa TỰ ĐẶT (SUY LUẬN — không phải giới hạn chính thức).
CHAT_MIN_GAP_SECONDS = 1.0
BOT_BURST_PER_SECOND = 3
BOT_BURST_WINDOW_SECONDS = 1.0

# Backoff 429 (SUY LUẬN): 60s, gấp đôi, tối đa 1h.
BACKOFF_START_SECONDS = 60
BACKOFF_MAX_SECONDS = 3600


def _default_log(message):
    print(message, flush=True)


def _default_alert(kind, bot_id, detail):
    print("ALERT kind=%s bot=%s detail=%s" % (kind, bot_id, detail), flush=True)


def _limiter_path(root, bot_id):
    return delivery.delivery_dir(root, bot_id) / "limiter.json"


def _backoff_path(root, bot_id):
    return delivery.delivery_dir(root, bot_id) / "send_backoff.json"


@contextlib.contextmanager
def _file_lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class Sender:
    """Sender duy nhất. Dùng chung code, trạng thái riêng từng bot."""

    def __init__(self, root, token_provider, base_url=None,
                 adapter_factory=None, platform_resolver=None,
                 now_fn=None, sleep_fn=None, log_fn=None, alert_fn=None):
        self.root = Path(root)
        if not callable(token_provider):
            raise ValueError("token_provider bắt buộc phải là hàm")
        self.token_provider = token_provider
        self.base_url = base_url
        self.adapter_factory = adapter_factory or self._default_adapter_factory
        self.platform_resolver = platform_resolver or self._default_platform
        self.now_fn = now_fn or time.time
        self.sleep_fn = sleep_fn or time.sleep
        self.log = log_fn or _default_log
        self.alert = alert_fn or _default_alert

    # -- platform / adapter --

    def _default_platform(self, bot_id):
        config = read_json(self.root / "config" / ("%s.json" % bot_id))
        if isinstance(config, dict):
            platform = config.get("platform")
            if isinstance(platform, str) and platform:
                return platform
        # GĐ0/GĐ1 chỉ có Zalo; thiếu config thì mặc định zalo + cảnh báo.
        self.log(
            "sender bot=%s: thieu platform trong config, mac dinh zalo"
            % bot_id
        )
        return "zalo"

    def _default_adapter_factory(self, bot_id, token):
        platform = self.platform_resolver(bot_id)
        if platform == "telegram":
            # Telegram: moi bot co api_base_url + parse_mode rieng
            # trong config da dong bo tu PC (03 §4).
            config = read_json(self.root / "config" / ("%s.json" % bot_id))
            api_base_url = (
                config.get("api_base_url") if isinstance(config, dict) else None
            )
            parse_mode = (
                config.get("parse_mode") if isinstance(config, dict) else None
            )
            if not isinstance(api_base_url, str) or not api_base_url.strip():
                raise ValueError(
                    "thiếu api_base_url trong config cho bot Telegram %s"
                    % bot_id
                )
            return telegram_send.TelegramSendAdapter(
                api_base_url,
                token,
                bot_id,
                state_dir=delivery.delivery_dir(self.root, bot_id),
                parse_mode=parse_mode,
                log_fn=self.log,
            )
        if platform == "zalo":
            if self.base_url is None:
                raise ValueError("base_url bắt buộc cho adapter Zalo mặc định")
            return zalo_send.ZaloSendAdapter(
                self.base_url, token, bot_id, log_fn=self.log
            )
        raise ValueError("platform chưa hỗ trợ adapter: %r" % (platform,))

    def _get_token(self, bot_id):
        """Lấy token đúng bot. Lỗi/rỗng -> None (CẤM fallback)."""
        try:
            token = self.token_provider(bot_id)
        except Exception as exc:  # noqa: BLE001 - provider lỗi = không token
            self.log(
                "sender bot=%s: token_provider loi class=%s"
                % (bot_id, type(exc).__name__)
            )
            return None
        if not isinstance(token, str) or not token.strip():
            return None
        return token

    # -- limiter bền + backoff bền --

    def _limiter_wait(self, bot_id, chat_id):
        """Chờ theo limiter 2 tầng, rồi ghi dấu lần gửi này. Trả về
        số giây đã chờ (0 nếu không phải chờ)."""
        now = self.now_fn()
        path = _limiter_path(self.root, bot_id)
        lock_path = str(path) + ".lock"
        ensure_dir(path.parent)
        with _file_lock(lock_path):
            state = read_json(path)
            if not isinstance(state, dict):
                state = {}
            last_by_chat = state.get("last_by_chat")
            if not isinstance(last_by_chat, dict):
                last_by_chat = {}
            burst = state.get("burst")
            if not isinstance(burst, list):
                burst = []
            earliest = now
            last = last_by_chat.get(str(chat_id))
            if isinstance(last, (int, float)):
                earliest = max(earliest, last + CHAT_MIN_GAP_SECONDS)
            window_start = now - BOT_BURST_WINDOW_SECONDS
            recent = [t for t in burst if isinstance(t, (int, float)) and t > window_start]
            if len(recent) >= BOT_BURST_PER_SECOND:
                earliest = max(earliest, min(recent) + BOT_BURST_WINDOW_SECONDS)
            wait = earliest - now
            if wait > 0:
                self.sleep_fn(wait)
                now = self.now_fn()
                window_start = now - BOT_BURST_WINDOW_SECONDS
                recent = [t for t in burst if isinstance(t, (int, float)) and t > window_start]
            last_by_chat[str(chat_id)] = now
            recent.append(now)
            atomic_write_json(
                path, {"last_by_chat": last_by_chat, "burst": recent}
            )
            return max(0.0, wait)

    def _backoff_state(self, bot_id):
        state = read_json(_backoff_path(self.root, bot_id))
        return state if isinstance(state, dict) else None

    def _backoff_active_until(self, bot_id, now):
        state = self._backoff_state(bot_id)
        if state is None:
            return None
        until = state.get("until_ts")
        if isinstance(until, (int, float)) and now < until:
            return until
        return None

    def _set_backoff(self, bot_id, now):
        state = self._backoff_state(bot_id)
        previous = state.get("backoff_secs") if state else None
        if isinstance(previous, (int, float)) and previous > 0:
            backoff = min(previous * 2, BACKOFF_MAX_SECONDS)
        else:
            backoff = BACKOFF_START_SECONDS
        until = now + backoff
        atomic_write_json(
            _backoff_path(self.root, bot_id),
            {
                "until_ts": until,
                "backoff_secs": backoff,
                "quota_suspect": True,
                "at": now,
            },
        )
        return until, backoff

    def _set_backoff_retry_after(self, bot_id, now, retry_after):
        """Backoff 429 cho Telegram (03 §5): chờ ĐÚNG retry_after
        (chặn 3600s); thiếu retry_after thì 60s phẳng (SUY LUẬN).
        Telegram không có quota nên quota_suspect luôn False."""
        if isinstance(retry_after, (int, float)) and retry_after >= 0:
            backoff = min(retry_after, MAX_RETRY_AFTER_SECONDS)
        else:
            backoff = BACKOFF_START_SECONDS
        until = now + backoff
        atomic_write_json(
            _backoff_path(self.root, bot_id),
            {
                "until_ts": until,
                "backoff_secs": backoff,
                "quota_suspect": False,
                "at": now,
            },
        )
        return until, backoff

    def _clear_backoff(self, bot_id):
        try:
            os.unlink(_backoff_path(self.root, bot_id))
        except FileNotFoundError:
            pass
        except OSError:
            pass

    # -- outbox trả lời (GĐ3b) --

    def _write_outbox(self, bot_id, entry, status, message_id=None,
                      error_class=None, now=None):
        """Ghi 1 dòng outbox trả lời (``04`` §4).

        Chỉ gọi khi kết quả đã cuối (``sent``/``dead``) — xem lý do ở
        docstring module. Lỗi ghi outbox KHÔNG được làm hỏng lần gửi:
        bắt mọi ngoại lệ, chỉ log tên lớp lỗi (outbox thiếu 1 dòng
        thì lần gửi đó vẫn thành công, chỉ là UI chưa thấy).
        """
        try:
            entry = entry or {}
            if isinstance(error_class, ErrorClass):
                error_label = error_class.value
            elif error_class is None:
                error_label = None
            else:
                error_label = str(error_class)
            kind = entry.get("kind") or "text"
            if message_id is not None and not isinstance(message_id, str):
                message_id = str(message_id)
            reply_outbox.append_outbox(self.root, bot_id, {
                "reply_key": entry.get("delivery_id"),
                "bot_id": bot_id,
                "chat_id": str(entry.get("chat_id")),
                "chat_title": None,
                "in_reply_to_event_key": entry.get("event_key"),
                "sent_at": epoch_to_iso(
                    now if now is not None else self.now_fn()
                ),
                "status": status,
                "message_id": message_id,
                "kind": kind,
                "text_full": entry.get("text") if kind == "text" else None,
                "caption": entry.get("caption"),
                "error_class": error_label,
                "retry_count": int(entry.get("attempts") or 0),
                # group_id từ entry delivery (v0.4, doc 09 §12 #16):
                # mọi chunk/phần của cùng 1 lần trả lời chung 1 giá
                # trị; entry cũ thiếu thì ghi null (nullable).
                "group_id": entry.get("group_id"),
                # retry_of (NS-02, T3m): reply_key thư chết gốc khi
                # đây là lần gửi lại do chủ nhân bấm tay; None với
                # tin thường. UI gom chuỗi thử lại theo trường này.
                "retry_of": entry.get("retry_of"),
            })
        except Exception as exc:  # noqa: BLE001 - outbox là phụ, gửi là chính
            self.log(
                "sender bot=%s: ghi outbox loi class=%s"
                % (bot_id, type(exc).__name__)
            )

    # -- lõi gửi 1 entry --

    def _call_adapter(self, adapter, entry, platform="zalo"):
        kind = entry.get("kind")
        chat_id = entry.get("chat_id")
        reply_to = entry.get("reply_to_message_id")
        thread_id = entry.get("thread_id")
        if kind == "text":
            return adapter.send_message(
                chat_id, entry.get("text") or "",
                reply_to_message_id=reply_to, thread_id=thread_id,
            )
        if kind == "photo":
            if platform == "telegram":
                return adapter.send_photo(
                    chat_id, file_url=entry.get("file_url"),
                    caption=entry.get("caption"),
                    local_path=entry.get("local_path"),
                    reply_to_message_id=reply_to, thread_id=thread_id,
                )
            return adapter.send_photo(
                chat_id, entry.get("file_url"),
                caption=entry.get("caption"),
                reply_to_message_id=reply_to, thread_id=thread_id,
            )
        if kind == "document":
            if platform == "telegram":
                return adapter.send_document(
                    chat_id, file_url=entry.get("file_url"),
                    local_path=entry.get("local_path"),
                    caption=entry.get("caption"),
                    reply_to_message_id=reply_to, thread_id=thread_id,
                )
            return adapter.send_document(
                chat_id, file_url=entry.get("file_url"),
                local_path=entry.get("local_path"),
            )
        if kind == "video" and platform == "telegram":
            return adapter.send_video(
                chat_id, file_url=entry.get("file_url"),
                local_path=entry.get("local_path"),
                caption=entry.get("caption"),
                reply_to_message_id=reply_to, thread_id=thread_id,
            )
        # Kind lạ: từ chối tại chỗ, không gọi API.
        return zalo_send.SendResult(
            ok=False,
            error_class=ErrorClass.PERMANENT,
            signal="unsupported_kind:%s" % kind,
            local_rejection=True,
        )

    def _write_migrate_record(self, bot_id, old_chat_id, new_chat_id,
                              entry, now):
        """Ghi bản ghi kind="migrate" vào hàng đợi phía Muse để
        dispatcher cập nhật journal + allowlist (03 §5). Bản ghi
        mang chat_id CŨ; id mới nằm trong raw (dạng message Telegram
        có migrate_to_chat_id) để dispatcher đọc thống nhất với bản
        ghi migrate từ đường poll."""
        try:
            new_id_value = int(str(new_chat_id))
        except ValueError:
            new_id_value = str(new_chat_id)
        delivery_id = entry.get("delivery_id") or "unknown"
        event_id = "migrate-%s" % delivery_id
        record = build_record(
            bot_id=bot_id,
            platform="telegram",
            platform_event_id="migrate:%s" % delivery_id,
            event_id=event_id,
            kind="migrate",
            chat_id=str(old_chat_id),
            sender_id="",
            received_at=epoch_to_iso(now),
            raw={
                "synthetic": "migrate",
                "message": {
                    "chat": {"id": old_chat_id},
                    "migrate_to_chat_id": new_id_value,
                },
            },
        )
        directory = ensure_dir(self.root / "queues" / bot_id)
        path = directory / ("%s.json" % ids.event_key(bot_id, event_id))
        atomic_write_json(
            path,
            {
                "seq": 0,
                "event_id": event_id,
                "received_at": epoch_to_iso(now),
                "record": record,
            },
        )

    def _attempt_entry(self, bot_id, entry, adapter, now, platform=None):
        """Thử gửi 1 entry đã ghi trong queue. Trả về outcome dict.

        Telegram (03 §5): lane bị chặn (403) thì bỏ qua lần này (coi
        như backoff, chờ tin mới mở lại); migrate_to_chat_id thì viết
        lại chat_id + thử lại 1 lần trong cùng lượt giữ khóa.
        """
        if platform is None:
            platform = self.platform_resolver(bot_id)
        delivery_id = entry["delivery_id"]
        # 1. Khóa chống trùng nguyên tử.
        if not delivery.acquire_send_lock(self.root, bot_id, delivery_id, now=now):
            return {"status": "locked", "delivery_id": delivery_id}
        try:
            # 2. Kiểm tra send_log trước khi gửi lại.
            if delivery.was_sent(self.root, bot_id, delivery_id):
                delivery.remove_entry(self.root, bot_id, delivery_id)
                return {"status": "already_sent", "delivery_id": delivery_id}
            # 3. Tôn trọng backoff 429.
            until = self._backoff_active_until(bot_id, now)
            if until is not None:
                return {
                    "status": "backoff",
                    "delivery_id": delivery_id,
                    "until_ts": until,
                }
            # 3b. Lane Telegram bị chặn (403 trước đó): bỏ qua, chờ
            # tin mới từ chat đó mở lại lane (dispatcher).
            if platform == "telegram" and delivery.is_chat_blocked(
                self.root, bot_id, entry.get("chat_id")
            ):
                return {
                    "status": "backoff",
                    "delivery_id": delivery_id,
                    "blocked": True,
                }
            # 4-5. Limiter (chỉ Zalo — Telegram tự giới hạn trong
            # adapter) -> gọi adapter; migrate thì viết lại + thử
            # lại 1 lần.
            result = None
            for _round in range(2):
                if platform == "zalo":
                    self._limiter_wait(bot_id, entry["chat_id"])
                    now = self.now_fn()
                result = self._call_adapter(adapter, entry, platform)
                if result.ok:
                    now = self.now_fn()
                    sent_entry = delivery.mark_sent(
                        self.root, bot_id, delivery_id,
                        message_id=result.message_id, now=now,
                    )
                    self._write_outbox(
                        bot_id, sent_entry or entry, "sent",
                        message_id=result.message_id, now=now,
                    )
                    self._clear_backoff(bot_id)
                    if platform == "zalo":
                        accounting.increment_zalo_counter(
                            self.root, bot_id, "sent"
                        )
                        # (Bac 0 mo rong, 04/12/2026) Noi canh bao
                        # quota vao duong chay that: cham 80% han
                        # (da dung hoac du phong cuoi thang) thi
                        # bao 1 lan/thang qua alert_fn.
                        quota_detail = \
                            accounting.claim_quota_warning_detail(
                                self.root, bot_id)
                        if quota_detail is not None:
                            self.alert(
                                "zalo_quota_warning", bot_id,
                                quota_detail)
                    return {
                        "status": "sent",
                        "delivery_id": delivery_id,
                        "message_id": result.message_id,
                    }
                migrate_to = getattr(result, "migrate_to_chat_id", None)
                if (
                    migrate_to is not None
                    and platform == "telegram"
                    and not entry.get("migrated_once")
                ):
                    old_chat_id = entry.get("chat_id")
                    entry = dict(entry)
                    entry["chat_id"] = str(migrate_to)
                    entry["migrated_once"] = True
                    delivery.update_entry(self.root, bot_id, entry)
                    self._write_migrate_record(
                        bot_id, old_chat_id, str(migrate_to), entry, now
                    )
                    self.log(
                        "sender bot=%s: chat %s doi id -> %s, thu lai "
                        "1 lan" % (bot_id, short_id(old_chat_id),
                                   short_id(migrate_to))
                    )
                    continue
                break
            now = self.now_fn()
            error_class = result.error_class or ErrorClass.UNKNOWN
            delivery.append_send_log(
                self.root, bot_id, delivery_id, "failed",
                error_class=error_class, group_id=entry.get("group_id"),
                kind=entry.get("kind"),
            )
            not_before = None
            if error_class == ErrorClass.RATE_LIMITED:
                if platform == "zalo":
                    accounting.increment_zalo_counter(
                        self.root, bot_id, "count_429"
                    )
                    until, backoff = self._set_backoff(bot_id, now)
                    quota_suspect = True
                else:
                    until, backoff = self._set_backoff_retry_after(
                        bot_id, now, getattr(result, "retry_after", None)
                    )
                    quota_suspect = False
                not_before = until
                self.alert(
                    "send_429",
                    bot_id,
                    {
                        "chat": short_id(entry.get("chat_id")),
                        "backoff_secs": backoff,
                        "quota_suspect": quota_suspect,
                    },
                )
            if error_class == ErrorClass.CHAT_GONE and platform == "telegram":
                # 403 khi gửi: bot bị chặn/kick khỏi chat này — dừng
                # lane tới khi có tin mới (03 §5). Bot vẫn khỏe.
                delivery.block_chat(
                    self.root, bot_id, entry.get("chat_id"),
                    reason="send_403", now=now,
                )
                self.log(
                    "sender bot=%s: chat %s bi chan gui (403) — dung "
                    "lane toi khi co tin moi" % (bot_id, short_id(entry.get("chat_id")))
                )
            failed = delivery.mark_failed(
                self.root, bot_id, delivery_id, error_class, now=now,
                not_before_ts=not_before,
            )
            if failed["outcome"] == "dead":
                # Kết quả cuối: ghi outbox để UI thấy thư chết. Lần
                # thất bại còn lịch retry thì không ghi (xem _write_outbox).
                self._write_outbox(
                    bot_id, failed.get("entry") or entry, "dead",
                    error_class=error_class, now=now,
                )
                self.alert(
                    "delivery_dead",
                    bot_id,
                    {
                        "delivery_id": short_id(delivery_id),
                        "reason": failed.get("reason"),
                        "error_class": failed["entry"].get("last_error_class")
                        if failed.get("entry")
                        else None,
                    },
                )
            return {
                "status": "dead" if failed["outcome"] == "dead" else "retry",
                "delivery_id": delivery_id,
                "error_class": error_class.value,
                "reason": failed.get("reason"),
            }
        finally:
            delivery.release_send_lock(self.root, bot_id, delivery_id)

    # -- API công khai --

    def send(self, command):
        """Gửi 1 lệnh gửi chuẩn::

            {bot_id, chat_id, kind, text, caption, local_path/file_url,
             reply_to_message_id, thread_id}

        Ghi delivery TRƯỚC, chunk text trước khi ghi (mỗi chunk 1 dòng,
        chung group_id). Trả về outcome có cấu trúc.
        """
        command = command or {}
        bot_id = command.get("bot_id")
        ids.validate_bot_id(bot_id)
        chat_id = command.get("chat_id")
        if chat_id is None or str(chat_id) == "":
            return {"status": "refused", "reason": "missing_chat_id"}
        chat_id = str(chat_id)
        kind = command.get("kind") or "text"
        group_id = command.get("group_id") or delivery.new_group_id()
        now = self.now_fn()

        if kind == "typing":
            return self.send_typing(bot_id, chat_id)

        platform = self.platform_resolver(bot_id)
        if platform not in ("zalo", "telegram"):
            # Chưa có adapter cho nền tảng này: thư chết có lý do rõ.
            entry = delivery.enqueue(
                self.root, bot_id, chat_id, kind,
                text=command.get("text"), caption=command.get("caption"),
                local_path=command.get("local_path"),
                file_url=command.get("file_url"),
                reply_to_message_id=command.get("reply_to_message_id"),
                thread_id=command.get("thread_id"),
                group_id=group_id, now=now,
                event_key=command.get("event_key"),
            )
            failed = delivery.mark_failed(
                self.root, bot_id, entry["delivery_id"],
                ErrorClass.PERMANENT, now=now,
            )
            self._write_outbox(
                bot_id, failed.get("entry") or entry, "dead",
                error_class=ErrorClass.PERMANENT, now=now,
            )
            return {
                "status": "dead",
                "reason": "no_adapter_for_platform",
                "platform": platform,
                "group_id": group_id,
                "delivery_ids": [entry["delivery_id"]],
            }

        # Chunk text TRƯỚC khi ghi delivery (mỗi chunk 1 dòng riêng),
        # theo luật chunk của đúng nền tảng.
        if kind == "text":
            text = command.get("text")
            if not isinstance(text, str) or text == "":
                return {"status": "refused", "reason": "empty_text"}
            if platform == "telegram":
                chunks = telegram_send.chunk_text(text)
            else:
                chunks = zalo_send.chunk_text(text)
            payloads = [
                {"text": chunk, "caption": None} for chunk in chunks
            ]
        elif kind in ("photo", "document", "video"):
            payloads = [
                {
                    "text": None,
                    "caption": command.get("caption"),
                }
            ]
        else:
            return {"status": "refused", "reason": "unknown_kind"}

        entries = []
        for payload in payloads:
            entries.append(
                delivery.enqueue(
                    self.root, bot_id, chat_id, kind,
                    text=payload["text"], caption=payload["caption"],
                    local_path=command.get("local_path"),
                    file_url=command.get("file_url"),
                    reply_to_message_id=command.get("reply_to_message_id"),
                    thread_id=command.get("thread_id"),
                    group_id=group_id, now=now,
                    event_key=command.get("event_key"),
                )
            )

        token = self._get_token(bot_id)
        if token is None:
            # CẤM fallback: thư chết, báo, không thử token khác.
            for entry in entries:
                failed = delivery.mark_failed(
                    self.root, bot_id, entry["delivery_id"],
                    ErrorClass.PERMANENT, now=now,
                )
                self._write_outbox(
                    bot_id, failed.get("entry") or entry, "dead",
                    error_class="token_missing", now=now,
                )
            self.alert("token_missing", bot_id, {"chat": short_id(chat_id)})
            return {
                "status": "no_token",
                "group_id": group_id,
                "delivery_ids": [e["delivery_id"] for e in entries],
            }

        adapter = self.adapter_factory(bot_id, token)
        outcomes = []
        message_ids = []
        for entry in entries:
            outcome = self._attempt_entry(
                bot_id, entry, adapter, self.now_fn(), platform
            )
            outcomes.append(outcome)
            if outcome["status"] == "sent":
                message_ids.append(outcome.get("message_id"))
            elif outcome["status"] != "already_sent":
                # Dừng cả nhóm chunk khi 1 chunk không gửi được
                # (retry/dead/backoff/locked): gửi tiếp chunk sau sẽ
                # lộn thứ tự hoặc cụt đầu. Chunk còn lại ở trong
                # queue chờ retry-runner của dispatcher (nó giữ thứ
                # tự theo group_id). already_sent nghĩa là chunk đã
                # tới từ lần thử trước nên nhóm được đi tiếp.
                break
        statuses = [o["status"] for o in outcomes]
        if statuses and all(s == "sent" for s in statuses) and len(outcomes) == len(entries):
            status = "sent"
        elif any(s == "sent" for s in statuses):
            status = "partial"
        elif "backoff" in statuses:
            status = "backoff"
        elif "dead" in statuses:
            status = "dead"
        elif statuses:
            status = statuses[0]
        else:
            status = "failed"
        return {
            "status": status,
            "group_id": group_id,
            "delivery_ids": [e["delivery_id"] for e in entries],
            "message_ids": message_ids,
            "outcomes": outcomes,
        }

    def send_queued(self, entry):
        """Gửi lại 1 entry đã có trong queue (retry-runner của
        dispatcher gọi). Trả về outcome của _attempt_entry."""
        bot_id = entry.get("bot_id")
        ids.validate_bot_id(bot_id)
        platform = self.platform_resolver(bot_id)
        if platform not in ("zalo", "telegram"):
            delivery.mark_failed(
                self.root, bot_id, entry.get("delivery_id"),
                ErrorClass.PERMANENT, now=self.now_fn(),
            )
            return {
                "status": "dead",
                "reason": "no_adapter_for_platform",
                "delivery_id": entry.get("delivery_id"),
            }
        token = self._get_token(bot_id)
        if token is None:
            return {"status": "no_token", "delivery_id": entry.get("delivery_id")}
        adapter = self.adapter_factory(bot_id, token)
        return self._attempt_entry(
            bot_id, entry, adapter, self.now_fn(), platform
        )

    def send_typing(self, bot_id, chat_id):
        """Gửi "đang nhập..." best-effort: không delivery, không retry.
        Tôn trọng backoff 429 và limiter (Zalo; Telegram tự giới hạn
        trong adapter và thao tác không qua limiter)."""
        ids.validate_bot_id(bot_id)
        platform = self.platform_resolver(bot_id)
        if platform not in ("zalo", "telegram"):
            return {"status": "skipped_unsupported_platform"}
        now = self.now_fn()
        if self._backoff_active_until(bot_id, now) is not None:
            return {"status": "skipped_backoff"}
        token = self._get_token(bot_id)
        if token is None:
            return {"status": "no_token"}
        adapter = self.adapter_factory(bot_id, token)
        if platform == "zalo":
            self._limiter_wait(bot_id, str(chat_id))
        try:
            result = adapter.send_chat_action(str(chat_id))
        except Exception as exc:  # noqa: BLE001 - typing best-effort
            self.log(
                "sender bot=%s: typing loi class=%s"
                % (bot_id, type(exc).__name__)
            )
            return {"status": "failed"}
        return {"status": "sent" if result.ok else "failed"}
