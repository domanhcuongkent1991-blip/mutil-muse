"""Tiện ích dùng chung phía Muse (stdlib-only).

Mọi module trong ``muse-side/`` import module này ĐẦU TIÊN: nó đưa thư
mục gốc repo (``multibot-code/``) lên ``sys.path`` để ``from shared
import ...`` chạy được cả khi module được chạy như script lẫn khi được
import từ test (thư mục ``muse-side/`` có gạch ngang nên không phải
package Python).

Quy tắc ghi bền (R4): ghi file kiểu tmp+rename, tmp có tên duy nhất
theo pid+uuid (2 tiến trình không dùng chung 1 tên tmp), fsync trước
khi replace. Log vận hành CẤM chứa nội dung tin nhắn và secret — các
hàm ở đây không bao giờ tự in nội dung.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Asia/Saigon không có giờ mùa hè: UTC+7 cố định là đúng vĩnh viễn.
# Dùng timezone cố định thay vì zoneinfo (máy ảo có thể không có tzdata).
SAIGON_TZ = timezone(timedelta(hours=7))


def now_iso():
    """Giờ hiện tại dạng ISO-8601 kèm múi giờ (giờ địa phương của máy)."""
    return datetime.now().astimezone().isoformat()


def now_epoch():
    """Giờ hiện tại dạng epoch giây (float)."""
    return datetime.now(timezone.utc).timestamp()


def parse_iso(text):
    """Parse ISO-8601 thành datetime có múi giờ; không parse được -> None.

    Chuỗi không kèm múi giờ được hiểu là giờ địa phương (dạng baseline
    cũ); chuỗi kèm 'Z' được hiểu là UTC.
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
        parsed = parsed.astimezone()
    return parsed


def iso_to_epoch(text):
    """ISO-8601 -> epoch giây; không parse được -> None."""
    parsed = parse_iso(text)
    if parsed is None:
        return None
    return parsed.timestamp()


def epoch_to_iso(epoch):
    """Epoch giây -> ISO-8601 (UTC, kèm múi giờ)."""
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def ensure_dir(path):
    """Tạo thư mục (kể cả thư mục cha) nếu chưa có; trả về Path."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _unique_tmp(path):
    path = Path(path)
    return path.with_name(
        ".%s.tmp-%d-%s" % (path.name, os.getpid(), uuid.uuid4().hex[:8])
    )


def atomic_write_bytes(path, data, mode=0o600):
    """Ghi bytes kiểu tmp+rename + fsync. Trả về Path đã ghi."""
    path = Path(path)
    ensure_dir(path.parent)
    tmp = _unique_tmp(path)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)
    return path


def atomic_write_json(path, obj, mode=0o600):
    """Ghi JSON kiểu tmp+rename + fsync (R4). Trả về Path đã ghi."""
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return atomic_write_bytes(path, data, mode=mode)


def append_jsonl(path, obj, mode=0o600):
    """Append 1 dòng JSON vào file .jsonl + fsync (R4).

    (Tin cay 02/12, diem 1) Neu lan ghi truoc bi giet giua chung
    de lai manh cuoi file khong co "\\n" thi ghi them "\\n"
    truoc de co lap manh rach thanh 1 dong hong rieng; dong moi
    khong bi noi vao manh thanh dong hong chung va mat lang le.
    Kiem byte cuoi + ghi trong cung 1 fd O_APPEND: 2 tien trinh
    cung sua duoi rach thi toi da thua 1 dong trong, khong bao
    gio tron 2 dong JSON vao nhau.
    """
    path = Path(path)
    ensure_dir(path.parent)
    existed = path.exists()
    payload = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, mode)
    try:
        size = os.fstat(fd).st_size
        prefix = b""
        if size > 0 and os.pread(fd, 1, size - 1) != b"\n":
            prefix = b"\n"
        data = prefix + payload
        while data:
            written = os.write(fd, data)
            data = data[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    if not existed:
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    return path


def read_json(path):
    """Đọc JSON khoan dung: thiếu/hỏng/không phải JSON -> None."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def read_jsonl(path):
    """Đọc file .jsonl: trả về list các dòng JSON hợp lệ.

    Dòng hỏng bị bỏ qua (đếm vào phần tử thứ hai). File thiếu -> ([], 0).
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return [], 0
    entries = []
    skipped = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except ValueError:
            skipped += 1
    return entries, skipped


def short_id(value):
    """Rút gọn định danh để ghi log: tối đa 8 ký tự (SPEC S6(5))."""
    text = "" if value is None else str(value)
    return text[:8]
