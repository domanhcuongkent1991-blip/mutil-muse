"""Dau noi gui Telegram (phia Muse) — ``03`` §4, DESIGN §7.

Dung transport + bang phan loai dung chung (``shared.telegram_client``,
``shared.telegram_errors``) voi ``direction="send"``. CHI dau noi nay
(phia Muse) moi chua ten method gui — code phia PC CAM co chuoi nay
(D17).

Luat gui Telegram (03 §4):

- Gioi han 4096 ky tu/tin; dem theo don vi UTF-16 (moi ky tu ngoai
  BMP = 2 don vi — CHUA KIEM CHUNG cach Telegram dem, cat than trong
  o 4000 don vi); uu tien cat o khoang trang. Noi cac chunk lai phai
  ra dung van ban goc. Caller (Sender) chunk truoc khi ghi delivery.
- Caption toi da 1024 don vi UTF-16: dai hon thi cat con 1023 don vi
  + "…" (tong 1024, van trong gioi han) + ghi log; KHONG chunk caption.
- Anh toi da 10MB; document/video toi da 50MB (tai lieu chinh thuc).
  Qua gioi han -> tu choi vinh vien tai cho, noi ro, khong queue,
  khong retry mu. Gui bang URL: gioi han tai cua Telegram (ghi 20MB
  — CHUA KIEM CHUNG chinh xac) khong kiem tra duoc truoc khi gui.
- ``sendVideo`` kem ``supports_streaming=true``.
- ``parse_mode`` mac dinh khong dung; quyet rieng tung bot qua cau
  hinh (truong ``parse_mode``), adapter chi them vao payload khi da
  cau hinh.
- D6: CAM ban phim inline / nut callback — adapter khong bao gio gui
  kem ban phim hay truong markup tra loi nao trong payload; CAM bat
  phat song tra phi (co bao cho phep phat song tra phi khong bao gio
  xuat hien trong code gui). Test rao chan quet chuoi cam nay.
- ``reply_to_message_id``/``thread_id`` (message_thread_id) duoc
  chuyen tiep dung (khac Zalo: Zalo bo qua 2 truong nay).
- 3 tang gioi han (chinh thuc): toan bot ~30 tin/giay, theo chat ~1
  tin/giay, theo nhom ~20 tin/phut. Dau noi ap ca 3 tang, rieng tung
  bot, bang token bucket luu ben (SUY LUAN ve co che bucket). Chat
  nhom nhan dien bang chat_id am (quy uoc cua Telegram). Vuot thoi
  gian cho toi da thi tra RATE_LIMITED de Sender retry theo lich
  delivery thay vi treo chu ky hook.
- Cache ``file_id``: rieng tung bot, khoa ``(kind, sha256_noi_dung)``
  — ``file_id`` KHONG chuyen duoc giua cac bot. Gui lai noi dung
  giong het thi dung ``file_id`` da cache thay vi upload lai.
- Response gui co ``message_id``: lay tu ``result.message_id`` (dang
  da biet cua Telegram); thieu thi None, khong gia dinh.
- Sau gui loi/timeout, Sender PHAI kiem tra send_log truoc khi gui
  lai (lan dau co the da toi) — adapter chi thuc hien 1 lan goi,
  khong tu retry.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

import muse_common  # noqa: F401  (dua repo root len sys.path)
from muse_common import atomic_write_json, read_json
from shared import telegram_client, telegram_errors
from shared.errors import ErrorClass

CHUNK_LIMIT = 4000  # don vi UTF-16; gioi han cung 4096 (03 §4).
HARD_LIMIT = 4096
CAPTION_LIMIT = 1024  # don vi UTF-16, tinh ca dau "…" khi cat.
PHOTO_MAX_BYTES = 10 * 1024 * 1024
DOCUMENT_MAX_BYTES = 50 * 1024 * 1024
VIDEO_MAX_BYTES = 50 * 1024 * 1024

# Limiter 3 tang (03 §4): token bucket, toc do nap + suc chua.
BOT_RATE_PER_SECOND = 30.0
BOT_BURST = 30.0
CHAT_RATE_PER_SECOND = 1.0
CHAT_BURST = 1.0
GROUP_RATE_PER_SECOND = 20.0 / 60.0
GROUP_BURST = 20.0
# Cho toi da cho 1 lan gui (SUY LUAN): vuot qua thi tra RATE_LIMITED
# de Sender retry theo lich thay vi treo chu ky hook.
LIMITER_MAX_WAIT_SECONDS = 5.0
LIMITER_STATE_FILE = "telegram_limiter.json"
FILE_CACHE_FILE = "telegram_file_cache.json"
MAX_CHAT_BUCKETS = 1000
MAX_CACHE_ENTRIES = 500


def _char_units(char):
    """So don vi UTF-16 cua 1 ky tu: ngoai BMP = 2, con lai = 1."""
    return 2 if ord(char) > 0xFFFF else 1


def utf16_len(text):
    """Do dai theo don vi UTF-16 cua 1 chuoi."""
    return sum(_char_units(ch) for ch in text)


def chunk_text(text, limit=CHUNK_LIMIT):
    """Cat van ban thanh cac chunk, moi chunk <= limit don vi UTF-16.

    Uu tien cat o khoang trang (khoang trang o cuoi chunk truoc — noi
    cac chunk lai ra dung van ban goc). Tu don dai hon limit thi cat
    cung. Van ban rong -> []. Van ban vua 1 chunk -> [text].
    """
    if not text:
        return []
    if utf16_len(text) <= limit:
        return [text]
    chunks = []
    rest = text
    while rest:
        if utf16_len(rest) <= limit:
            chunks.append(rest)
            break
        total = 0
        cut = 0
        last_space = -1
        for index, char in enumerate(rest):
            total += _char_units(char)
            if total > limit:
                break
            cut = index + 1
            if char in (" ", "\n", "\t"):
                last_space = index
        if cut == 0:
            cut = 1
        if last_space > 0:
            cut = last_space + 1
        chunks.append(rest[:cut])
        rest = rest[cut:]
    return chunks


def truncate_caption(caption, limit=CAPTION_LIMIT):
    """Cat caption ve <= limit don vi UTF-16, them "…" neu da cat.

    Tra ve (caption_moi, da_cat). Cat con limit-1 don vi roi them "…"
    de tong van trong gioi han.
    """
    if caption is None:
        return None, False
    if utf16_len(caption) <= limit:
        return caption, False
    budget = max(limit - 1, 0)
    total = 0
    cut = 0
    for index, char in enumerate(caption):
        total += _char_units(char)
        if total > budget:
            break
        cut = index + 1
    return caption[:cut] + "…", True


@dataclass
class SendResult:
    """Ket qua co cau truc cua 1 lan goi gui."""

    ok: bool
    error_class: ErrorClass | None = None
    message_id: str | None = None
    quota_suspect: bool = False  # Telegram khong co quota: luon False.
    signal: str = ""
    http_status: int | None = None
    local_rejection: bool = False  # True: tu choi tai cho, khong goi API
    retry_after: int | None = None  # giay, tu parameters.retry_after (429)
    migrate_to_chat_id: str | None = None  # tu parameters (400 migrate)
    detail: dict = field(default_factory=dict)


def _extract_message_id(body):
    """Lay message_id tu body response gui, hoac None (khong gia dinh)."""
    if not isinstance(body, dict):
        return None
    result = body.get("result")
    if isinstance(result, dict):
        value = result.get("message_id")
        return str(value) if value is not None else None
    return None


def _extract_file_id(body, kind):
    """Lay file_id cua media vua gui thanh cong (de cache)."""
    if not isinstance(body, dict):
        return None
    result = body.get("result")
    if not isinstance(result, dict):
        return None
    if kind == "photo":
        sizes = result.get("photo")
        if isinstance(sizes, list) and sizes:
            last = sizes[-1]
            if isinstance(last, dict):
                file_id = last.get("file_id")
                return file_id if isinstance(file_id, str) else None
        return None
    media = result.get(kind)
    if isinstance(media, dict):
        file_id = media.get("file_id")
        return file_id if isinstance(file_id, str) else None
    return None


def _default_log(message):
    print(message, flush=True)


def _is_group_chat(chat_id):
    """True neu chat_id am (quy uoc Telegram: nhom/sieunhom/kênh co
    id am)."""
    text = str(chat_id)
    return text.startswith("-")


class TelegramLimiter:
    """Token bucket 3 tang, luu ben theo bot (03 §4).

    Trang thai luu trong 1 file JSON (tmp+rename) de song qua cac chu
    ky hook. ``state_path=None`` thi chi giu trong bo nho (test).
    """

    def __init__(self, state_path=None, now_fn=None, sleep_fn=None):
        self.state_path = Path(state_path) if state_path is not None else None
        self._now_fn = now_fn
        self._sleep_fn = sleep_fn
        self._state = self._load()

    def _load(self):
        if self.state_path is None:
            return {}
        data = read_json(self.state_path)
        return data if isinstance(data, dict) else {}

    def _save(self):
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.state_path, self._state)

    def _now(self):
        if self._now_fn is not None:
            return self._now_fn()
        import time

        return time.time()

    def _refill(self, bucket, rate, capacity, now):
        tokens = bucket.get("tokens")
        updated = bucket.get("updated")
        if not isinstance(tokens, (int, float)):
            tokens = capacity
        if not isinstance(updated, (int, float)):
            updated = now
        tokens = min(capacity, tokens + max(0.0, now - updated) * rate)
        return {"tokens": tokens, "updated": now}

    def _wait_for(self, bucket, rate, capacity, now):
        """So giay phai cho de bucket co du 1 token (0 neu du ngay)."""
        filled = self._refill(bucket, rate, capacity, now)
        if filled["tokens"] >= 1.0:
            return 0.0
        return (1.0 - filled["tokens"]) / rate

    def acquire(self, chat_id):
        """Lay 1 luot gui qua ca 3 tang. Tra True neu lay duoc (da cho
        neu can, toi da LIMITER_MAX_WAIT_SECONDS); False neu can cho
        lau hon — caller tra RATE_LIMITED de retry sau."""
        import time

        sleep_fn = self._sleep_fn or time.sleep
        now = self._now()
        chat_key = str(chat_id)
        bot_bucket = self._state.get("bot")
        if not isinstance(bot_bucket, dict):
            bot_bucket = {}
        chats = self._state.get("chats")
        if not isinstance(chats, dict):
            chats = {}
        chat_bucket = chats.get(chat_key)
        if not isinstance(chat_bucket, dict):
            chat_bucket = {}
        groups = self._state.get("groups")
        if not isinstance(groups, dict):
            groups = {}
        if _is_group_chat(chat_id):
            group_bucket = groups.get(chat_key)
            if not isinstance(group_bucket, dict):
                group_bucket = {}
        else:
            group_bucket = None

        wait = max(
            self._wait_for(bot_bucket, BOT_RATE_PER_SECOND, BOT_BURST, now),
            self._wait_for(chat_bucket, CHAT_RATE_PER_SECOND, CHAT_BURST, now),
        )
        if group_bucket is not None:
            wait = max(
                wait,
                self._wait_for(
                    group_bucket, GROUP_RATE_PER_SECOND, GROUP_BURST, now
                ),
            )
        if wait > LIMITER_MAX_WAIT_SECONDS:
            return False
        if wait > 0:
            sleep_fn(wait)
            now = self._now()

        bot_bucket = self._refill(bot_bucket, BOT_RATE_PER_SECOND, BOT_BURST, now)
        bot_bucket["tokens"] -= 1.0
        chat_bucket = self._refill(
            chat_bucket, CHAT_RATE_PER_SECOND, CHAT_BURST, now)
        chat_bucket["tokens"] -= 1.0
        self._state["bot"] = bot_bucket
        chats[chat_key] = chat_bucket
        if group_bucket is not None:
            group_bucket = self._refill(
                group_bucket, GROUP_RATE_PER_SECOND, GROUP_BURST, now)
            group_bucket["tokens"] -= 1.0
            groups[chat_key] = group_bucket
            self._state["groups"] = groups
        # Cat tia bucket cu: giu toi da MAX_CHAT_BUCKETS chat (xoa
        # bucket lau khong dung nhat).
        if len(chats) > MAX_CHAT_BUCKETS:
            oldest = sorted(
                chats.items(), key=lambda kv: kv[1].get("updated", 0)
            )
            for key, _bucket in oldest[: len(chats) - MAX_CHAT_BUCKETS]:
                chats.pop(key, None)
                groups.pop(key, None)
        self._state["chats"] = chats
        self._save()
        return True


class FileIdCache:
    """Cache file_id theo (kind, sha256 noi dung), rieng tung bot.

    ``state_path=None`` thi chi giu trong bo nho (test).
    """

    def __init__(self, state_path=None):
        self.state_path = Path(state_path) if state_path is not None else None
        self._entries = self._load()

    def _load(self):
        if self.state_path is None:
            return {}
        data = read_json(self.state_path)
        if not isinstance(data, dict):
            return {}
        entries = data.get("entries")
        return entries if isinstance(entries, dict) else {}

    def _save(self):
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.state_path, {"entries": self._entries})

    def get(self, kind, digest):
        entry = self._entries.get("%s:%s" % (kind, digest))
        if isinstance(entry, dict):
            file_id = entry.get("file_id")
            if isinstance(file_id, str) and file_id:
                return file_id
        return None

    def put(self, kind, digest, file_id):
        key = "%s:%s" % (kind, digest)
        self._entries[key] = {"file_id": file_id}
        if len(self._entries) > MAX_CACHE_ENTRIES:
            oldest = list(self._entries.keys())[: len(self._entries) - MAX_CACHE_ENTRIES]
            for key in oldest:
                self._entries.pop(key, None)
        self._save()


class TelegramSendAdapter:
    """Dau noi gui cho 1 bot Telegram: giu base_url + token + bot_id.

    ``state_dir``: thu muc luu ben limiter + cache file_id (khuyen
    dung ``delivery/<bot_id>/``); None thi chi giu trong bo nho.
    ``parse_mode``: None (mac dinh) hoac che do dinh dang cua bot nay.
    ``call_api_fn``/``multipart_fn`` tiem vao de test khong can mang.
    Token khong bao gio xuat hien trong log/loi tra ve.
    """

    def __init__(self, base_url, token, bot_id, timeout=30, log_fn=None,
                 state_dir=None, parse_mode=None, call_api_fn=None,
                 multipart_fn=None, now_fn=None, sleep_fn=None):
        if not base_url or not isinstance(base_url, str):
            raise ValueError("base_url bat buoc phai co")
        if not token or not isinstance(token, str):
            raise ValueError("token bat buoc phai co")
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.bot_id = bot_id
        self.timeout = timeout
        self.log = log_fn or _default_log
        self.parse_mode = parse_mode
        self._call_api = call_api_fn or telegram_client.call_api
        self._multipart = multipart_fn or telegram_client.call_api_multipart
        state_dir = Path(state_dir) if state_dir is not None else None
        limiter_path = (
            state_dir / LIMITER_STATE_FILE if state_dir is not None else None
        )
        cache_path = (
            state_dir / FILE_CACHE_FILE if state_dir is not None else None
        )
        self.limiter = TelegramLimiter(
            limiter_path, now_fn=now_fn, sleep_fn=sleep_fn)
        self.file_cache = FileIdCache(cache_path)

    def chunk_text(self, text, limit=CHUNK_LIMIT):
        """Cat van ban theo luat Telegram (de Sender chunk truoc khi
        ghi delivery — moi chunk la 1 dong delivery rieng)."""
        return chunk_text(text, limit=limit)

    # -- goi API ------------------------------------------------------

    def _result_from_response(self, response):
        classification = telegram_errors.classify_response(
            response, direction="send")
        if classification.is_success:
            return SendResult(
                ok=True,
                message_id=_extract_message_id(response.get("body")),
                signal=classification.signal,
                http_status=response.get("http_status"),
            )
        return SendResult(
            ok=False,
            error_class=classification.error_class,
            message_id=None,
            quota_suspect=False,
            signal=classification.signal,
            http_status=response.get("http_status"),
            retry_after=classification.retry_after,
            migrate_to_chat_id=classification.migrate_to_chat_id,
        )

    def _call(self, method, payload):
        response = self._call_api(
            self.base_url, self._token, method, payload, timeout=self.timeout
        )
        return self._result_from_response(response), response

    def _base_payload(self, chat_id, reply_to_message_id, thread_id):
        payload = {"chat_id": str(chat_id)}
        reply_to = _coerce_int_id(reply_to_message_id)
        if reply_to is not None:
            payload["reply_to_message_id"] = reply_to
        thread = _coerce_int_id(thread_id)
        if thread is not None:
            payload["message_thread_id"] = thread
        return payload

    # -- tin text / thao tac ------------------------------------------

    def send_message(self, chat_id, text, reply_to_message_id=None,
                     thread_id=None):
        """Gui 1 tin text (1 lan goi API). Caller phai chunk truoc
        bang :meth:`chunk_text` — adapter khong tu cat (de Sender ghi
        delivery theo tung chunk)."""
        if not self.limiter.acquire(chat_id):
            return SendResult(
                ok=False,
                error_class=ErrorClass.RATE_LIMITED,
                signal="limiter_wait_exceeded",
                local_rejection=True,
                detail={"reason": "cho limiter qua %ss" % LIMITER_MAX_WAIT_SECONDS},
            )
        payload = self._base_payload(chat_id, reply_to_message_id, thread_id)
        payload["text"] = text
        if self.parse_mode:
            payload["parse_mode"] = self.parse_mode
        result, _response = self._call("sendMessage", payload)
        return result

    def send_chat_action(self, chat_id, action="typing"):
        """Gui "dang nhap..." — best-effort, khong qua limiter (thao
        tac khong phai tin nhan; 429 thi caller bo qua)."""
        result, _response = self._call(
            "sendChatAction", {"chat_id": str(chat_id), "action": action}
        )
        return result

    # -- media ---------------------------------------------------------

    def _prepare_caption(self, caption):
        if caption is None:
            return None
        trimmed, was_cut = truncate_caption(caption)
        if was_cut:
            self.log(
                "telegram_send bot=%s: caption dai qua 1024 don vi, "
                "da cat + '…'" % self.bot_id
            )
        return trimmed

    def _local_file(self, local_path, max_bytes, kind_label):
        """Doc + kiem tra file dia: tra (bytes, digest, error_result)."""
        try:
            size = os.path.getsize(local_path)
        except OSError:
            return None, None, SendResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                signal="local_file_missing",
                local_rejection=True,
                detail={"reason": "khong doc duoc file dia"},
            )
        if size > max_bytes:
            return None, None, SendResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                signal="file_too_large",
                local_rejection=True,
                detail={
                    "reason": "%s %d bytes vuot gioi han %d bytes"
                    % (kind_label, size, max_bytes),
                    "size": size,
                    "limit": max_bytes,
                },
            )
        try:
            with open(local_path, "rb") as handle:
                content = handle.read()
        except OSError:
            return None, None, SendResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                signal="local_file_missing",
                local_rejection=True,
                detail={"reason": "khong doc duoc file dia"},
            )
        digest = hashlib.sha256(content).hexdigest()
        return content, digest, None

    def _send_media(self, kind, method, file_field, max_bytes, chat_id,
                    caption=None, local_path=None, file_url=None,
                    file_id=None, reply_to_message_id=None, thread_id=None):
        """Gui media: uu tien file_id cache -> local_path (multipart,
        co cache) -> file_url. Tra SendResult."""
        caption = self._prepare_caption(caption)
        if not self.limiter.acquire(chat_id):
            return SendResult(
                ok=False,
                error_class=ErrorClass.RATE_LIMITED,
                signal="limiter_wait_exceeded",
                local_rejection=True,
                detail={"reason": "cho limiter qua %ss" % LIMITER_MAX_WAIT_SECONDS},
            )
        payload = self._base_payload(chat_id, reply_to_message_id, thread_id)
        if caption is not None:
            payload["caption"] = caption
        if self.parse_mode:
            payload["parse_mode"] = self.parse_mode
        if kind == "video":
            payload["supports_streaming"] = True

        # 1. file_id goi thang (da cache, dung bot nay).
        if isinstance(file_id, str) and file_id:
            payload[file_field] = file_id
            result, _response = self._call(method, payload)
            return result
        # 2. file tren dia: thu cache truoc, khong co thi upload.
        if local_path:
            _content, digest, error = self._local_file(
                local_path, max_bytes, kind)
            if error is not None:
                return error
            cached = self.file_cache.get(kind, digest)
            if cached:
                payload[file_field] = cached
                result, _response = self._call(method, payload)
                return result
            fields = {
                key: (_json_bool(value) if isinstance(value, bool) else str(value))
                for key, value in payload.items()
            }
            response = self._multipart(
                self.base_url, self._token, method, fields, file_field,
                local_path, timeout=max(self.timeout, 60),
            )
            result = self._result_from_response(response)
            if result.ok:
                new_file_id = _extract_file_id(response.get("body"), kind)
                if new_file_id:
                    self.file_cache.put(kind, digest, new_file_id)
            return result
        # 3. URL cong khai: Telegram tu tai (gioi han tai khong kiem
        # tra duoc truoc — CHUA KIEM CHUNG chinh xac).
        if isinstance(file_url, str) and file_url:
            payload[file_field] = file_url
            result, _response = self._call(method, payload)
            return result
        return SendResult(
            ok=False,
            error_class=ErrorClass.PERMANENT,
            signal="no_media_source",
            local_rejection=True,
            detail={"reason": "thieu file_id/local_path/file_url"},
        )

    def send_photo(self, chat_id, file_url=None, caption=None,
                   local_path=None, file_id=None, reply_to_message_id=None,
                   thread_id=None):
        """Gui anh: file_id cache, file dia (<=10MB, multipart) hoac
        URL cong khai."""
        return self._send_media(
            "photo", "sendPhoto", "photo", PHOTO_MAX_BYTES, chat_id,
            caption=caption, local_path=local_path, file_url=file_url,
            file_id=file_id, reply_to_message_id=reply_to_message_id,
            thread_id=thread_id,
        )

    def send_document(self, chat_id, file_url=None, local_path=None,
                      caption=None, file_id=None, reply_to_message_id=None,
                      thread_id=None, **_kwargs):
        """Gui tai lieu: file_id cache, file dia (<=50MB, multipart)
        hoac URL cong khai."""
        return self._send_media(
            "document", "sendDocument", "document", DOCUMENT_MAX_BYTES,
            chat_id, caption=caption, local_path=local_path,
            file_url=file_url, file_id=file_id,
            reply_to_message_id=reply_to_message_id, thread_id=thread_id,
        )

    def send_video(self, chat_id, file_url=None, local_path=None,
                   caption=None, file_id=None, reply_to_message_id=None,
                   thread_id=None, **_kwargs):
        """Gui video: nhu document (<=50MB) + supports_streaming."""
        return self._send_media(
            "video", "sendVideo", "video", VIDEO_MAX_BYTES, chat_id,
            caption=caption, local_path=local_path, file_url=file_url,
            file_id=file_id, reply_to_message_id=reply_to_message_id,
            thread_id=thread_id,
        )


def _coerce_int_id(value):
    """Ep id tra loi/thread ve int; khong ep duoc thi None (bo qua)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _json_bool(value):
    """Bool thanh chuoi JSON cho multipart ("true"/"false")."""
    return "true" if value else "false"
