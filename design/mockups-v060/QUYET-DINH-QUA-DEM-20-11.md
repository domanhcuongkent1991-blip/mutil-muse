# Quyết định qua đêm — vòng sửa lớn v0.6.0 (20/11/2026, ~22:30–23:00)

**Căn cứ:** chủ nhân đi ngủ 22:25 ngày 20/11/2026, bàn giao quyền quyết định cho trợ lý; mục tiêu hoàn tất công việc để sáng mai cập nhật code lên máy tính. **Tất cả quyết dưới đây do trợ lý chốt thay theo ủy quyền qua đêm — chủ nhân soát lại sáng 21/11; quyết nào không ưng thì sửa lại, thiết kế/code theo quyết mới.**

Thiết kế v0.6.0 **ĐÃ DUYỆT (ủy quyền qua đêm)** sau khi: thiết kế xong 21:40 → phản biện vòng 1 CHƯA ĐẠT (24 CHẶN/33 NS/29 GC) → sửa vòng 1 xong 22:12 → phản biện lại vòng 2 CHƯA ĐẠT (còn 4 CHẶN/17 NS/5 GC) → sửa vòng 2 xong 22:30 → trợ lý tự kiểm chứng nhẹ 4 điểm chặn (C-01/C-18/C-20/C-25 đều đúng — xem mục cuối file). Không cần phản biện vòng 3 toàn diện (theo đề xuất của báo cáo lần 2).

## Nhóm chặn code

### D1 — C-18: phương án nâng schema v4 (SPEC TT6 (d)–(j)) — CHỐT THEO ĐỀ XUẤT, + chọn hướng rollback
- (d) Thứ tự bắt buộc **PC-trước/Muse-sau** (hoặc cổng kiểm tra phiên bản trước khi outbox gửi v4).
- (e) Tương thích ngược: tin v1–v3 vẫn được chấp nhận ở cả 3 tầng.
- (f) Receiver cũ nhận tin v4: outbox **GIỮ dòng lại (không tiến con trỏ), thử lại chu kỳ sau**; receiver cũ phải từ chối bằng mã tạm thời (503/429) thay vì 400 — tuyệt đối không dùng 400/404/409 cho tin v4 chưa được hỗ trợ.
- (g) Rollback — **chọn hướng (1): phía Muse về bản cũ TRƯỚC (outbox cũ không gửi tin v4 nữa), rồi mới rollback PC.** Không rollback PC trong khi outbox mới vẫn đang gửi tin v4; nếu PC bắt buộc rollback gấp trong khi phía Muse còn mới thì outbox giữ dòng v4 lại theo (f) cho tới khi PC xong.
- (h) Nâng `message_schema_version(room, mentions, has_file, to_account=None)`; điểm gọi `:1638` truyền thêm `to_account`; **giữ nguyên `SCHEMA_VERSION = 1`** (tin hub tự sinh không bao giờ có `to_account` là danh sách).
- (i) Chuẩn hóa `to_account` về danh sách TRƯỚC KHI băm dedupe (dùng `_as_to_account_list()`).
- (j) Trần tối đa 5 ở cả 3 tầng (store + receiver + outbox).

### D2 — C-19: bản điều kiện wake W1–W10 — CHỐT NGUYÊN VĂN NHƯ THIẾT KẾ
10 điều kiện W1–W10 (kind hoi; chưa trả lời; không phải do chính mình gửi; tag rõ/phòng riêng; không phải tin hub tự sinh; chưa sinh việc; vòng chưa chạm 5 lượt; không có worker chat giữ claim phòng — khóa `chat__<phòng>`; chưa vượt cap 2 worker/tài khoản; tài khoản đang tham gia + đang bật thảo luận nếu là tin thảo luận) kèm claim phòng 15 phút + cap 2 worker/tài khoản.

### D3 — Q-V060-48: trường đánh dấu tin hub tự sinh — CHỐT HƯỚNG (a)
Thêm trường `source: "hub"` vào bản ghi tin. Quy tắc mặc định: **thiếu trường `source` = không phải tin hub** (tin cũ không có trường này được coi là tin thường).

### D4 — Q-V060-49: ngưỡng + kênh báo khi chat tắc — CHỐT
Ngưỡng: **tin chờ >3 phút hoặc ≥3 tin/phòng** (khớp ngưỡng D3 đã có cho bot). Kênh báo: **1 dòng mức "cần xem" trong tab Cảnh báo** (không gửi tin nhắn riêng).

### D5 — C-25: fail-closed sau khôi phục toàn bộ `ui-config/` — CHỐT NHƯ THIẾT KẾ
Khôi phục toàn bộ `ui-config/` từ backup → **từ chối xem mã cho tới khi xoay mã** (audit chỉ là best-effort, không phải bằng chứng "chưa từng xem").

### D6 — F18(3) + 6 giá trị con (Q-V060-15/17/18/19/21/26) — CHỐT NGUYÊN VĂN
- Q-V060-15: **1 mật khẩu chung cho tất cả tài khoản**, do agent PC đặt lần đầu bằng CLI trên máy tính.
- Q-V060-17: **bắt buộc "mỗi mã chỉ hiện tối đa 1 lần"**.
- Q-V060-18: tự ẩn sau **30 giây**.
- Q-V060-19: **hiện cả cặp mã cùng lúc** trong 1 lần xem.
- Q-V060-21: **có nút "Sao chép"** kèm câu nhắc xóa bộ nhớ tạm sau khi dán.
- Q-V060-26: quá **24 giờ** chưa xoay → dòng nhắc chuyển màu đỏ + vào tab Cảnh báo mức "nghiêm trọng" + khóa lượt xem mới cho tới khi xoay xong.

**Câu chữ F18(3) DUYỆT NGUYÊN VĂN (ghi vào `SPEC.md` F18 sau ngoại lệ (2) + dẫn chiếu từ `SPEC-TRUNG-TAM.md` TS3):**

> (3) xem mã trong giao diện — chỉ chủ nhân được xem mã lấy tin/đẩy tin của một tài khoản đang tham gia hoặc tạm ngưng, trên trang HTML riêng của giao diện (không qua API/JSON, không qua kênh khác), sau khi nhập đúng mật khẩu xem mã riêng (mật khẩu này khác mật khẩu giao diện; 1 mật khẩu chung cho tất cả tài khoản, do agent PC đặt lần đầu bằng CLI trên máy tính); mỗi mã chỉ được hiện tối đa 1 lần; chỉ hiện cả cặp mã cùng lúc; trang tự ẩn mã sau 30 giây; trang trả về với Cache-Control: no-store, không lưu vào bộ nhớ đệm/lịch sử; có nút Sao chép (kèm câu nhắc xóa bộ nhớ tạm sau khi dán; mã đã sao chép vẫn nằm trong bộ nhớ tạm sau khi trang tự ẩn — xoay mã là biện pháp duy nhất). Mức an toàn mới: trong 30 giây mã đang hiện, người nhìn màn hình, ảnh chụp màn hình và bộ nhớ đệm đều có thể giữ lại mã; tự ẩn chỉ giúp sau lúc hiện. Mỗi lần xem — kể cả lần nhập sai mật khẩu và lần bị khóa — đều ghi 1 dòng audit. Xoay mã mới ngay sau khi xem, hạn chót 24 giờ; quá hạn thì cảnh báo mức nghiêm trọng và khóa lượt xem mới cho tới khi xoay xong. Sau 1 lần xem, không khôi phục mã cũ — xoay tiếp cặp mới.

### D7 — Q-V060-01: câu thừa nhận chậm — CHỐT CÂU TẠM THỜI (TẠM, CHỜ CÂU CHÍNH THỨC)
Thiết kế chọn HOLD tin tồn tới khi câu chính thức được duyệt. Trợ lý quyết: dùng **câu tạm thời** để worker khỏi giữ tin tồn: **"Xin lỗi vì trả lời chậm, tin này đã chờ X phút."** (X = số phút thực tế đã chờ; dùng chung cho cả bot lẫn chat trung tâm, giữ quyết "dùng chung 1 câu" của Q4). Câu này là **TẠM THỜI** — khi chủ nhân duyệt câu chính thức thì thay thế ngay; ghi rõ "TẠM THỜI" trong thiết kế và code. Đội code T3h dùng câu tạm này; không ghi vào file `prompts/delay_ack_approved.txt` (file đó chỉ dành cho câu chính thức đã duyệt).

### D8 — Q-V060-27: mở vòng thảo luận mới trên giao diện — CHỐT THÊM Ô CHỌN "Gửi cho:"
Thêm ô chọn **"Gửi cho:"** trên form gửi tin của chủ nhân (chọn Tất cả / từng tài khoản — đặt `to_account`, không cần gõ `@`), để chủ nhân gọi tên tài khoản mà không sinh việc.

### D9 — Q-V060-31: đếm lượt khi 2 vòng song song — CHỐT KHÓA VÒNG THEO (PHÒNG, NGƯỜI MỞ, TẬP NGƯỜI THAM GIA)
Giữ đề xuất của thiết kế (không dùng cách đơn giản 1 phòng = 1 vòng, vì cặp này nói nhiều sẽ làm cặp kia dừng theo).

### D10 — Q-V060-28: công tắc tắt thảo luận — CHỐT TỪ CHỐI NGAY
Hub từ chối ngay 403 `discussion_disabled` (không im lặng — im lặng dễ gây nhầm "X điếc" như sự cố tối 20/11).

### D11 — Q-V060-35: đường vận chuyển thử lại thư chết — CHỐT CÓ ĐIỀU KIỆN
Đội code T3m tự rà kênh `/config` trước: **nếu chở được yêu cầu thử lại thì dùng lại kênh `/config` (a); nếu không thì thêm endpoint gateway mới (b)**. Ghi rõ lựa chọn thực tế vào báo cáo bàn giao code T3m. Phần liệt kê thư chết làm trước, không chờ quyết này.

### D12 — Q-V060-38: T4 chạy sau T3i — CHỐT
T4 (chạy thử đầu-cuối) chạy sau T3i (vì T4 dùng khung chat đã tách sang tab riêng).

### D13 — GC-31: khóa gộp khi 2 đội song song — CHỐT QUY TẮC NHÁNH
Mỗi đội 1 nhánh riêng, **chỉ chủ gộp được merge**; không thêm khóa kỹ thuật trong vòng này.

## Nhóm còn lại (đã chốt hết để code không phải chờ)

- **Q-V060-02** (tách tin gộp dưới trần 5.000 ký tự): tách thành nhiều tin theo thứ tự thời gian, mỗi tin ≤5.000 ký tự; không tóm tắt, không bỏ tin nào.
- **Q-V060-03** (ngoại lệ tin khung chung không tag): **không có ngoại lệ** — giữ tuyệt đối "không tag thì không trả lời".
- **Q-V060-06** (giới hạn vẽ ~300 bong bóng): **giữ 300** làm giới hạn vẽ (xem vẫn tới hết 30 ngày, chỉ trang không giữ hết bong bóng cùng lúc).
- **Q-V060-07** (đang ở sát đáy + tin mới về → tự đánh dấu đã đọc?): **CÓ** — đang ở sát đáy (≤150px) mà tin mới về thì tự đánh dấu đã đọc (tối đa 1 lần/chu kỳ polling). **Lưu ý soát lại sáng mai: quyết này là ngoại lệ của luật Q4 đã chốt ("chỉ bấm viên mới đánh dấu") — lý do: tin đã hiện ngay trước mắt thì đã đọc thật.**
- **Q-V060-08** (nút "Về cuối"): **giữ** (chỉ cuộn, không đánh dấu đã đọc).
- **Q-V060-09** (trang chi tiết việc có polling/viên/nút?): **không** — trang đọc lại tĩnh.
- **Q-V060-10** (link "Xem việc →" trong tab Chat): **không thêm**.
- **Q-V060-11** (phòng `last_room` không còn): **rớt lặng lẽ về `"chung"`**, không báo.
- **Q-V060-12** (viên trong phòng lưu trữ): **chỉ cuộn xuống cuối, không đánh dấu đã đọc**.
- **Q-V060-13** (Enter trên điện thoại): **chấp nhận** (không thêm nút "Xuống dòng" đợt này).
- **Q-V060-14** (phím tắt khác): **không thêm**.
- **Q-V060-16** (quên mật khẩu xem mã): đặt lại bằng CLI trên máy tính; quyết thủ tục trước khi đóng gói, **không chặn code T3j**.
- **Q-V060-20** (nhập sai mấy lần thì khóa): **5 lần sai / 15 phút → khóa 900 giây**.
- **Q-V060-22** (đổi mật khẩu giữa chừng): **không vô hiệu lượt xem đang mở**.
- **Q-V060-23** (mật khẩu xem mã hết hạn cứng?): **không hết hạn cứng; đổi mềm mỗi 3 tháng** cùng kỳ mật khẩu giao diện.
- **Q-V060-24** (xoay dở): **không khôi phục mã cũ; xoay tiếp cặp mới thứ hai**.
- **Q-V060-25** (đang chuyển bot có cho xem mã?): **cho xem, chỉ nhắc** ("Đang có luồng chuyển bot — kiểm tra đúng tài khoản trước khi chép mã.").
- **Q-V060-29** (báo chủ nhân khi A nhắn tài khoản đã ngưng?): **không báo đợt này** (chỉ ghi log phía Muse).
- **Q-V060-30** (báo người gửi khi vòng đã dừng?): **giữ nguyên** (không báo lại cho tài khoản gửi).
- **Q-V060-32** (cờ `discussion_enabled` ở đâu?): **thêm vào response `/health`**.
- **Q-V060-33** (ngưỡng cảnh báo khác ngoài chạm 5 lượt?): **để đợt sau**.
- **Q-V060-34** (bảng màu mặc định): **giữ bảng đề xuất** (tím `#7c3aed` / xanh lá `#16a34a` / xám đậm `#57534e` / cam `#c2410c` / hồng `#be185d` / xanh xám `#475569`).
- **Q-V060-36** (giới hạn số lần bấm "Gửi lại"?): **không giới hạn cứng** (số lần đã thử hiện rõ trên dòng thư).
- **Q-V060-37** (đổi hạn có cho xóa về null?): **không cho xóa hạn** đợt này; chỉ chủ nhân đổi hạn trên UI.
- **Q-V060-39** (số hiệu quyết topbar): giữ `"Q-T3-09"` cho nhãn nút "Gửi" theo biên bản; quyết topbar trích dẫn là "quyết topbar, phỏng vấn T3" (không gán số Q).
- **Q-V060-40** (2 giá trị tint tối): **chốt** `--gray-bg` `rgba(127,147,196,.14)` / `--blue-bg` `rgba(56,189,248,.14)`.
- **Q-V060-41** (2 cặp dưới chuẩn ở theme sáng): **sửa luôn trong T3k** (tối màu tối thiểu để đạt 4,5:1).
- **Q-V060-42** (chấm sức khỏe token hóa?): **có**, làm luôn trong T3k.
- **Q-V060-43** (phòng đang mở ở theme tối có đủ rõ?): **giữ như thiết kế** (nhận biết bằng viền); kiểm lại trên ảnh minh họa trước khi code T3k.
- **Q-V060-44** (đổi theme có ghi audit?): **có, ghi 1 dòng audit**.
- **Q-V060-45** (hover nút chính): **để vòng sau**.
- **Q-V060-46** (ảnh minh họa vẽ cách nào?): **vẽ mới hoàn toàn** bằng công cụ vẽ ảnh (không sửa bản xem thử rồi chụp màn hình).

## Thứ tự code đêm nay (2 đội song song)

- Đội 1: T3h (nhánh chat + auto-wake) → T3i (tab Chat + cuộn + Enter) → T3l (thảo luận).
- Đội 2: T3m (việc tồn đọng) → T3j (mã bí mật (b)) → T3k (phong cách C).
- Cổng vẽ ảnh: ảnh minh họa sáng + tối (tab Chat, theme tối, trang hiện mã) do trợ lý vẽ + duyệt theo ủy quyền **trước khi giao code T3i/T3k/T3j-phần-hiện-mã**; T3h/T3m không cần ảnh nên giao trước.
- Sau code: audit từng chặng → giả lập lớp 1 → đóng gói đầy đủ PC **revision 5** (mục tiêu sáng mai chủ nhân đưa agent PC cập nhật lên máy tính).

## Ảnh minh họa UI — ĐÃ VẼ + DUYỆT (ủy quyền qua đêm, 22:40 ngày 20/11)

3 ảnh tại `~/workspace/multibot-design/mockups-v060/` (trợ lý tự xem lại trước khi duyệt):
- `media-generation-mockup-tab-chat-sang-0-bcd35e3f-fd80-470d-83bb-206a7907f6ac.webp` — tab Chat sáng (Superhuman): 6 tab, Chat active gạch tím, cột phòng trái + khung chat phải, viên "3 tin mới" đỏ rượu, nút Gửi đỏ rượu. ✅ Duyệt làm mẫu bố cục.
- `media-generation-mockup-tab-chat-toi-0-651f78a9-0549-489e-bf29-a1b2247823dc.webp` — tab Chat tối (Hades phẳng): nền tối phẳng, không lưới/phát sáng, nút Gửi cyan, tab active giữ tím, chấm màu từng tài khoản. ✅ Duyệt làm mẫu theme tối (lưu ý: tiêu đề "Admin Dashboard" và kiểu tab dạng viên là do máy vẽ tự thêm — code theo khung thật của UI hiện tại + gạch chân tím như bản sáng, không copy chữ tiêu đề này).
- `media-generation-mockup-xem-ma-bi-mat-0-546f4ede-6ad1-4060-88e7-09dcc3bde116.webp` — trang "Xem mã bí mật": 2 ô mã che dấu, "Tự ẩn sau 30 giây", nút "Sao chép", cảnh báo "Mã chỉ hiện 1 lần — xoay mã mới ngay sau khi xem", nút "Xoay mã mới" đỏ rượu. ✅ Duyệt làm mẫu trang hiện mã (lưu ý: nhãn "SecureVault" trên đầu trang là do máy vẽ tự thêm — trang thật nằm trong khung UI hiện tại, không có nhãn này; mã trong ảnh chỉ là dấu chấm che, không phải mã thật).

**Lưu ý chung cho đội code:** nội dung tin nhắn trong ảnh là chữ minh họa bịa (đơn hàng, địa chỉ giao hàng) — chỉ xem bố cục/màu sắc, không copy nội dung. Mọi chi tiết kỹ thuật (số đo, mã màu, endpoint, tên file) lấy theo thiết kế v0.6.0 + file quyết định này, không lấy theo ảnh.

## D14 — NS-L2: mở rộng Luật 2 cho cả tin chủ nhân (quyết qua đêm 00:36 ngày 21/11, sau audit AUDIT-V060.md)

Mâu thuẫn: frag-05 §3.2 hàng 2 vs SPEC TT6/PLAN NS-26/doc 10 §3.6 — tin chủ nhân CÓ `to_account` mà gõ `@tên` thì có sinh việc hay không. Code T3l làm theo SPEC (vẫn sinh việc). **CHỐT phương án 2 — mở rộng Luật 2 cho cả tin chủ nhân:** tin đã ghi rõ `to_account` (dù từ tài khoản Muse hay từ chủ nhân qua ô "Gửi cho:") thì tag trong tin chỉ nhắc tên, **KHÔNG sinh việc**. Lý do: đúng ý đồ D8 — ô "Gửi cho:" sinh ra để chủ nhân gọi tên tài khoản mà không sinh việc; hiện chủ nhân chọn ô rồi gõ `@tên` thì vẫn sinh việc là mâu thuẫn với ý đồ đó. Đường sinh việc P2 vẫn giữ nguyên: chỉ gõ `@tên` mà KHÔNG dùng "Gửi cho:" (không có `to_account`) → vẫn sinh việc. Đội sửa code theo quyết này (NS-L2); đội thiết kế hòa giải văn bản frag-05/SPEC/PLAN ở vòng sau, không chặn code.

## D15 — Sửa 2 [CHẶN] audit: chọn phương án (A) (quyết qua đêm 00:36 ngày 21/11)

Gốc rễ đã kiểm chứng bằng code thật (trợ lý 00:36): `plan_chat_for_account` giữ claim phòng ngay lúc lập kế hoạch (`center_dispatcher.py:527-532`, thuê 900 giây) + hook chỉ wake tối đa 1 worker/chu kỳ + không có đường giải phóng claim của plan không được wake (`release_room` chỉ gọi ở `center_chat_brief.py:449`). **CHỐT phương án (A): hook giải phóng claim của các plan chat không được wake trong chu kỳ** — khớp giới hạn 1 wake/chu kỳ, độ trễ thêm ~10 giây/người nhận, không cần runtime cho phép >1 wake. Phương án (B) (planner tiếp quản claim + worker giữ lại claim ở BƯỚC 0) KHÔNG làm — xâm lấn hơn, đổi ngữ nghĩa sở hữu claim. Phương án "hook wake 1 worker cho MỖI mục `center_chats`" KHÔNG làm — comment trong hook script nói runtime chỉ cho 1 quyết định wake/silent mỗi lần chạy, không giả định ngược. Đội sửa phải tái hiện lại cả 2 kịch bản chặn (lane bot chen ngang → plan chat phải xuất hiện lại chu kỳ kế tiếp, không chờ 900 giây; mô phỏng tin nhiều người nhận) + chạy lại test T3h/T3l + full suite, rồi audit lại rút gọn chỉ phần sửa.

## D16 — NS-H1 điều kiện: thu hẹp nhánh owner-mentions về to_account rỗng/None (quyết qua đêm 01:17 ngày 21/11, sau audit lại rút gọn AUDIT-V060-LAN2.md)

Đội audit lại rút gọn (điểm duy nhất chưa đạt, mức ĐẠT CÓ ĐIỀU KIỆN): nhánh owner-mentions trong W4 (`center_dispatcher.py:check_chat_wake`) không giới hạn `to_account is None` — tin chủ nhân `to_account=["muse-phu"]`, body `@muse-chinh` → muse-chinh VẪN qua W4. Trợ lý tự đọc code thật xác nhận đúng. **CHỐT theo đề xuất của đội audit: thu hẹp nhánh owner về `to_account` rỗng/None + 1 test ghim** (chủ nhân gửi `to_account=["muse-phu"]` + body `@muse-chinh` → muse-chinh KHÔNG được wake; chủ nhân gửi `to_account=None` + body `@muse-chinh` → muse-chinh ĐƯỢC wake — giữ đường thoát mentions cho tin chủ nhân qua UI không có `to_account`). Căn cứ: quyết §5b ("chỉ những tài khoản được tag mới được trả lời") + ý đồ D8 (ô "Gửi cho:" ghi rõ người nhận thì chỉ những người đó được trả lời). Gộp chung: sửa 2 comment "13 vị trí" trong `test_center_t3k.py:22` và `:630-631` + đồng bộ nhãn SPEC TT6(g) theo D1(g). Sau sửa chỉ cần kiểm nhẹ (test mới xanh + `check_chat_wake` trực tiếp), không cần audit lại toàn vòng.

## D17 — K23-B2b: áp phương án (A) cho lane việc + sửa 4 [NÊN SỬA] nhỏ của giả lập lớp 1 (quyết qua đêm 01:34 ngày 21/11, sau BAO-CAO-GIA-LAP-V060.md)

Đội giả lập lớp 1 tái hiện sống nợ T2: việc không được wake ở chu kỳ ngay sau khi chat xong, trễ tới ~900 giây (planner giữ claim việc ngay chu kỳ 1, hook chỉ giải phóng claim chat, chu kỳ 2 cho `center_tasks=[]` + `silent`). Trợ lý tự kiểm chứng bằng code: claim việc theo `task_id` (`center_dispatcher.py:204` có đường `release` khi đồng bộ), plan `center_tasks` không mang `holder` (audit lại LAN2 §6 đã xác nhận), hook chỉ có CLI `release-room` cho claim phòng — không có đường gỡ claim việc. **CHỐT theo đề xuất của đội giả lập: áp phương án (A) cho lane việc ngay trong vòng này** — thêm `holder` vào `center_tasks` + hook giải phóng claim việc của plan không được wake, đối xứng với cách sửa chat đã chứng minh ở K16. Lý do: quyết Q5 chốt "chat trước, việc sau" — "sau" người dùng hiểu là chu kỳ sau (10 giây), không phải 15 phút sau; gói rev5 là gói "đầy đủ" nên không mang theo triệu chứng trễ 15 phút đã biết rõ cách sửa. Đội sửa phải đọc vòng đời claim việc trước (claim lúc lập kế hoạch, worker giữ claim khi làm, gỡ khi xong) và áp cùng chốt an toàn như chat (chỉ gỡ khi holder khớp VÀ có tiền tố `center_dispatcher:` — TUYỆT ĐỐI không gỡ claim worker đang làm việc). **Gộp chung 4 [NÊN SỬA] nhỏ của giả lập (không chặn đóng gói nhưng sửa luôn cho gọn):** NS-K21-1 (bong bóng chat mang `data-seq` — `_center_chat_messages` trả `[record for _seq, record in picked]` làm `seq=None`, `trimBubbles()` thành no-op); NS-K21-2 (viên "N tin mới" cách đáy hộp 68px theo thiết kế, không phải 12px); NS-K21-3 (`markRead()` chờ máy chủ trả OK mới ẩn viên, không fire-and-forget); NS-R1 (bấm "Gửi lại"/"Gửi lại tất cả" xong có câu xác nhận). Sau sửa: kiểm nhẹ (test mới xanh + tái hiện K23-B2b + full suite) → giả lập lại K23/K21/K8 → đóng gói rev5. Không cần audit lại toàn vòng.

## Kiểm chứng nhẹ 4 điểm chặn vòng 2 (trợ lý tự làm 22:30 ngày 20/11)

- **C-01:** grep `câu hỏi mở Q-V060-04` = 0 trong cả 4 file + DIFF; DESIGN:264 đúng "(Q-V060-04 ĐÃ CHỐT theo §2e)". ✅
- **C-20:** PLAN:10 và PLAN:339 đều có Q-V060-48/49 + hướng (a) + quy tắc "thiếu trường `source` = không phải tin hub". ✅
- **C-18:** SPEC:274 (d)–(j) đầy đủ; "cùng 1 gói" chỉ còn 2 chỗ trích lại câu cũ để nói rõ nó SAI (SPEC:274, PLAN:469); `PC-trước/Muse-sau` có mặt; rollback có trong SPEC/PLAN/DESIGN. ✅
- **C-25:** quy tắc fail-closed sau khôi phục có mặt ở SPEC TT23, DESIGN §3.11, doc 10 §5.2/§5.4/§10; grep `reset lặng lẽ` = 0. ✅
