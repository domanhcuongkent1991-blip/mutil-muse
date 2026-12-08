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

## 1.5.0 — 08/12/2026

- Xóa mềm truyện Toà soạn (thiết kế đã kiểm chứng ĐẠT ngày
  08/12/2026): nút "Xóa truyện" cuối trang chi tiết → trang xác
  nhận riêng (lý do bắt buộc + checkbox) → truyện ẩn khỏi danh
  sách, việc/file/sổ còn nguyên, khôi phục ở mục "Đã xóa" hoặc
  trang chi tiết khi mở link trực tiếp. Chặn xóa khi truyện qua
  cổng C hoặc có file FINAL đã vào sổ mã băm hợp lệ (file FINAL
  chưa vào sổ thì không chặn); khôi phục không kiểm FINAL; việc
  mẹ đã xóa hẳn thì mục đã xóa thành mồ côi, gỡ bằng nút "Gỡ khỏi
  danh sách". Tạo truyện mới trùng slug đang bị xóa → 409.
  Đồng bộ phía Muse hoãn sang gói sau: việc của truyện đã xóa
  vẫn chạy tiếp phía Muse trong gói này (hành vi có chủ ý).
  Chưa đẩy GitHub khi viết mục này.

## 1.4.0 — 07/12/2026

- Sửa/xóa việc Toà soạn: sửa trực tiếp tiêu đề/nội dung/hạn
  (giữ slug và mã việc), xóa mềm việc rồi mới được xóa hẳn
  (xác nhận 2 lớp), khóa FINAL chặn xóa việc. Code xong ngày
  07/12/2026, giữ chưa đẩy chờ duyệt đẩy gộp cùng gói 1.5.0.

## 1.3.4 — 07/12/2026

- Sửa nhãn thanh đáy mobile gãy 2 dòng (quyết chủ nhân 17:59 ngày
  07/12/2026): rút gap `.bottomnav` 4px xuống 2px và padding
  `.bottom-link` 6px 2px xuống 4px 1px; giả lập Chromium vẫn gãy
  nên giảm font xuống 10px chỉ ở màn ≤360px. Kết quả đo bằng
  Chromium thật: ở 360px cả 6 nhãn vừa 1 dòng, huy hiệu số không
  che chữ, chiều cao thanh đáy giữ 66px; ở 390px "Cảnh báo" hết
  gãy, "Trung tâm" vẫn gãy 2 dòng (thiếu ~1,3px ở 12px). Bước 3
  (tự quyết 18:17 ngày 07/12/2026, chủ nhân cho phép test thử +
  tự quyết): giảm font xuống 11px ở màn ≤390px; đo lại bằng
  Chromium thật (phông Liberation, tương đương Roboto trên điện
  thoại): ở 390px cả 6 nhãn vừa 1 dòng ("Trung tâm" 11px ~53,2px
  < ngân sách 56,7px), huy hiệu không che chữ, thanh đáy giữ
  66px, không tràn ngang. Lưu ý: phông Noto Sans trên máy ảo
  (rộng hơn Roboto ~1px) thì "Trung tâm" ở 390px vẫn 2 dòng;
  điện thoại thật là vòng phán quyết cuối.

## 1.3.3 — 07/12/2026

- Sửa lỗi biểu mẫu Ý tưởng mới chặn truyện dài: ô "Quy mô dự kiến
  (số chương)" trước đây giới hạn tối đa 16 — chủ nhân nhập 120
  chương bị trình duyệt chặn ("Giá trị phải nhỏ hơn hoặc bằng 16").
  Nay giới hạn kỹ thuật của biểu mẫu nâng lên 200 chương, sửa cả
  hai phía cùng một nguồn chuẩn duy nhất `MAX_CHAPTERS = 200`
  (`pc/center/toa_soan_reader.py`): form HTML (`max="200"`, nhãn
  "tối đa 200") và kiểm tra phía máy chủ (nhận 1–200, từ chối 201
  trở lên). Đây chỉ là bỏ giới hạn kỹ thuật trong biểu mẫu, không
  đổi chuẩn chung của quy trình Toà soạn (ngoại lệ
  ma-dao-vi-mach-100 được 100 chương vẫn giữ nguyên).

## 1.3.2 — 07/12/2026

- Sửa lỗi 1 mobile: form chat dính đáy trên mobile khi có phông
  nền bị nền kính trong suốt làm chữ/tin phía sau lộ mờ qua form.
  Nay form có nền đặc `var(--page)` (đúng giá trị nền trang khi có
  phông nền) kèm viền trên và bóng hướng lên qua token mới
  `--shadow-top`; chỉ áp mobile (<=699px). Không đổi DOM/JS, không
  đụng lỗi L1.
- Sửa lỗi 2 mobile: thanh đáy mobile thêm mục Toà soạn thành 6 mục
  (Tất cả / Trung tâm / Chat / Cảnh báo / Toà soạn / Khác), mục
  Toà soạn có huy hiệu chờ riêng, mục Khác chỉ sáng khi ở trang
  ngoài 5 mục đầu; nhãn thu xuống 11px ở màn <=360px. (Nhãn
  "Trung tâm"/"Cảnh báo" vẫn có thể gãy 2 dòng ở 360px/390px theo
  đo giả lập — chữ không bị cắt; hướng xử lý diện mạo chờ chủ nhân
  chốt.)

## 1.3.1 — 07/12/2026

- Sửa lỗi M1 module Toà soạn: hướng brief trong file nháp bị
  ngược — `split_brief` coi phần trước dòng phân cách là truyện
  và phần sau là brief, trong khi quy trình Toà soạn và skill
  viết chương chốt brief đặt ĐẦU file, truyện ở SAU dòng phân
  cách. Nay tách đúng hướng: brief trước, truyện sau; file
  không có dòng phân cách thì toàn bộ là truyện; file chỉ có
  brief thì truyện rỗng. Điều kiện khóa 6 (FINAL khớp bản nháp
  đã kiểm sau khi tách brief) nhờ đó tính đúng với file nháp
  thật. Thiết kế giai đoạn 3 v0.2 §3.3/§3.4 sửa theo hướng mới.

## 1.3.0 — 06/12/2026

- Module Toà soạn bản đầu: trang danh sách truyện, chi tiết
  truyện (3 cổng duyệt, bảng chương, sổ liên tục, điểm tắc),
  trang đọc chương và biểu mẫu Ý tưởng mới tạo việc giao tổng
  biên; mục Toà soạn trong điều hướng kèm huy hiệu cổng đang
  chờ chủ nhân. Bảo vệ dữ liệu truyện: bản chốt đã khóa không
  xóa được, truyện đã nhận diện được miễn lưu trữ việc đã đóng
  và dọn kho, đặt lại dữ liệu bị chặn khi còn dữ liệu truyện.

## 1.2.2 — 04/12/2026

- Thanh trên hiện "Mutil Agent · <phiên bản>" ở mọi màn hình,
  kể cả điện thoại khoảng 390px (chủ nhân xem trên điện thoại
  không thấy tên và phiên bản trên dashboard vì phiên bản chỉ
  ở cuối trang Cài đặt); chữ thu nhỏ ở màn hẹp thay vì bị cắt,
  nút bấm xuống dòng theo flex-wrap nên không bị che. Dòng
  phiên bản cuối trang Cài đặt giữ nguyên. Nền code trước
  chuyến: `releases` `700f7400…`.

## 1.2.1 — 04/12/2026

- Chuyến dọn test phạm vi PC: test cũ trỏ đường máy phía Muse
  chuyển sang đường tương đối và bỏ qua có lý do khi cây đích
  thiếu module/file phụ thuộc; assertion sweep của test cải tiến
  suy ra từ hằng số dispatcher hiện hành. Không đổi hành vi
  đang chạy. Nền code trước chuyến: `releases` `5f85244a…`.

## 1.2.0 — 04/12/2026

- Bậc 0 mở rộng hệ thống (chuẩn bị cho 10 tài khoản, 10 bot
  Zalo, 10 bot Telegram): hàng đợi gửi trung tâm giãn nhịp
  2,1 giây/dòng và chờ đúng thời gian receiver yêu cầu khi bị
  giới hạn tốc độ, hết tự gây lỗi 429; dòng "đang trả lời"
  quá 10 giây bị bỏ, không chặn tin thật.
- Quota Zalo: cảnh báo 1 lần/tháng khi đã dùng hoặc dự phóng
  cuối tháng chạm 80% hạn (thẻ bot hiện thêm dự phóng); hạn
  hiệu lực chỉnh được theo bot khi nhiều bot dùng chung một
  tài khoản Zalo.
- Ngân sách token/lượt thức: đếm theo từng bot và theo tài
  khoản trung tâm, cảnh báo 1 lần/ngày khi vượt ngân sách đã
  đặt; chưa đặt số thì chỉ đo, không chặn việc.
- Nền code trước chuyến: commit `releases`
  `486135833ba8bd13ee6bd7fc18b7d3ec59b07ee4` (bản 1.1.1).

## 1.1.1 — 04/12/2026

- Sửa giao diện Chat: bỏ khối ghi chú dưới ô nhập tin nhắn
  (Enter gửi, chỉ gửi tin hỏi, cảnh báo file bí mật, đổi
  phòng mất file) để vùng tin nhắn rộng và dễ nhìn hơn.
- Nền code trước chuyến: commit `releases`
  `fd2de08a9a8a90a5e05770359377487f08f8ef7a` (bản 1.1.0).

## 1.1.0 — 04/12/2026

- Tính năng mới: kính mờ đen chữ trắng khi có phông nền ảnh.
  Panel lớn trong hơn để hình nền nổi lên, thẻ/bong bóng/bảng
  đậm hơn để chữ rõ; độ đặc phân lớp cố định, không còn bộ
  chọn mức kính (chủ nhân bỏ 04/12/2026 — giá trị kính đã lưu
  cũ bị bỏ qua). Thanh trượt độ nổi là chỗ chỉnh duy nhất:
  100% hình nền nổi hoàn toàn qua kính, lớp kính vẫn giữ độ
  đen tối thiểu để chữ trắng đọc rõ. Độ mờ kính rất nhẹ
  (panel 2px, thẻ 4px, bong bóng 6px) để hình nền hiện rõ,
  nhận ra được hình qua kính.
- Nền code trước chuyến: commit `releases`
  `800107e27a1ea0e8d3a0aed63cbde5df14d62d77` (bản 1.0.0).

## 1.0.0 — 04/12/2026

- Mốc gốc: đặt tên chính thức Mutil Agent; hiển thị tên ở thanh
  trên, trang đăng nhập và tiêu đề trình duyệt; hiện số phiên
  bản ở cuối trang Cài đặt.
- Nền code trước chuyến: commit `releases`
  `84bd7965ae49e19255496eebd6ee0de24729e2e1` (chuyến dọn test).
