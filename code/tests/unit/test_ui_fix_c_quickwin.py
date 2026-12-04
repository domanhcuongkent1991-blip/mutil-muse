#!/usr/bin/env python3
"""Test quick-win đội SỬA LỖI UI (vòng vá sau audit PC 08:11 ngày 21/11/2026):
padding .cardlink + ghi nợ A6 mục 7-12 vào SO-NO.md.

Chạy bằng: python3 -m unittest tests.unit.test_ui_fix_c_quickwin -v
Chuẩn: unittest, stdlib-only, không socket, không secret thật.
"""

import re
import unittest
from pathlib import Path

from pc.ui.ui_static import APP_CSS

# Phép tính chiều cao .cardlink (test 1):
# - .cardlink kế thừa body: font-size 18px, line-height 1.55
#   (ui_static.py:81) -> chiều cao nội dung = 18 x 1.55 = 27,9 ~ 28px,
#   khớp số đo audit PC (link "Xem trong tab Telegram ->" cao 28px).
# - Padding dọc đã chọn: 7px trên + 7px dưới = 14px.
# - Chiều cao tổng = 28 + 14 = 42px >= 40px (yêu cầu audit >= 32-40px).
#   Chọn 7px thay vì 6px để có 2px biên an toàn trước làm tròn sub-pixel
#   (6px chỉ cho đúng ~40px: 27,9 + 12 = 39,9px).
# - Padding ngang = 0 nên không làm tràn ngang thẻ .card.
BODY_FONT_SIZE_PX = 18
BODY_LINE_HEIGHT = 1.55
CONTENT_HEIGHT_PX = BODY_FONT_SIZE_PX * BODY_LINE_HEIGHT  # 27.9 ~ 28px
MIN_HEIGHT_PX = 40

SO_NO_PATH = Path(__file__).resolve().parents[3] / "multibot-design" / "SO-NO.md"


def setUpModule():
    if not SO_NO_PATH.exists():
        raise unittest.SkipTest(
            "cay dich khong co so no: %s" % SO_NO_PATH)

DEBT_ITEMS = {
    # id: (mô tả cốt lõi phải có trong SO-NO.md, mức độ)
    "UI-A6-07": ("Phòng: Riêng: muse-chinh", "P2"),
    "UI-A6-08": ("đồng bộ chậm", "P2"),
    "UI-A6-09": ("panel thu gọn", "P2"),
    "UI-A6-10": ("ngày + giờ tuyệt đối", "P2"),
    "UI-A6-11": ("tách module theo tab", "kỹ thuật"),
    "UI-A6-12": ("SSE", "kỹ thuật"),
}


class TestCardlinkPadding(unittest.TestCase):
    def test_cardlink_co_padding_doc_du_chieu_cao(self):
        m = re.search(r"\.cardlink\s*\{([^}]*)\}", APP_CSS)
        self.assertIsNotNone(m, "không tìm thấy rule .cardlink trong APP_CSS")
        rule = m.group(1)
        pm = re.search(r"padding:\s*(\d+)px\s+(\d+)(?:px)?", rule)
        self.assertIsNotNone(pm, ".cardlink thiếu padding (dạng 'Npx Mpx' hoặc 'Npx 0')")
        pad_top = int(pm.group(1))
        pad_side = int(pm.group(2))
        self.assertEqual(pad_side, 0, "padding ngang phải = 0 để không tràn ngang thẻ")
        total = CONTENT_HEIGHT_PX + 2 * pad_top
        self.assertGreaterEqual(
            total, MIN_HEIGHT_PX,
            "chiều cao .cardlink = %.1f + 2x%d = %.1fpx, chưa đạt >= %dpx"
            % (CONTENT_HEIGHT_PX, pad_top, total, MIN_HEIGHT_PX),
        )


class TestSoNoDebtItems(unittest.TestCase):
    def test_so_no_chua_du_6_muc_no_7_den_12(self):
        text = SO_NO_PATH.read_text(encoding="utf-8")
        self.assertIn("audit PC 08:11", text, "thiếu nguồn: báo cáo audit PC 08:11")
        self.assertIn("21/11/2026", text, "thiếu ngày nguồn: 21/11/2026")
        for item_id, (core, level) in DEBT_ITEMS.items():
            with self.subTest(item=item_id):
                self.assertIn(item_id, text, "SO-NO.md thiếu mục nợ %s" % item_id)
                self.assertIn(core, text, "mục %s thiếu mô tả cốt lõi: %s" % (item_id, core))
                self.assertIn(level, text, "mục %s thiếu mức độ: %s" % (item_id, level))

    def test_so_no_khong_ghi_no_muc_6(self):
        # Mục 6 (giữ form lọc ngoài fragment) KHÔNG ghi nợ: đang được xử lý
        # trong vòng này qua lỗi P1 ô tìm kiếm (thành viên khác phụ trách).
        text = SO_NO_PATH.read_text(encoding="utf-8")
        self.assertNotIn("UI-A6-06", text, "mục 6 không được ghi nợ trong vòng này")


if __name__ == "__main__":
    unittest.main()
