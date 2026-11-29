"""Đầu nối gửi Zalo (phía Muse) — ``02`` §3, DESIGN §7.

Dùng transport + bảng phân loại dùng chung (``shared.zalo_client``,
``shared.zalo_errors``) với ``direction="send"``. CHỈ đầu nối này (phía
Muse) mới chứa tên method gửi — code phía PC CẤM có chuỗi này (D17).

Luật gửi Zalo (02 §3):

- Giới hạn 2000 ký tự/tin; đếm THẬN TRỌNG: emoji = 2 (UC-22, chưa
  kiểm chứng); cắt ở biên an toàn 1900 ký tự (SUY LUẬN); ưu tiên cắt
  ở khoảng trắng. Nối các chunk lại phải ra đúng văn bản gốc.
- ``sendPhoto``: ``photo`` CHỈ là chuỗi URL công khai — ngược lại thì
  từ chối ngay tại chỗ, KHÔNG gọi API.
- ``sendDocument``/``getFile``: không có API (404) -> từ chối ngay.
- ``reply_to_message_id``/``thread_id``: CHƯA KIỂM CHỨNG Zalo có hỗ
  trợ không — bỏ qua 2 trường này và ghi log 1 lần/bot.
- Response gửi có ``message_id`` hay không là CHƯA KIỂM CHỨNG:
  send_log ghi ``message_id`` nếu có, ``null`` nếu không — không giả
  định. Adapter trả kết quả có cấu trúc; Sender ghi send_log.
- Sau gửi lỗi/timeout, Sender PHẢI kiểm tra send_log trước khi gửi
  lại (lần đầu có thể đã tới) — adapter chỉ thực hiện 1 lần gọi, không
  tự retry.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import muse_common  # noqa: F401  (đưa repo root lên sys.path)
from shared import zalo_client, zalo_errors
from shared.errors import ErrorClass

SAFE_CHUNK_LIMIT = 1900  # SUY LUẬN (02 §3): biên an toàn dưới 2000
HARD_LIMIT = 2000


def _char_weight(char):
    """Trọng số đếm thận trọng của 1 ký tự (UC-22): emoji = 2.

    Heuristic (ghi rõ, chưa kiểm chứng): ký tự ngoài mặt phẳng BMP
    (mặt cười, biểu tượng...) = 2; khối Dingbats/Misc Symbols
    U+2600–U+27BF = 2; variation selector U+FE0F và ZWJ U+200D = 0
    (chúng chỉ trang trí ký tự trước); còn lại = 1.
    """
    code = ord(char)
    if code in (0xFE0F, 0x200D):
        return 0
    if code > 0xFFFF:
        return 2
    if 0x2600 <= code <= 0x27BF:
        return 2
    return 1


def cautious_len(text):
    """Độ dài đếm thận trọng (emoji = 2) của 1 chuỗi."""
    return sum(_char_weight(ch) for ch in text)


def chunk_text(text, limit=SAFE_CHUNK_LIMIT):
    """Cắt văn bản thành các chunk, mỗi chunk có cautious_len <= limit.

    Ưu tiên cắt ở khoảng trắng (khoảng trắng ở cuối chunk trước — nối
    các chunk lại ra đúng văn bản gốc). Từ đơn dài hơn limit thì cắt
    cứng. Văn bản rỗng -> []. Văn bản vừa 1 chunk -> [text].
    """
    if not text:
        return []
    if cautious_len(text) <= limit:
        return [text]
    chunks = []
    rest = text
    while rest:
        if cautious_len(rest) <= limit:
            chunks.append(rest)
            break
        # Tìm vị trí cắt xa nhất mà chunk vẫn <= limit.
        total = 0
        cut = 0
        last_space = -1
        for index, char in enumerate(rest):
            total += _char_weight(char)
            if total > limit:
                break
            cut = index + 1
            if char in (" ", "\n", "\t"):
                last_space = index
        if cut == 0:
            # 1 ký tự đầu đã vượt limit (không xảy ra với limit >= 2,
            # nhưng phòng thủ): lấy 1 ký tự để tiến lên.
            cut = 1
        if last_space > 0:
            # Cắt sau khoảng trắng: khoảng trắng ở cuối chunk trước.
            cut = last_space + 1
        chunks.append(rest[:cut])
        rest = rest[cut:]
    return chunks


@dataclass
class SendResult:
    """Kết quả có cấu trúc của 1 lần gọi gửi."""

    ok: bool
    error_class: ErrorClass | None = None
    message_id: str | None = None
    quota_suspect: bool = False
    signal: str = ""
    http_status: int | None = None
    local_rejection: bool = False  # True: từ chối tại chỗ, không gọi API
    detail: dict = field(default_factory=dict)


def _extract_message_id(body):
    """Lấy message_id từ body response gửi, hoặc None (không giả định).

    Dạng đã biết: {"ok": true, "result": {"message_id": "..."}}.
    Dạng {"result": true} hoặc thiếu result -> None.
    """
    if not isinstance(body, dict):
        return None
    result = body.get("result")
    if isinstance(result, dict):
        value = result.get("message_id")
        return str(value) if value is not None else None
    return None


def _default_log(message):
    print(message, flush=True)


class ZaloSendAdapter:
    """Đầu nối gửi cho 1 bot Zalo: giữ base_url + token + bot_id.

    ``log_fn`` nhận thông điệp vận hành (không nội dung tin, không
    token). Token không bao giờ xuất hiện trong log/lỗi trả về.
    """

    def __init__(self, base_url, token, bot_id, timeout=30, log_fn=None):
        if not base_url or not isinstance(base_url, str):
            raise ValueError("base_url bắt buộc phải có")
        if not token or not isinstance(token, str):
            raise ValueError("token bắt buộc phải có")
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.bot_id = bot_id
        self.timeout = timeout
        self.log = log_fn or _default_log
        self._reply_notice_logged = False

    def chunk_text(self, text, limit=SAFE_CHUNK_LIMIT):
        """Cắt văn bản theo luật Zalo (để Sender chunk trước khi ghi
        delivery — mỗi chunk là 1 dòng delivery riêng)."""
        return chunk_text(text, limit=limit)

    def _note_reply_ignored(self, reply_to_message_id, thread_id):
        # CHƯA KIỂM CHỨNG: bỏ qua + ghi log 1 lần/bot, không bịa tham số.
        if reply_to_message_id is None and thread_id is None:
            return
        if self._reply_notice_logged:
            return
        self._reply_notice_logged = True
        self.log(
            "zalo_send bot=%s: reply_to/thread_id bi bo qua "
            "(chua kiem chung Zalo co ho tro)" % self.bot_id
        )

    def _call(self, method, payload):
        response = zalo_client.call_api(
            self.base_url, self._token, method, payload, timeout=self.timeout
        )
        classification = zalo_errors.classify_response(response, direction="send")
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
            quota_suspect=classification.quota_suspect,
            signal=classification.signal,
            http_status=response.get("http_status"),
        )

    def send_message(self, chat_id, text, reply_to_message_id=None,
                     thread_id=None):
        """Gửi 1 tin text (1 lần gọi API). Caller phải chunk trước
        bằng :meth:`chunk_text` — adapter không tự cắt (để Sender ghi
        delivery theo từng chunk)."""
        self._note_reply_ignored(reply_to_message_id, thread_id)
        return self._call(
            "sendMessage", {"chat_id": str(chat_id), "text": text}
        )

    def send_chat_action(self, chat_id, action="typing"):
        """Gửi "đang nhập..." (sendChatAction)."""
        return self._call(
            "sendChatAction", {"chat_id": str(chat_id), "action": action}
        )

    def send_photo(self, chat_id, file_url, caption=None,
                   reply_to_message_id=None, thread_id=None):
        """Gửi ảnh bằng URL công khai. ``file_url`` không phải URL
        http(s) -> từ chối ngay tại chỗ (PERMANENT), KHÔNG gọi API."""
        self._note_reply_ignored(reply_to_message_id, thread_id)
        if not isinstance(file_url, str) or not (
            file_url.startswith("http://") or file_url.startswith("https://")
        ):
            return SendResult(
                ok=False,
                error_class=ErrorClass.PERMANENT,
                signal="photo_not_public_url",
                local_rejection=True,
                detail={"reason": "sendPhoto chi chap nhan URL cong khai"},
            )
        payload = {"chat_id": str(chat_id), "photo": file_url}
        if caption is not None:
            payload["caption"] = caption
        return self._call("sendPhoto", payload)

    def send_document(self, chat_id, file_url=None, local_path=None, **_kwargs):
        """sendDocument KHÔNG có API (404) -> từ chối ngay tại chỗ,
        KHÔNG gọi API. Muốn "trả file": upload lấy URL rồi gửi link
        qua sendMessage (do Sender/worker lo bước upload)."""
        del chat_id, file_url, local_path
        return SendResult(
            ok=False,
            error_class=ErrorClass.PERMANENT,
            signal="no_document_api",
            local_rejection=True,
            detail={"reason": "Zalo khong co API gui file"},
        )
