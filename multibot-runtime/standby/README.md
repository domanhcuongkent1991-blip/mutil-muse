# Trung tâm phụ — cold standby single-active (máy ảo muse-chinh)

Bản 1.0.0 — 07/12/2026. Theo nghiên cứu đã duyệt (`TONG-HOP.md`) + lệnh
chủ nhân 19:08 07/12/2026: **chỉ làm cold standby, KHÔNG hot-hot 2 chiều**.

## Trung tâm phụ là gì (nói ngắn gọn)

Máy tính (PC) đang chạy trung tâm chính. Máy ảo Muse này giữ một **bản sao**
của trung tâm chính, đồng bộ theo từng phiên (kéo tin/việc về). Khi PC tắt,
chủ nhân ra lệnh thì bản sao này **lên làm trung tâm chính tạm** (LEADER) để
việc/tin trung tâm vẫn chạy phía muse-chinh. Khi PC bật lại, việc mới làm
trên bản sao được **đẩy ngược về PC**, kiểm chứng khớp rồi bản sao mới hạ
xuống làm bản sao trở lại. Chỉ **một bên nhận ghi tại một thời điểm**.

## Cái gì nó KHÔNG làm được (đọc trước khi dùng)

1. **3 tài khoản kia và chủ nhân KHÔNG gọi được vào hub phụ trên máy này.**
   Máy ảo không nhận kết nối vào. Hub phụ chỉ nghe ở `127.0.0.1:18765`
   trên chính máy này, phục vụ tài khoản muse-chinh tại chỗ + để test.
   Muốn 3 tài khoản kia dùng được thì cần giải quyết đường vào trước
   (điểm chặn kiến trúc, nghiên cứu phần 1).
2. **KHÔNG cứu được tin bot.** Tai Zalo/Telegram nằm trên PC. PC tắt thì
   tin Zalo mất hẳn, Telegram giữ tối đa 24 giờ.
3. **KHÔNG thấy tin nhắn riêng (DM) của 3 tài khoản kia.** Đồng bộ dùng
   secret của muse-chinh nên chỉ thấy khung chung + DM của muse-chinh +
   mọi việc. DM của tài khoản khác không kéo được (gateway trả 403).
4. **KHÔNG thấy việc/tin đã bị PC dọn (prune) trước mốc floor.** Bản sao
   bắt đầu từ `floor_seq` của PC; phần cũ hơn chỉ còn trong kho lưu
   trữ (archive) trên PC. Việc cũ được bù một phần từ cache fetcher
   local (ghi rõ trong receipt).
5. **Secret của 4 tài khoản KHÔNG tập trung lên máy này.** Đồng bộ chỉ
   chạm dữ liệu công khai trong `data/center`, không động vào `secrets/`.
6. **Máy ảo hay bị thay (~2 giờ/lần).** Trung tâm phụ chỉ chống được
   "PC tắt", không chống được "máy ảo bị thay" cùng lúc.

## Các chế độ

| Chế độ | Nghĩa | POST ghi |
|---|---|---|
| `STANDBY` | Chỉ đọc, đang đồng bộ từ PC | Trả 503 `standby_read_only` |
| `LEADER` | Đang làm trung tâm chính tạm | Nhận ghi (qua store thật) |
| `DRAINING` | Đang trả lại cho PC, ngừng nhận mới | Trả 503 |

Đổi chế độ: `STANDBY → LEADER` **chỉ bằng lệnh rõ của chủ nhân**
(`standby_failover.py --confirm "..."`) hoặc cờ duyệt trước còn hạn.
**Mặc định KHÔNG tự flip** khi prober thấy PC tắt. `LEADER → DRAINING →
STANDBY` do `standby_failback.py --live` làm sau khi kiểm chứng khớp.

## File trong thư mục này

| File | Việc |
|---|---|
| `standby_common.py` | Đường dùng chung: khóa flock, ghi tmp+rename+fsync, mã băm snapshot, proxy Tailscale |
| `standby_store.py` | Bản sao (mirror) feed + build store thật cho LEADER + kiểm rebuild |
| `standby_sync.py` | Đồng bộ 1 chiều PC → máy ảo (chỉ GET qua gateway) |
| `probe_pc.py` | Prober PC: 10s/lần, TẮT sau 6 lỗi liên tục (~60s), BẬT sau 3 OK liên tục |
| `standby_failover.py` | Lên LEADER (cần lệnh chủ nhân + probe DOWN + build LEADER sạch) |
| `standby_failback.py` | Đẩy delta về PC, kiểm chứng, hạ cấp, đồng bộ lại |
| `standby_hub.py` | Hub phụ localhost:18765 (GET phục vụ từ mirror; POST theo chế độ) |
| `test_standby_sim.py` | Test mô phỏng đầy đủ (19 test, `python3 -m unittest test_standby_sim -v`) |
| `mirror/` | Bản sao: `events.jsonl` (feed-shaped), `tasks_state.json`, `files/` |
| `leader/` | Store thật, chỉ build khi lên LEADER (xóa sau failback) |
| `state/` | `mode.json`, `probe_state.json`, `sync_cursor.json`, `transitions.jsonl`, `sync_conflicts.jsonl` |
| `receipts/` | Biên bản từng lượt đồng bộ / failback (JSON) |
| `bundles/` | Gói delta failback (delta.jsonl + file + manifest) |

## Lệnh thường dùng

```bash
cd ~/workspace/multibot-runtime/standby
python3 probe_pc.py --once            # probe 1 lần (0=UP, 1=DOWN, 2=UNKNOWN)
python3 probe_pc.py --status          # xem kết luận hiện tại
python3 standby_sync.py --once        # 1 lượt đồng bộ (ghi receipt)
python3 standby_sync.py --once --dry-run   # chỉ đếm, không ghi
python3 standby_failover.py --status  # xem mode/epoch/probe
python3 standby_failover.py --confirm "lệnh của chủ nhân ghi nguyên văn"
python3 standby_failback.py --dry-run # xuất bundle + kế hoạch, không POST
python3 standby_failback.py --live    # đẩy thật + kiểm chứng + hạ cấp
python3 standby_hub.py                # chạy hub phụ localhost:18765
python3 -m unittest test_standby_sim -v   # test mô phỏng
```

## Quy tắc an toàn (không phá)

- Không sửa code PC (`multibot-code/`) từ đây; module `center_store`
  chỉ được **nhập để đọc/dùng**, không sửa.
- Không ghi secret/token vào log, receipt, báo cáo, hay test.
- Không tự flip LEADER, không tự gộp khi phân kỳ, không mở cổng
  ra ngoài. Phân kỳ (PC có ghi mới trong lúc "tắt") → DỪNG, báo
  chủ nhân, cả hai hub chỉ đọc.
- Đồng bộ chỉ chạy ở STANDBY (hoặc DRAINING kèm `--realign` lúc
  failback). Ở LEADER thì `standby_sync.py` tự từ chối.
```

## Đồng bộ thấy gì, không thấy gì

- Thấy: mọi việc (không theo phòng), tin khung chung, tin DM của
  muse-chinh, file đính kèm theo các tin đó (kiểm sha256).
- Không thấy: tin DM của muse-1996 / muse-1992-a / muse-buikhatnhu;
  tin đã xóa (chỉ còn tombstone); việc/tin trước mốc floor của PC;
  `seen_state` riêng từng tài khoản (feed không mang — chỉ lấy được
  `seen_at` tổng trong bản ghi việc); `read_state`/`drafts`/`typing`
  (phù du, PC-local).
- File đã xóa trên PC: tin tham chiếu vẫn còn, file tải về trả 404 — đó
  là đúng, sync ghi riêng vào `files_deleted_on_pc` trong receipt
  (kiểm tombstone `file_deleted`), không tính là lỗi đồng bộ.
- `seen_at` là read-receipt (gateway ghi khi fetch, rebuild tính lại từ
  `seen_state` PC-local): khi build LEADER, trường này về `None` là đúng
  của store — cửa build loại nó khỏi hash tasks, ghi rõ `seen_at_reset`.
- Route thêm so với gateway PC: `GET /v1/center/muse-chinh/tasks`
  (danh sách việc từ mirror, chỉ đọc, để đối chiếu nhanh).

## Số thứ tự (seq) và gốc (origin)

- Event đồng bộ giữ nguyên số PC (`local seq == origin seq`,
  `origin_hub=pc`). Event ghi ở LEADER nối tiếp số đó với
  `origin_hub=standby-muse-chinh`.
- Mã băm snapshot (`snapshot_hash`) băm theo `(origin_hub,
  origin_seq, kind, task_id/msg_id, record)` + sha256 từng file —
  độc lập với seq cục bộ nên so được 2 bên.
- Đẩy về PC qua receiver: việc được cấp `task_id` **mới** trên PC
  (receiver không giữ id gốc — chỉ endpoint sync-import tương lai
  mới giữ được); tin giữ nguyên `msg_id`; file được cấp `file_id`
  mới. Bảng ánh xạ `task_map`/`file_map` nằm trong report failback.

## Hồ sơ đầy đủ

`~/workspace/goals/muse-ai-account-control-center/hidden_files/trung-tam-du-phong-07-12/`
— `THIET-KE.md`, `BIEN-BAN-TEST-MO-PHONG.md`, `BAO-CAO-BAN-GIAO.md`,
`PC-PATCH-READONLY-GATE.md`, `PC-PATCH-SYNC-IMPORT.md`, `MANIFEST-SHA256.txt`.
