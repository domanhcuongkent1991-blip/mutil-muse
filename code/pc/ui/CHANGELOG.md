# Nhật ký phiên bản Mutil Agent

Số phiên bản hiển thị trên giao diện lấy từ hằng `APP_VERSION`
trong `pc/ui/ui_pages.py`. File này ghi mốc của từng phiên bản để
tra cứu bản đang chạy và đối chiếu khi áp gói.

## Quy tắc tăng số phiên bản

- Số đầu (ví dụ 2.0.0): thay đổi lớn, đổi cách dùng hoặc kiến trúc.
- Số giữa (ví dụ 1.1.0): thêm tính năng mới, không phá cách dùng cũ.
- Số cuối (ví dụ 1.0.1): sửa lỗi, không thêm tính năng.

Mỗi chuyến cập nhật ghi một mục gồm: số phiên bản, ngày, tên
chuyến ngắn và mã commit nhánh `releases` của chuyến đó. Mã
commit của chính chuyến ghi vào hồ sơ chuyến và prompt áp gói
khi đẩy; mục trong file này ghi nền code trước chuyến nếu mã
commit của chuyến chưa có lúc soạn file.

## 1.0.0 — 04/12/2026

- Mốc gốc: đặt tên chính thức Mutil Agent; hiển thị tên ở thanh
  trên, trang đăng nhập và tiêu đề trình duyệt; hiện số phiên
  bản ở cuối trang Cài đặt.
- Nền code trước chuyến: commit `releases`
  `84bd7965ae49e19255496eebd6ee0de24729e2e1` (chuyến dọn test).
