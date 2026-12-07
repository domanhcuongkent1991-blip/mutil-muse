"""Tài nguyên tĩnh của Web UI: CSS + JS, phục vụ qua ``/static/``.

CSP bắt buộc ``script-src 'self'; style-src 'self'`` (05 §6) nên
trang KHÔNG dùng <script>/<style> inline và KHÔNG dùng handler inline
(``onclick=``...): mọi JS/CSS đều từ 2 file này, cùng nguồn với trang.

JS chỉ làm tươi dữ liệu: lấy fragment HTML đã escape ở phía server
về thay vào trang (polling 5 giây, log 15 giây, dừng khi tab ẩn,
backoff khi mất kết nối, bỏ qua lượt làm tươi khi người dùng đang
gõ/chọn trong fragment). Fragment chat trung tâm tự cuộn xuống cuối
khi đang ở gần cuối (T3b). Mọi thao tác đổi trạng thái đều là form
POST thường — tắt JS vẫn dùng được đầy đủ.

Hình thức theo phong cách C đã chọn (UI-STYLE-C.html): màu nền tảng
rõ (Zalo xanh dương, Telegram xanh ngọc), huy hiệu nền tảng, thẻ và
nút to, mobile-first.
"""

APP_CSS = """
:root {
  --zalo: #0068ff; --telegram: #0097a7;
  --green: #137333; --green-bg: #ceead6;
  --yellow: #7a4a00; --yellow-bg: #feefc3;
  --red: #a50e0e; --red-bg: #f9dedc;
  --gray: #5f6368; --gray-bg: #f1f3f4;
  --blue: #1a56db; --blue-bg: #d3e3fd;
  --border: #e3e3e2; --text: #292827; --page: #f2f0eb;
  --wine: #421d24; --purple: #714cb6; --purple-bg: #ede7f6;
  --muted: var(--gray);
  --surface: #ffffff; --surface2: #faf9f6;
  --accent: #714cb6;
  --purple-bg-strong: #d6c8ef;
  --primary-bg: #421d24; --primary-text: #ffffff;
  --secondary-bg: #ede7f6; --secondary-text: #714cb6;
  --msg-owner-bg: #ede7f6; --msg-account-bg: #e3e3e2;
  --invert-bg: #292827; --invert-text: #ffffff;
  --log-bg: #0d1117; --log-text: #e6edf3;
  --danger-text: #ffffff;
  --dot-ok: #34a853; --dot-stale: #fbbc04; --dot-dead: #ea4335;
  --typing: #16a34a;
  /* Bo goc + bong mem (03/12/2026 — thiet ke MuseHub da duyet):
     token dung chung thay 34 cho border-radius ghi cung. */
  --radius-sm: 12px; --radius-md: 16px; --radius-lg: 20px;
  --radius-pill: 999px;
  --shadow-soft: 0 2px 10px rgba(41, 40, 39, 0.08);
  /* (SUA chat mobile 07/12/2026) Bong huong len cho form dinh
     day mobile: tach form khoi tin nhan phia tren khi cuon. Di
     qua token theo luat test_style_tokens_present (moi bong phai
     qua token, tru bong thanh tab mobile). */
  --shadow-top: 0 -4px 12px rgba(0, 0, 0, 0.35);
  /* Token cai dat giao dien (GD1 03/12/2026): co chu, do gon,
     kinh, thanh ben, scrim nen anh. Gia tri mac dinh = hien tai. */
  --accent-ink: #ffffff;
  --fs-base: 18px; --fs-meta: 15px;
  --gap-section: 16px; --pad-card: 16px; --row-h: 52px;
  --sidebar-w: 264px;
  --glass-bg: rgba(255, 255, 255, 0.94); --glass-blur: 14px;
  --scrim: rgba(255, 255, 255, 0.6);
  /* Token bo sung 03/12/2026: lop phu nen anh tu chon (mau nen
     trang #f2f0eb o muc 50% mac dinh) + dinh dang chu (phong he
     thong dong goi san, do dam, gian dong). */
  --bg-overlay: rgba(242, 240, 235, 0.5);
  --font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
    Roboto, "Helvetica Neue", Arial, sans-serif;
  --fw-base: 400; --lh-base: 1.55;
  /* Mau mau cho o chon mau nhan o Cai dat giao dien (GD4): token
     rieng de rule nen khong ghi cung hex ngoai khoi token. */
  --swatch-xanh-duong: #1d4ed8; --swatch-xanh-ngoc: #115e59;
  --swatch-hong-dam: #be185d;
}
/* Theme toi Hades (v0.6.0, T3k — phong cach C): chi ghi token DOI gia
   tri; token giu nguyen ca 2 theme khong ghi lai (frag-04 §1.1).
   Tint toi D-Q-V060-40: --gray-bg rgba(127,147,196,.14),
   --blue-bg rgba(56,189,248,.14). */
html[data-theme="hades"] {
  --green: #34d399; --green-bg: rgba(52,211,153,.14);
  --yellow: #f59e0b; --yellow-bg: rgba(245,158,11,.14);
  --red: #f87171; --red-bg: rgba(248,113,113,.14);
  --gray: #7f93c4; --gray-bg: rgba(127,147,196,.14);
  --blue: #38bdf8; --blue-bg: rgba(56,189,248,.14);
  --border: #1e2a52; --text: #dbe7ff; --page: #04060f;
  --surface: #0d1530; --surface2: #111a38;
  --accent: #38bdf8;
  --purple-bg: #12204a;
  --primary-bg: #38bdf8; --primary-text: #0b1220;
  --secondary-bg: #12204a; --secondary-text: #a5d8ff;
  --msg-owner-bg: #2a2140; --msg-account-bg: #1b2740;
  --invert-bg: #dbe7ff; --invert-text: #0b1220;
  --danger-text: #0b1220;
  --shadow-soft: 0 2px 10px rgba(0, 0, 0, 0.35);
  --accent-ink: #0b1220;
  --glass-bg: rgba(13, 21, 48, 0.94);
  --scrim: rgba(0, 0, 0, 0.6);
  --bg-overlay: rgba(4, 6, 15, 0.5);
}
/* Theme tu dong (GD1): khoi token toi lap lai duoi media query cho
   data-theme="system" — test ghim hai khoi khop nhau tung token. */
@media (prefers-color-scheme: dark) {
  html[data-theme="system"] {
    --green: #34d399; --green-bg: rgba(52,211,153,.14);
    --yellow: #f59e0b; --yellow-bg: rgba(245,158,11,.14);
    --red: #f87171; --red-bg: rgba(248,113,113,.14);
    --gray: #7f93c4; --gray-bg: rgba(127,147,196,.14);
    --blue: #38bdf8; --blue-bg: rgba(56,189,248,.14);
    --border: #1e2a52; --text: #dbe7ff; --page: #04060f;
    --surface: #0d1530; --surface2: #111a38;
    --accent: #38bdf8;
    --purple-bg: #12204a;
    --primary-bg: #38bdf8; --primary-text: #0b1220;
    --secondary-bg: #12204a; --secondary-text: #a5d8ff;
    --msg-owner-bg: #2a2140; --msg-account-bg: #1b2740;
    --invert-bg: #dbe7ff; --invert-text: #0b1220;
    --danger-text: #0b1220;
    --shadow-soft: 0 2px 10px rgba(0, 0, 0, 0.35);
    --accent-ink: #0b1220;
    --glass-bg: rgba(13, 21, 48, 0.94);
    --scrim: rgba(0, 0, 0, 0.6);
    --bg-overlay: rgba(4, 6, 15, 0.5);
  }
  html[data-theme="system"] .tab .badge { color: #0b1220; }
  html[data-theme="system"] .tab.active[data-tab="alerts"] .badge {
    background: #0b1220; color: var(--red);
  }
  html[data-theme="system"] .tab.active[data-tab="alerts"] {
    color: #0b1220;
  }
  html[data-theme="system"] .plat { color: #0b1220; }
  html[data-theme="system"] .plat.zalo { color: #fff; }
}
/* Mau nhan preset (GD1): chi doi --accent + --accent-ink; neo nhan
   dien (nut chinh, tim tab Trung tam, mau tai khoan/nen tang, do
   nguy hiem) giu nguyen. Moi preset da do tuong phan >= 4.5:1. */
html[data-accent="xanh-duong"] { --accent: #1d4ed8; }
html[data-accent="xanh-ngoc"] { --accent: #115e59; }
html[data-accent="hong-dam"] { --accent: #be185d; }
html[data-theme="hades"][data-accent="xanh-duong"] { --accent: #60a5fa; }
html[data-theme="hades"][data-accent="xanh-ngoc"] { --accent: #2dd4bf; }
html[data-theme="hades"][data-accent="hong-dam"] { --accent: #f472b6; }
@media (prefers-color-scheme: dark) {
  html[data-theme="system"][data-accent="xanh-duong"] { --accent: #60a5fa; }
  html[data-theme="system"][data-accent="xanh-ngoc"] { --accent: #2dd4bf; }
  html[data-theme="system"][data-accent="hong-dam"] { --accent: #f472b6; }
}
/* Co chu (GD1): 3 nac dong; san 13px cho noi dung chinh giu nguyen
   o nac nho nhat (meta 13px). */
html[data-font="nho"] { --fs-base: 16px; --fs-meta: 13px; }
html[data-font="lon"] { --fs-base: 20px; --fs-meta: 15px; }
/* Do gon (GD1): chi khoang trang + chieu cao hang; vung bam giu
   nguyen (nut chinh 52px, nut nho 44px o ca 2 nac). */
html[data-density="gon"] {
  --gap-section: 10px; --pad-card: 12px; --row-h: 44px;
}
/* Bo goc (GD1): 3 nac dong; --radius-pill giu nguyen. */
html[data-radius="vuong"] {
  --radius-sm: 6px; --radius-md: 8px; --radius-lg: 10px;
}
html[data-radius="tron"] {
  --radius-sm: 16px; --radius-md: 22px; --radius-lg: 28px;
}
/* Kinh mo den chu trang (04/12/2026, ban 1.1.0 — theo anh mau
   chu nhan gui + chi dao lam mot the): khi co phong nen anh,
   moi be mat kinh dung lop den mo + chu trang, phan lop theo
   mat do chu: panel lon trong hon de hinh nen noi len, the/
   bong bong/bang dam hon de chu ro. Do dac tung lop da do
   tuong phan WCAG tren anh nen trang xau nhat o do noi 100%
   (khong lop phu toan trang): chu chinh + chu phu deu >= 4,5:1
   voi do dac phan lop co dinh (panel 0.57 + chu phu #fbfdff
   de chu phu dat chuan). Khong con bo chon muc kinh (chu
   nhan bo 04/12/2026): thanh truot do noi la cho chinh duy
   nhat, gia tri kinh da luu cu bi bo qua. Do mo kinh rat
   nhe (panel 2px, the 4px, bong bong 6px — sua 04/12/2026 sau
   phan hoi chu nhan: blur manh lam hinh nen thanh vet mo,
   khong nhan ra hinh) de hinh nen hien ro qua kinh; lop anh
   nen toan trang (body::before) khong co blur. Khi khong co
   phong nen (data-bg="none") khoi nay
   khong ap dung, giao dien giu mau theme nhu cu. Thanh truot
   do noi giu nguyen nghia: 100% alpha phu 0, hinh nen noi
   hoan toan qua kinh; lop kinh van giu do den toi thieu. */
html[data-bg]:not([data-bg="none"]) {
  --text: #ffffff; --gray: #fbfdff;
  --border: rgba(255, 255, 255, 0.32); --page: #05080e;
  --green: #a7f3d0; --green-bg: rgba(52, 211, 153, 0.16);
  --yellow: #fde68a; --yellow-bg: rgba(245, 158, 11, 0.16);
  --red: #fecaca; --red-bg: rgba(248, 113, 113, 0.16);
  --gray-bg: rgba(242, 245, 250, 0.14);
  --blue: #bfdbfe; --blue-bg: rgba(56, 189, 248, 0.16);
  --purple: #ddd6fe; --purple-bg: rgba(167, 139, 250, 0.20);
  --purple-bg-strong: rgba(167, 139, 250, 0.38);
  --accent: #ddd6fe; --accent-ink: #0b1220;
  --primary-bg: #7dd3fc; --primary-text: #082f49;
  --secondary-bg: rgba(255, 255, 255, 0.14); --secondary-text: #ffffff;
  --invert-bg: #ffffff; --invert-text: #0b1220;
  --danger-text: #0b1220; --typing: #6ee7b7;
  --shadow-soft: 0 2px 14px rgba(0, 0, 0, 0.35);
  --glass-panel: rgba(6, 9, 16, 0.57);
  --glass-card: rgba(6, 9, 16, 0.70);
  --glass-bubble: rgba(6, 9, 16, 0.84);
  --glass-bubble-owner: rgba(43, 32, 74, 0.84);
  --glass-report: rgba(6, 9, 16, 0.90);
  --glass-blur: 2px; --glass-blur-card: 4px;
  --glass-blur-bubble: 6px; --glass-blur-report: 6px;
  --glass-bg: var(--glass-panel);
  --surface: var(--glass-card); --surface2: var(--glass-panel);
  --msg-owner-bg: var(--glass-bubble-owner);
  --msg-account-bg: var(--glass-bubble);
}
html[data-bg]:not([data-bg="none"])[data-accent="xanh-duong"] {
  --accent: #bfdbfe;
}
html[data-bg]:not([data-bg="none"])[data-accent="xanh-ngoc"] {
  --accent: #99f6e4;
}
html[data-bg]:not([data-bg="none"])[data-accent="hong-dam"] {
  --accent: #fbcfe8;
}
/* Lop the/bong bong/bao cao khi co nen: mo nen sau chu theo
   tung lop (backdrop-filter tren file tinh cung nguon, CSP
   giu nguyen); the bao cao dai + bang + form cai dat dung lop
   dam nhat. Nut/huy hieu tren nen mau sang doi chu toi. */
html[data-bg]:not([data-bg="none"]) .card,
html[data-bg]:not([data-bg="none"]) .stat,
html[data-bg]:not([data-bg="none"]) .msg,
html[data-bg]:not([data-bg="none"]) .notice,
html[data-bg]:not([data-bg="none"]) .task-head-card,
html[data-bg]:not([data-bg="none"]) .task-body-card,
html[data-bg]:not([data-bg="none"]) .person-card,
html[data-bg]:not([data-bg="none"]) .history-card,
html[data-bg]:not([data-bg="none"]) .shared-links,
html[data-bg]:not([data-bg="none"]) .appearance-group,
html[data-bg]:not([data-bg="none"]) .bot-detail-hero {
  -webkit-backdrop-filter: blur(var(--glass-blur-card)) saturate(130%);
  backdrop-filter: blur(var(--glass-blur-card)) saturate(130%);
}
html[data-bg]:not([data-bg="none"]) .msg--owner,
html[data-bg]:not([data-bg="none"]) .msg--account,
html[data-bg]:not([data-bg="none"]) .center-file-chip {
  -webkit-backdrop-filter: blur(var(--glass-blur-bubble)) saturate(130%);
  backdrop-filter: blur(var(--glass-blur-bubble)) saturate(130%);
}
html[data-bg]:not([data-bg="none"]) .msg--report,
html[data-bg]:not([data-bg="none"]) .settings-card,
html[data-bg]:not([data-bg="none"]) .files-card,
html[data-bg]:not([data-bg="none"]) .gd3-form-card {
  background: var(--glass-report);
  -webkit-backdrop-filter: blur(var(--glass-blur-report)) saturate(130%);
  backdrop-filter: blur(var(--glass-blur-report)) saturate(130%);
}
html[data-bg]:not([data-bg="none"]) .tab.active[data-tab="chat"],
html[data-bg]:not([data-bg="none"]) .side-link.is-active,
html[data-bg]:not([data-bg="none"]) .bottom-link.is-active {
  background: var(--glass-card);
}
html[data-bg]:not([data-bg="none"]) .tab .badge,
html[data-bg]:not([data-bg="none"]) .side-link .badge,
html[data-bg]:not([data-bg="none"]) .bottom-link .badge,
html[data-bg]:not([data-bg="none"]) .tab.active[data-tab="alerts"],
html[data-bg]:not([data-bg="none"]) .tab.active[data-tab="center"],
html[data-bg]:not([data-bg="none"]) .plat {
  color: #0b1220;
}
html[data-bg]:not([data-bg="none"])
  .tab.active[data-tab="alerts"] .badge {
  background: #0b1220; color: var(--red);
}
html[data-bg]:not([data-bg="none"]) .plat.zalo { color: #fff; }
/* Nen anh preset (GD1): anh cung nguon /static/bg/<preset> (da mo
   san trong file) + scrim 60% bat buoc khi co nen; chu luon tren
   be mat dac/kinh dat chuan. */
html[data-bg]:not([data-bg="none"]) body::before {
  content: ""; position: fixed; inset: 0; z-index: -2;
  background-size: cover; background-position: center;
}
html[data-bg="be-am"] body::before { background-image: url("/static/bg/be-am"); }
html[data-bg="xanh-suong"] body::before { background-image: url("/static/bg/xanh-suong"); }
html[data-bg="dem-sau"] body::before { background-image: url("/static/bg/dem-sau"); }
html[data-bg="tim-khoi"] body::before { background-image: url("/static/bg/tim-khoi"); }
/* Bo 10 anh phong nen co san (03/12/2026): anh cung nguon
   /static/bg/<ma> (CSP img-src 'self' giu nguyen); lop phu theo
   khoa bg-overlay nhu anh tu chon. Bong bong + be mat chua chu
   dac; rieng vung tin nhan tab Chat trong suot khi co nen de
   anh hien qua (xem khoi nen sau khung chat ben duoi). */
html[data-bg="vu-tru"] body::before { background-image: url("/static/bg/vu-tru"); }
html[data-bg="thien-nhien"] body::before { background-image: url("/static/bg/thien-nhien"); }
html[data-bg="anime"] body::before { background-image: url("/static/bg/anime"); }
html[data-bg="thanh-pho-tuong-lai"] body::before { background-image: url("/static/bg/thanh-pho-tuong-lai"); }
html[data-bg="bien-dao"] body::before { background-image: url("/static/bg/bien-dao"); }
html[data-bg="nui-tuyet-1"] body::before { background-image: url("/static/bg/nui-tuyet-1"); }
html[data-bg="nui-tuyet-2"] body::before { background-image: url("/static/bg/nui-tuyet-2"); }
html[data-bg="hoa-anh-dao-1"] body::before { background-image: url("/static/bg/hoa-anh-dao-1"); }
html[data-bg="hoa-anh-dao-2"] body::before { background-image: url("/static/bg/hoa-anh-dao-2"); }
html[data-bg="sa-mac"] body::before { background-image: url("/static/bg/sa-mac"); }
html[data-bg]:not([data-bg="none"]) body::after {
  content: ""; position: fixed; inset: 0; z-index: -1;
  background: var(--scrim);
}
/* Nen anh tu chon (bo sung 03/12/2026): anh cung nguon
   /static/bg-custom (CSP img-src 'self' giu nguyen); lop phu
   mau nen trang theo khoa bg-overlay thay scrim preset. Tu
   23:22 03/12/2026 gia tri khoa la DO NOI phong nen: 100%
   nen hien hoan toan (alpha phu 0), 0% nen diu nhat (alpha
   phu 1). Bong bong + be mat chua chu luon dac o moi muc nen
   chu tren bong bong dat tuong phan >= 4,5:1 ca 2 theme. */
html[data-bg="custom"] body::before {
  background-image: url("/static/bg-custom");
}
html[data-bg][data-bg="custom"] body::after,
html[data-bg][data-bg="vu-tru"] body::after,
html[data-bg][data-bg="thien-nhien"] body::after,
html[data-bg][data-bg="anime"] body::after,
html[data-bg][data-bg="thanh-pho-tuong-lai"] body::after,
html[data-bg][data-bg="bien-dao"] body::after,
html[data-bg][data-bg="nui-tuyet-1"] body::after,
html[data-bg][data-bg="nui-tuyet-2"] body::after,
html[data-bg][data-bg="hoa-anh-dao-1"] body::after,
html[data-bg][data-bg="hoa-anh-dao-2"] body::after,
html[data-bg][data-bg="sa-mac"] body::after {
  background: var(--bg-overlay);
}
/* Do noi phong nen 0-100% (bo sung 22:47, chot chieu 23:22
   03/12/2026): quy tac html[data-bg-overlay="<phan tram>"]
   cho tung muc 0..100 o ca 3 ngu canh theme duoc sinh o cuoi
   chuoi APP_CSS (ham _bg_overlay_css ben duoi); alpha lop phu
   = 100 - do noi, mac dinh 50% van o token :root/hades. */
/* Dinh dang chu (bo sung 03/12/2026): phong he thong dong goi
   san (khong tai phong ngoai — CSP font-src mac dinh 'self' tu
   default-src), do dam va gian dong qua token. */
html[data-font-family="he-thong"] {
  --font-family: system-ui, "Segoe UI", Roboto, Arial, sans-serif;
}
html[data-font-family="serif"] {
  --font-family: Georgia, "Times New Roman", "Noto Serif", serif;
}
html[data-font-family="mono"] {
  --font-family: ui-monospace, "Cascadia Mono", Consolas,
    "Liberation Mono", monospace;
}
html[data-font-family="rounded"] {
  --font-family: ui-rounded, "SF Pro Rounded", "Segoe UI", Roboto,
    Arial, sans-serif;
}
html[data-font-weight="dam"] { --fw-base: 600; }
html[data-line-height="gon"] { --lh-base: 1.4; }
html[data-line-height="thoang"] { --lh-base: 1.75; }
/* Thanh ben thu gon (GD1): chi doi chieu rong cot dieu huong. */
html[data-sidebar="rail"] { --sidebar-w: 72px; }
/* Ghi de rieng trong theme toi (frag-04 §2.7 — chu trang tren nen mau
   giu nguyen khong dat o theme toi; khong giai quyet duoc bang doi
   gia tri token). Them 1 quy tac thiet ke §2.7 bo sot: chu tab Canh
   bao active (trang tren --red toi chi 2,77:1) cung phai thanh chu
   toi (6,77:1) — cung mau §2.7, ghi ro o BAN-GIAO-T3k. */
html[data-theme="hades"] .tab .badge { color: #0b1220; }
html[data-theme="hades"] .tab.active[data-tab="alerts"] .badge {
  background: #0b1220; color: var(--red);
}
html[data-theme="hades"] .tab.active[data-tab="alerts"] {
  color: #0b1220;
}
html[data-theme="hades"] .plat { color: #0b1220; }
html[data-theme="hades"] .plat.zalo { color: #fff; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 0 12px 40px; color: var(--text);
  font-family: var(--font-family); font-weight: var(--fw-base);
  font-size: var(--fs-base); line-height: var(--lh-base);
  background: var(--page);
}
@media (min-width: 700px) {
  body { max-width: 1100px; margin: 0 auto; }
}
@media (min-width: 1000px) {
  body { max-width: 1600px; }
}
a { color: var(--accent); }
h1 { font-size: 28px; margin: 16px 0 8px; font-weight: 500; }
h2 { font-size: 23px; margin: 24px 0 8px; font-weight: 500; }
h3 { font-size: 21px; margin: 16px 0 6px; font-weight: 500; }
.sr-only {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
}
.topbar {
  display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
  border-bottom: 1px solid var(--border); padding: 12px 0;
  background: var(--glass-bg);
  backdrop-filter: blur(var(--glass-blur));
}
@media (min-width: 700px) {
  .topbar {
    position: sticky; top: 0; z-index: 5;
  }
}
.topbar .fresh { color: var(--gray); font-size: var(--fs-meta); }
.topbar-title {
  font-size: 20px; font-weight: 500; margin: 0; flex: 0 1 auto;
}
/* Ten chinh thuc tren thanh tren (04/12/2026): chi chu, khong
   nut bam; dat truoc tieu de trang, xuong dong theo flex-wrap
   cua topbar o man hep nen khong tran ngang. Ban 1.2.2: kem so
   phien ban ngay tren thanh tren de dien thoai cung thay; chu
   khong xuong dong giua ten va phien ban, man hep thi thu nho
   chu thay vi cat. */
.topbar-brand {
  font-size: 20px; font-weight: 700; color: var(--text);
  flex: 0 0 auto; white-space: nowrap;
}
.topbar-version {
  font-size: 0.78em; font-weight: 500; color: var(--text);
}
@media (max-width: 480px) {
  .topbar-brand { font-size: 16px; }
  .topbar-title { font-size: 16px; }
}
/* Nut thu/mo thanh ben (GD1): 44x44 o dau thanh tren, vi tri co
   dinh; an o tablet (luon dang bieu tuong) va mobile (thanh day). */
.sidebar-toggle { display: inline-flex; margin: 0; }
.sidebar-toggle-btn {
  width: 44px; height: 44px; min-width: 44px; min-height: 44px;
  padding: 0; border: 1px solid var(--border);
  border-radius: var(--radius-sm); background: var(--surface);
  color: var(--text); font: inherit; font-size: 20px; cursor: pointer;
}
@media (max-width: 1099px) {
  .sidebar-toggle { display: none; }
}
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
/* Nut chuyen sang/toi tren topbar (03/12/2026): 2 nut chu
   "Sáng"/"Tối", vung bam >= 44px, trang thai hien tai noi bang
   nen chinh; form POST thuong, khong handler inline. */
.theme-toggle {
  display: inline-flex; gap: 4px; margin: 0 0 0 auto;
  border: 1px solid var(--border); border-radius: var(--radius-pill);
  padding: 3px; background: var(--surface);
}
.theme-toggle-btn {
  min-height: 44px; min-width: 64px; padding: 8px 16px;
  border: none; border-radius: var(--radius-pill);
  background: transparent; color: var(--text);
  font: inherit; font-size: 16px; font-weight: 500; cursor: pointer;
}
.theme-toggle-btn.is-active {
  background: var(--primary-bg); color: var(--primary-text);
}
/* An mac dinh chip canh bao du lieu cu (P0 CSP — thay cho
   thuoc tinh style display:none inline; JS an/hien bang CSSOM, xem
   refreshOne trong APP_JS). */
.is-hidden { display: none; }
/* (SUA B4 + L2, 21/11) Thuoc tinh hidden PHAI an phan tu: luat
   tac gia `button { display: inline-block; }` (ben duoi) thang
   luat `[hidden] { display: none }` cua UA stylesheet (author >
   UA bat ke specificity), lai them `position: absolute` bien
   display thanh block — vien "N tin moi" co hidden=true van
   hien (do that tren PC: computed display:block), bam khong
   bien mat (B4). Quy tac nay (chuan cua cac bo reset) khoi phuc
   ngu nghia hidden cho MOI phan tu, ke ca nut va badge phong
   (JS bat/tat bang el.hidden). */
[hidden] { display: none !important; }
/* Khoang cach 16px tren nut submit (P0 CSP — thay cho
   thuoc tinh style margin-top:16px inline o trang dang nhap + form bot). */
.mt-16 { margin-top: 16px; }
.banner {
  border: 1px solid var(--border); border-left: 8px solid var(--yellow);
  background: var(--yellow-bg); padding: 12px; margin: 12px 0;
  border-radius: var(--radius-sm);
}
.banner.red { border-left-color: var(--red); background: var(--red-bg); }
.banner.green { border-left-color: var(--green); background: var(--green-bg); }
.banner.gray { border-left-color: var(--gray); background: var(--gray-bg); }
.notice {
  border: 1px dashed var(--border); padding: 12px; margin: 12px 0;
  border-radius: var(--radius-sm); background: var(--surface); font-size: 16px;
}
/* --- Thanh ben dieu huong (GD1 03/12/2026 — thay thanh tab ngang):
   desktop 264px nhom Dieu hanh/Kenh/Quan tri, thu gon 72px bang
   khoa sidebar; tablet 721-1099px luon dang bieu tuong 72px;
   mobile <=720px an thanh ben, dung thanh day 6 muc (.bottomnav).
   Cung mot DOM (link may chu render), thu/mo chi doi CSS theo
   data-sidebar nen hop dong DOM/JS chat khong doi. --- */
.tabs {
  display: flex; flex-direction: column; gap: 4px;
  background: var(--glass-bg); backdrop-filter: blur(var(--glass-blur));
  border-right: 1px solid var(--border);
  padding: 14px 10px; margin: 0;
}
.side-group {
  font-size: 13px; font-weight: 700; color: var(--gray);
  text-transform: uppercase; letter-spacing: 0.04em;
  margin: 14px 8px 4px;
}
.side-group:first-child { margin-top: 0; }
.tab, .side-link {
  display: flex; align-items: center; gap: 10px;
  min-height: 48px; padding: 8px 10px; border-radius: var(--radius-sm);
  border-left: 3px solid transparent;
  font-size: 17px; font-weight: 500; color: var(--text);
  text-decoration: none; position: relative;
}
.tab-icon { flex: 0 0 auto; display: inline-flex; }
.tab-label { flex: 1; min-width: 0; }
.tab.active, .side-link.is-active {
  border-left-color: var(--accent); font-weight: 700;
}
.tab.active[data-tab="all"] { background: var(--invert-bg); color: var(--invert-text); }
.tab.active[data-tab="chat"] { background: var(--purple-bg); }
.tab.active[data-tab="zalo"] { background: var(--zalo); color: #fff; }
.tab.active[data-tab="telegram"] { background: var(--telegram); color: #0b1220; }
.tab.active[data-tab="alerts"] { background: var(--red); color: #fff; }
.tab.active[data-tab="center"] { background: var(--purple); color: #fff; }
.side-link.is-active { background: var(--purple-bg); }
.tab .badge, .side-link .badge {
  background: var(--red); color: #fff; border-radius: var(--radius-pill);
  font-size: 14px; font-weight: 800; padding: 2px 9px; line-height: 1.4;
}
.tab.active[data-tab="alerts"] .badge { background: #fff; color: var(--red); }
.bottomnav { display: none; }
@media (min-width: 721px) {
  body.has-tabs, body.has-sidebar {
    margin-left: var(--sidebar-w); margin-right: auto;
  }
  .tabs {
    position: fixed; left: 0; top: 0; bottom: 0; z-index: 6;
    width: var(--sidebar-w); overflow-y: auto;
  }
}
@media (min-width: 1100px) {
  html[data-sidebar="rail"] .side-group,
  html[data-sidebar="rail"] .tab-label { display: none; }
  html[data-sidebar="rail"] .tab,
  html[data-sidebar="rail"] .side-link {
    justify-content: center; padding: 8px 4px;
  }
  html[data-sidebar="rail"] .tab .badge {
    position: absolute; top: 2px; right: 2px;
    font-size: 11px; padding: 0 5px;
  }
}
@media (min-width: 721px) and (max-width: 1099px) {
  html { --sidebar-w: 72px; }
  .side-group, .tab-label { display: none; }
  .tab, .side-link { justify-content: center; padding: 8px 4px; }
  .tab .badge {
    position: absolute; top: 2px; right: 2px;
    font-size: 11px; padding: 0 5px;
  }
}
@media (max-width: 720px) {
  body.has-tabs, body.has-sidebar {
    padding-bottom: calc(130px + env(safe-area-inset-bottom));
  }
  .tabs { display: none; }
  .bottomnav {
    display: flex; position: fixed; left: 10px; right: 10px;
    bottom: calc(10px + env(safe-area-inset-bottom)); z-index: 10;
    background: var(--glass-bg);
    backdrop-filter: blur(var(--glass-blur));
    border: 1px solid var(--border); border-radius: var(--radius-lg);
    padding: 6px 4px; gap: 2px;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.25);
  }
  .bottom-link {
    flex: 1; min-width: 0; display: flex; flex-direction: column;
    align-items: center; justify-content: center; gap: 2px;
    min-height: 52px; padding: 4px 1px; border-radius: var(--radius-sm);
    font-size: 12px; font-weight: 700; color: var(--text);
    text-decoration: none; position: relative; text-align: center;
  }
  .bottom-link.is-active { background: var(--purple-bg); }
  .bottom-link .badge {
    position: absolute; top: 2px; right: 6px;
    background: var(--red); color: #fff;
    border-radius: var(--radius-pill);
    font-size: 11px; font-weight: 800; padding: 0 6px; line-height: 1.5;
  }
  /* (SUA 07/12/2026, quyet chu nhan 17:59 + tu quyet 18:17)
     Thanh day nay co 6 muc. Buoc 1 — rut gap .bottomnav 4->2px
     + padding .bottom-link 6px 2px->4px 1px; do bang gia lap
     Chromium (vong 1): o 390px "Canh bao" het gay (1 dong),
     "Trung tam" van gay 2 dong (rong ~58px > ngan sach 56,7px
     o 12px); o 360px "Trung tam"/"Canh bao" van gay 2 dong.
     Buoc 2 theo quyet — giam font xuong 10px CHI o <=360px:
     "Trung tam" 10px ~48,3px < ngan sach 51,7px nen vua 1 dong.
     Buoc 3 (TU QUYET 18:17 07/12/2026, chu nhan cho phep test
     thu + tu quyet) — giam font xuong 11px o <=390px: "Trung
     tam" 11px ~53,2px < ngan sach 56,7px (do Liberation Bold,
     tuong duong Roboto tren dien thoai) nen vua 1 dong o 390px;
     quy tac <=360px (10px) dung SAU nen van thang o 360px.
     Chieu cao thanh day giu 66px (min-height 52 + dem khung
     6x2 + vien 1x2). */
  @media (max-width: 390px) {
    .bottom-link { font-size: 11px; }
  }
  @media (max-width: 360px) {
    .bottom-link { font-size: 10px; }
  }
}
/* --- Node bat/tat (T3, v0.2.3): tieu de node + nut chevron (form
   POST thuong) + dong tom tat khi node dong. --- */
.node { margin: 12px 0; }
@media (min-width: 1000px) {
  .node, .stats { margin: var(--gap-section) 0; }
  .cards { gap: var(--gap-section); }
}
.node-head {
  display: flex; align-items: center; gap: 8px; margin: 16px 0 8px;
}
.node-head h2 { margin: 0; flex: 1; }
.node-toggle { min-height: 44px; min-width: 44px; padding: 6px 12px; }
.node-summary { color: var(--gray); font-size: 16px; margin: 4px 0 12px; }
/* --- Huy hiệu số lượng trên tiêu đề node (đợt mẫu rẻ Hades) --- */
.node-badge {
  background: var(--secondary-bg); color: var(--secondary-text);
  border-radius: var(--radius-pill); font-size: 13px; font-weight: 700;
  padding: 1px 8px; line-height: 1.5; white-space: nowrap;
  margin-left: 6px;
}
.node-actions { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; }
/* --- Dải số (V2 §1) --- */
.stats {
  display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px;
  margin: 12px 0;
}
@media (min-width: 700px) {
  .stats { grid-template-columns: repeat(5, 1fr); }
}
.stat {
  background: var(--surface2); border: 1px solid var(--border); border-radius: var(--radius-md);
  padding: 12px; text-align: center;
}
.stats.zalo .stat { border-left: 6px solid var(--zalo); }
.stats.telegram .stat { border-left: 6px solid var(--telegram); }
.stat .num { font-size: 32px; font-weight: 800; line-height: 1.2; }
.stat .lab { font-size: 15px; color: var(--gray); }
/* --- Thẻ bot (V2 §2, phong cách C) --- */
.cards { display: grid; grid-template-columns: 1fr; gap: 12px; }
@media (min-width: 700px) {
  .cards { grid-template-columns: repeat(2, 1fr); }
}
@media (min-width: 1000px) {
  .cards { grid-template-columns: repeat(3, 1fr); }
}
.card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); padding: var(--pad-card);
  box-shadow: var(--shadow-soft);
}
.card[data-platform="zalo"] { border-left: 8px solid var(--zalo); }
.card[data-platform="telegram"] { border-left: 8px solid var(--telegram); }
.card h3 { margin-top: 0; display: flex; flex-wrap: wrap; gap: 8px;
  align-items: center; }
.card .meta { color: var(--gray); font-size: 16px; }
.card .kv { font-size: 17px; margin: 6px 0; word-break: break-word; }
.cardlink { display: inline-block; margin-top: 8px; font-weight: 700; padding: 7px 0; min-height: 44px; }
.plat {
  display: inline-block; padding: 3px 10px; border-radius: var(--radius-sm);
  font-size: 13px; font-weight: 800; letter-spacing: 0.06em; color: #fff;
  background: var(--gray); vertical-align: middle;
}
.plat.zalo { background: var(--zalo); }
.plat.telegram { background: var(--telegram); color: #0b1220; }
details { margin-top: 8px; }
details summary { cursor: pointer; font-weight: 700; color: var(--accent);
  min-height: 44px; }
.chip {
  display: inline-flex; align-items: center; gap: 6px;
  padding: 3px 12px; border-radius: var(--radius-pill);
  font-size: 15px; font-weight: 700; margin-right: 6px;
  vertical-align: middle;
}
/* Cham trang tri trong chip (GD2): mau theo chu chip, chi bo tro. */
.chip-dot {
  flex: 0 0 auto; width: 8px; height: 8px; border-radius: 50%;
  background: currentColor;
}
.chip.green { background: var(--green-bg); color: var(--green); }
.chip.yellow { background: var(--yellow-bg); color: var(--yellow); }
.chip.red { background: var(--red-bg); color: var(--red); }
.chip.gray { background: var(--gray-bg); color: var(--gray); }
.chip.blue { background: var(--blue-bg); color: var(--blue); }
/* --- Hàng chip trạng thái gateway/receiver (đợt mẫu rẻ Hades) --- */
.chips { display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
button, .btn {
  min-height: 52px; min-width: 52px; padding: 12px 20px; font-size: 17px;
  font-weight: 700; border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface); cursor: pointer; text-decoration: none; color: var(--text);
  display: inline-block; line-height: 1.4; text-align: center;
}
button.primary-action, .btn.primary-action {
  background: var(--primary-bg); border-color: var(--primary-bg);
  color: var(--primary-text);
}
button.secondary, .btn.secondary {
  background: var(--secondary-bg); border-color: var(--secondary-bg);
  color: var(--secondary-text);
}
button.danger, .btn.danger {
  background: var(--red); border-color: var(--red);
  color: var(--danger-text);
}
button:disabled, .btn.disabled {
  opacity: 0.5; cursor: not-allowed;
}
button.small { min-height: 44px; padding: 6px 14px; font-size: 16px; }
form.inline { display: inline; }
label { display: block; font-weight: 600; margin: 12px 0 4px; }
input[type="text"], input[type="password"], input[type="search"],
textarea, select {
  width: 100%; padding: 12px; font-size: 17px;
  border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface);
  color: var(--text);
}
textarea { min-height: 90px; font-family: inherit; }
.hint { color: var(--gray); font-size: 15px; margin-top: 4px; }
.error { color: var(--red); font-weight: 600; }
.field-error {
  border: 2px solid var(--red); background: var(--red-bg);
  padding: 12px; border-radius: var(--radius-sm); margin: 12px 0;
}
/* --- Lọc hoạt động / cảnh báo (V2 §4, §5) --- */
.filters {
  display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
  margin: 12px 0;
}
.filters form {
  display: flex; flex-wrap: wrap; gap: 8px; flex: 1; align-items: center;
}
.filters select { width: auto; min-width: 160px; flex: 0 1 auto; }
.filters input[type="search"] { flex: 1; min-width: 180px; }
/* Checkbox lọc "cần chủ nhân" (đợt mẫu rẻ Hades): đích chạm 44px. */
.filters label.need-owner {
  display: inline-flex; align-items: center; gap: 8px;
  min-height: 44px; font-weight: 700; margin: 0;
}
.filters input[type="checkbox"] { width: 22px; height: 22px; }
/* Nhom checkbox chon nhieu tai khoan (gop UI checkbox, 22/11):
   thay <select multiple> (bat giu Ctrl/Cmd, khong dung duoc tren
   dien thoai). Moi o la 1 label boc checkbox, dich cham >=44px. */
.field-label { display: block; font-weight: 700; margin: 12px 0 4px; }
.check-group { display: flex; flex-direction: column; gap: 2px; margin: 0 0 8px; }
.check-group .check-item {
  display: flex; align-items: center; gap: 10px;
  min-height: 44px; font-weight: 400; margin: 0; cursor: pointer;
}
.check-group input[type="checkbox"] { width: 22px; height: 22px; flex: none; }
.chipbtn {
  display: inline-flex; align-items: center; min-height: 48px;
  padding: 8px 16px; border: 1px solid var(--border); border-radius: var(--radius-pill);
  background: var(--surface); font-size: 16px; font-weight: 700; color: var(--text);
  text-decoration: none;
}
.chipbtn.active { background: var(--invert-bg);
  border-color: var(--invert-bg); color: var(--invert-text); }
/* --- Hoạt động / lịch sử --- */
.msg {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); padding: 10px 12px; margin: 8px 0;
}
.msg .head { color: var(--gray); font-size: 15px; margin-bottom: 4px; }
.msg .body { white-space: pre-wrap; word-break: break-word; }
.msg.out { background: var(--surface2); }
.msg .status { font-size: 15px; margin-top: 4px; }
/* --- Trang hiện mã bí mật (v0.6.0, T3j — ngoại lệ F18(3)) --- */
/* Mã dài ~43 ký tự không dấu cách: bắt xuống dòng ở mọi chỗ để
   không tràn màn 360px (kiểm 360px — PLAN T3j tiêu chí 11). */
.view-secret-value { overflow-wrap: anywhere; word-break: break-all;
  font-size: 15px; }
/* --- Chat trung tâm kiểu Telegram (v0.2.5, T3b — Q-C1…Q-C5) --- */
/* Bong bóng 2 bên: chủ nhân phải/nền tím nhạt, tài khoản trái/nền
   xám; tối đa 85% chiều rộng, bo 16px (phong cách Superhuman). */
.msg--owner, .msg--account { max-width: 85%; border-radius: var(--radius-md); }
@media (min-width: 1000px) {
  /* (GD3 03/12/2026) Bong bong tin ngan toi da 62% desktop. */
  .msg--owner, .msg--account { max-width: 62%; }
}
.msg--owner {
  margin-left: auto; background: var(--msg-owner-bg);
  border-color: var(--msg-owner-bg);
}
.msg--account {
  margin-right: auto; background: var(--msg-account-bg);
  border-color: var(--msg-account-bg);
}
.msg .msg-head { color: var(--gray); font-size: 15px; margin-bottom: 4px; }
.msg .msg-head strong { color: var(--text); }
.msg--owner .msg-head strong { color: var(--accent); }
.msg .msg-task { color: var(--gray); font-size: 15px; margin-bottom: 4px; }
.msg .msg-body { white-space: pre-wrap; word-break: break-word; }
/* Chip file đính kèm: nền trắng, viền 1px, bo 16px. */
.center-file-chip {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 8px 10px; margin-top: 6px; font-size: 15px;
  word-break: break-all;
}
/* Anh thu nho xem truoc (phuong an A, 21/11 — SPEC TT16): khung
   co dinh 160x120, cat 4:3 o giua (object-fit: cover), bo 12px;
   bam mo anh day du o tab moi. Chu "Dang tai anh…" nam SAU anh
   (absolute, inset 0): dang tai thi anh trong suot nen thay chu;
   anh ve thi che chu — khung khong doi co, khong nhay bo cuc.
   Tai loi: JS (APP_JS) an ca khung, chi con chip. Dien thoai
   <= 720px: 120x90. */
.center-file-preview {
  position: relative; display: block; width: 160px; height: 120px;
  margin-top: 6px; border: 1px solid var(--border); border-radius: var(--radius-sm);
  overflow: hidden; background: var(--surface2);
}
.center-file-preview-loading {
  position: absolute; inset: 0; display: flex; align-items: center;
  justify-content: center; color: var(--muted); font-size: 13px;
  text-align: center; padding: 0 8px;
}
.center-file-preview-img {
  position: relative; z-index: 1; display: block; width: 100%;
  height: 100%; object-fit: cover;
}
/* Ô nhập dính dưới khung chat (Q-C4): chỉ dính trong mục chat
   (section bọc riêng), không dính cả trang. */
.center-chat-section { position: relative; }
.center-chat-form {
  position: sticky; bottom: 0; background: var(--page);
  padding: 8px 0 12px; z-index: 1;
}
/* (DOT A #10, 21/11 — SUA L1 bo sung) Mobile <=699px: thanh tab
   co dinh chiem 78px day viewport (cao 68px + bottom: 10px) nen
   form sticky bottom: 0 cu bi tab che kin nut "Gửi" (do o 390px:
   nut [306,769,72,52], tab [10,766,370,68], tab z-index 10 >
   form 1). Day form len 90px = 78px + khe 12px. NHUNG sticky
   bottom CHI co tac dung khi cuon trang du de dua day form len
   duong dinh 754 — o vi tri doc tu nhien form van nam o flow
   (day 970 > viewport 844) nen nut van de tab 12px (L1, do that
   10:12 21/11). Vi vay L1 sua goc bang cach rut ngan form + hop
   chat 40vh (xem khoi <=720px ben duoi) de vi tri flow cua nut
   da sach tab; bottom: 90px giu lai lam luoi an toan khi cuon
   xuong day. Chi ap mobile vi desktop tab khong co dinh
   (in-flow) — desktop giu bottom: 0. */
@media (max-width: 699px) {
  .center-chat-form { bottom: 90px; }
}
.center-chat-form textarea { min-height: 48px; }
/* 360px: textarea 1 dòng riêng, hàng nút: Đính kèm trái, Gửi phải. */
.chat-form-row {
  display: flex; gap: 8px; align-items: center; margin-top: 8px;
}
.chat-form-row .file-label {
  flex: 1; min-width: 0; margin: 0; font-weight: 400;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  cursor: pointer; color: var(--accent);
}
.chat-form-row input[type="file"] {
  position: absolute; width: 1px; height: 1px; opacity: 0;
  overflow: hidden;
}
.chat-form-row button { flex: 0 0 auto; }
/* --- Danh sach phong chat trung tam (v0.3.0, T3c) --- */
/* Moi hang phong la nut submit trong form POST (khong phai link),
   nen reset dang nut thanh hang danh sach; phong dang mo nen tim
   nhat; phong luu tru chu mo + nhan "lưu trữ". */
.center-room-list { display: flex; flex-direction: column; gap: 6px;
  margin: 8px 0; }
.center-room-list .room-form { margin: 0; }
.room-row {
  display: flex; align-items: center; gap: 8px; width: 100%;
  text-align: left; padding: 8px 10px; border: 1px solid var(--border);
  border-radius: var(--radius-sm); background: var(--surface); color: var(--text);
  font: inherit; cursor: pointer;
}
.room-row--active { background: var(--purple-bg); border-color: var(--purple-bg-strong); }
.room-row .meta { color: var(--muted); }
/* Huy hieu so tin chua doc: vien nho, nen do ruou, chu trang. */
.room-badge {
  margin-left: auto; min-width: 20px; height: 20px; padding: 0 6px;
  border-radius: 10px; background: var(--wine); color: #fff;
  font-size: 12px; line-height: 20px; text-align: center;
}
/* Huy hieu "@" (tag chu nhan chua doc, v0.3.0 T3d — P7): nen tim,
   chu trang; nam sat huy hieu so (khong tu day sang phai). */
.room-badge--mention { margin-left: 4px; background: var(--purple); }
/* Ten duoc tag trong bong bóng (v0.3.0, T3d — DESIGN §8.3): dam,
   tim dam, nen tim nhat; overflow-wrap de khong tran bong bóng
   o man 360px. */
.msg-mention {
  font-weight: 500; color: var(--secondary-text);
  background: var(--secondary-bg);
  border-radius: 4px; padding: 0 2px; overflow-wrap: anywhere;
}
/* Bong bóng co tin tag chu nhan (v0.3.0, T3d): vien trai tim 4px. */
.msg--mention-owner { border-left: 4px solid var(--purple); }
/* --- Thao luan tai khoan (v0.6.0, T3l — doc 10 §3.8 §6a/§6b/§4b) --- */
/* Cham mau tai khoan gui trong dau bong bóng (theo chat_color trong
   accounts.json; chu nhan #57534e). Cham typing xanh la cua T3i
   (.room-typing-dot) GIU NGUYEN, khong doi mau. */
.msg-color-dot {
  display: inline-block; width: 10px; height: 10px; border-radius: 50%;
  margin-right: 6px; vertical-align: 1px; flex: 0 0 auto;
}
/* O loc tin theo nguoi gui tren dau khung chat tab Chat: hang rieng,
   xuong dong duoc o man 360px; select khong tran khung. */
.center-sender-filter {
  display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  margin: 8px 0;
}
.center-sender-filter select { min-width: 0; max-width: 100%; }
/* Dong "vong da dung" tren dau khung chat (khi vong hien tai cua
   phong da cham 5 luot). */
.center-round-stopped {
  background: var(--gray-bg); border: 1px solid var(--border);
  border-radius: var(--radius-sm); padding: 8px 10px; margin: 8px 0;
  font-size: 15px;
}
/* (Gop UI checkbox, 22/11) O "Gửi cho:" nay la nhom checkbox
   (.check-group), khong con la <select multiple> nua. */
/* --- Tab Chat rieng, mo hinh A (v0.6.0, T3i — DOI Q-T3-05) --- */
/* Bo cuc 2 cot: trai danh sach phong 300px + phai khung chat,
   khoang cach 2 cot 16px; dien thoai <= 720px xep doc. */
.center-chat-layout {
  display: flex; gap: 16px; align-items: flex-start;
}
.center-chat-rooms { flex: 0 0 300px; min-width: 0; }
.center-chat-main { flex: 1; min-width: 0; }
.center-chat-room-head { margin: 8px 0 4px; font-size: 18px; }
/* Dong "dang tra loi…" duoi ten phong (T3h + T3i tieu chi 24):
   hien khi worker dang tra loi trong phong dang mo; tu bien mat
   sau 90 giay (TTL typing phia hub). */
.center-typing-line { color: var(--gray); font-size: 15px;
  min-height: 24px; margin: 0 0 4px; }
/* Cham tren ten phong trong danh sach phong khi worker dang tra
   loi o phong do. */
.room-typing-dot {
  display: inline-block; width: 8px; height: 8px; border-radius: 50%;
  background: var(--typing); margin-left: 4px; flex: 0 0 auto;
}
/* Hop chat: quy tac goc 65vh, toi thieu 400px (dien thoai <= 720px:
   40vh/320px — SUA L1 21/11, da duoc chu nhan chot), 1 co, khong
   nut phong to/thu nho. (B2, 21/11) Tren desktop tab Chat hop nay
   bi ghi de bang calc(100vh - 266px) trong .center-chat-section
   (xem ben duoi); 65vh chi con hieu luc cho hop TINH trang chi
   tiet viec (ngoai section). */
.center-chat-box-wrap { position: relative; }
/* (SUA B3/B4 + L2, 21/11 — THAY anchor sticky cu) Vien "N tin
   moi" + nut "Ve cuoi" la con TRUC TIEP cua wrap (position:
   relative, KHONG cuon) nen neo absolute theo wrap: luon nam
   co dinh trong khung hien thi cua hop, khong troi theo noi
   dung khi cuon hop hay cuon trang chinh. Anchor sticky cu
   (con cuoi cua hop cuon, height: 0) DA TROI that — video B3
   vien xuong duoi day hop ~300px, do L2 o 390px vien y=869 +
   nut y=917 nam ngoai viewport 844. Khong con
   .center-chat-anchor; JS chen bong bóng bang appendChild. */
.center-chat-box {
  height: 65vh; min-height: 400px; overflow-y: auto;
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  background: var(--surface); padding: 12px;
  box-shadow: var(--shadow-soft); overscroll-behavior: contain;
}
/* Dem day vung cuon (bo sung 03/12/2026): bong bong cuoi khong
   bi cat sat mep duoi khi cuon toi day — khoang dem nay nam
   trong vung cuon (pseudo-element luon sau moi bong bong, JS
   chen bong bong bang appendChild khong cham toi). */
.center-chat-box::after {
  content: ""; display: block; height: 16px;
}
.center-chat-box--static { margin: 8px 0; }
/* Phuong an B2 (21/11 — THIET-KE-KHUNG-CHAT-B-21-11.md §3.3): hop
   chat tab Chat cao truc tiep bang calc, form day du giu nguyen
   nam duoi hop, trang cuon de toi form (danh doi da chot §1.4).
   H = chrome tren + dem day trang, tinh lai tu CSS that (UC-B-01):
   topbar 69 + h1 67 + thanh tab 90 + dem day 40 = 266px. Hop cao
   co dinh theo calc(100vh - 266px) nen margin-collapse h1/tab chi
   doi khoang cach tren hop, khong doi chieu cao hop; clientHeight
   thuc ~812px o 1080p (814 - 2px vien tren+duoi, box-sizing:
   border-box), trong dai G-BRW B-02 800-830px. (Ghi chu B2-G01:
   vien .tabs 1px x2 lam tab thuc ~92px, H chat ~268px, lech 2px
   — khong can doi code.) Tien to
   .center-chat-section la BAT BUOC: hop tinh trang chi tiet viec
   (ngoai section) giu 65vh/400px. Khong flex, khong JS, khong doi
   hang JS (D-B-03/D-B-04/D-B-05). */
/* (03/12/2026 — thiet ke MuseHub da duyet, THAY danh doi B2:
   chu nhan duyet hop chat tron chieu cao + o nhap dinh day
   that, khong con cuon trang moi toi form.) Section cao tron
   phan kha dung (100vh tru chrome 266px nhu B2), flex cot:
   hop chat co gian lay phan con lai, form nam o day section
   trong flow (khong can sticky tren desktop); cot phong cuon
   noi bo. O nhap van NGOAI fragment, vien/nut Ve cuoi van neo
   theo wrap. Mobile <=720px giu nguyen hanh vi cu (hop 40vh +
   form sticky bottom: 90px tranh thanh tab).
   (Sua loi bo cuc 03/12/2026 — nghiem thu trinh duyet that
   19:27-19:29: vung tin thu hep thanh dai mong cat chu, o
   nhap khong dinh day, nut Ve cuoi de o loc nguoi gui.)
   Nguyen nhan goc: section bi khoa cung height calc +
   min-height 560px trong khi cac muc co dinh trong cot chat
   (ten phong + dong dang tra loi, o loc nguoi gui, h2 + form
   gui tin cao ~500px voi nhom checkbox xep doc) cong lai vuot
   chieu cao section o man hinh thuong; chuoi min-height: 0 o
   layout/main/wrap cho phep wrap — muc duy nhat co duoc —
   bi ep xuong gan 0, hop tin thanh dai mong, nut Ve cuoi neo
   bottom: 25px theo wrap mong nen tran len tren de o loc.
   Cach sua: giu chieu cao xac dinh cua section (de hop tin
   + cot phong cuon noi bo nhu thiet ke) nhung nang san
   min-height tu 560px len 900px — du cho phan co dinh
   (~545px sau rut gon) + hop 320px — va dat san
   min-height 320px cho wrap + hop thay min-height: 0: khi
   phan co dinh vuot san (banner canh bao, dong vong da
   dung...), cot chat tran xuong duoi section (trang cuon
   them) thay vi ep wrap, hop khong bao gio thanh dai mong
   va nut Ve cuoi (25 + 44px) / vien tin moi (81 + 36px)
   luon nam gon trong wrap, khong de o loc nam tren wrap.
   Man cao: wrap co gian tron phan con lai, form o day
   section. Form rut gon tren desktop (checkbox Gui cho xep
   ngang, le/textarea gon hon) de giam phan co dinh, giu
   nguyen truong + ghi chu + dich cham 44px.
   (Bo sung 03/12/2026 21:35 — chu nhan thay tren trinh duyet
   that: khung chat qua be, vung tin chi khoang 1/4 man hinh,
   bong bong cuoi bi cat o day khung, o nhap nam the rieng ben
   duoi.) Nguyen nhan: san min-height 900px lam section cao hon
   vung man hinh con trong o man 1080p thuong (viewport ~1000px
   tru chrome 266px chi con ~734px) nen trang phai cuon, form
   roi xuong duoi mep man hinh thanh the rieng va vung tin
   nhin thay chi mot phan. Cach sua: bo san 900px, section cao
   tron vung con trong calc(100dvh - 190px) — chrome that sau
   GD1 (thanh tren 69 + h1 67 + dem day 40 + khe 14; thanh tab
   ngang 90px cua B2 da thanh thanh ben co dinh tu GD1) — san
   600px cho man rat thap; phan co dinh rut gon them (tieu de,
   o loc, form) de vung tin lay phan con lai; cot chat thanh
   MOT khung chung (nen + vien + bo goc + bong) chua dau phong,
   o loc, vung tin cuon va o nhap dinh day cung khung (form bo
   the rieng, chi con duong ke ngan). San vung tin 280px: nut
   Ve cuoi (25 + 44) va vien tin moi (81 + 44) van nam gon
   trong wrap. Hop dong DOM/JS giu nguyen: o nhap van ngoai
   fragment, vien/nut neo theo wrap, nhap/polling khong doi.
   (Sua 22:43 03/12/2026) Tab Chat an tieu de trang + tieu de
   muc khoi dong chay, chrome con 124px, section cao
   calc(100dvh - 124px) — xem ghi chu ngay trong khoi media. */
@media (min-width: 721px) {
  /* (Sua 03/12/2026 22:43 — tren khung chat con khoang trong
     lon giua thanh tren va dong phong dang mo.) Tab Chat an
     tieu de trang + tieu de muc khoi dong chay (van con trong
     DOM cho trinh doc man hinh), khung chat len sat thanh tren
     va cao them phan da giai phong: thanh tren 69 + khe 8 +
     dem day trang 40 + du phong 7 = 124px. */
  body.has-chat-tab > h1,
  .center-chat-section > h2 {
    position: absolute; width: 1px; height: 1px; margin: -1px;
    overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap;
  }
  .center-chat-section {
    display: flex; flex-direction: column;
    height: calc(100dvh - 124px); min-height: 600px;
    margin-top: 8px;
  }
  .center-chat-layout { flex: 1; min-height: 0; align-items: stretch; }
  .center-chat-rooms { overflow-y: auto; }
  .center-chat-main {
    display: flex; flex-direction: column; min-height: 0;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
    padding: 10px 12px;
  }
  .center-chat-room-head { margin: 0; font-size: 17px; }
  .center-typing-line { min-height: 20px; margin: 0; }
  .center-chat-main > h2 { margin: 8px 0 2px; font-size: 16px; }
  .center-sender-filter { margin: 4px 0; padding: 6px 10px; }
  .center-sender-filter label { margin: 0; }
  .center-sender-filter select { min-height: 44px; padding: 8px 12px; }
  .center-chat-box-wrap { flex: 1; min-height: 280px; display: flex; }
  .center-chat-section .center-chat-box {
    height: auto; flex: 1; min-height: 280px;
    border-radius: var(--radius-md); box-shadow: none;
  }
  .center-chat-form {
    position: static; flex: 0 0 auto; margin-top: auto;
    padding: 8px 0 2px;
  }
  .center-chat-form label,
  .center-chat-form .field-label { margin: 4px 0 2px; }
  .center-chat-form textarea { height: 52px; }
  .center-chat-form .check-group {
    flex-direction: row; flex-wrap: wrap; gap: 2px 16px;
    margin-bottom: 2px;
  }
  .center-chat-form .hint { margin-top: 2px; font-size: var(--fs-meta); }
}
/* Dong dan o cuoi tab Trung tam sang tab Chat (T3i). */
.center-chat-lead { font-size: 16px; font-weight: 500; margin: 16px 0; }
/* Vien "N tin moi" (v0.6.0, T3i): nen do ruou, chu trang, bo 16px,
   dem 8px 16px, chu 14px, weight 500; noi tren hop chat.
   (v0.6.0, NS-K21-2 — D17; SUA B3 doi moc 21/11) Cach day hop
   81px = 68px cu (frag-02 §2.4: vien khong cham nut "Ve cuoi")
   + 13px (padding-bottom 12px + border 1px cua hop) vi moc
   gio la wrap (day ngoai cua hop) thay cho anchor (day trong
   cua noi dung hop) — giu dung vi tri hien thi cu khi hop
   cuon xuong day. Khe vien-nut giu 12px: 81 - (25 + 44) = 12. */
.center-new-pill {
  position: absolute; left: 50%; bottom: 81px;
  transform: translateX(-50%); z-index: 2; pointer-events: auto;
  background: var(--wine); color: #fff; border: none; border-radius: var(--radius-md);
  padding: 8px 16px; font-size: 14px; font-weight: 500;
  /* (GD3) Vung bam vien tin moi >= 44px. */
  min-height: 44px; min-width: 0;
}
/* Nut "Ve cuoi" 44px x 44px (Q-V060-08): chi cuon, khong danh
   dau da doc. (SUA B3, 21/11) bottom 25px = 12px cu + 13px
   (padding-bottom + border cua hop), nhu vien. */
.center-scroll-bottom {
  position: absolute; right: 12px; bottom: 25px; z-index: 2;
  pointer-events: auto;
  width: 44px; height: 44px; min-width: 44px; min-height: 44px;
  padding: 0; border-radius: 50%; background: var(--surface);
  border: 1px solid var(--border); color: var(--accent); font-size: 20px;
}
/* Dong "Da toi tin cu nhat con luu…" o dau hop khi het tin cu. */
.center-oldest-line {
  text-align: center; color: var(--gray); font-size: 15px;
  padding: 8px 0;
}
/* Nen sau khung chat (chu nhan chot 23:20-23:22 03/12/2026):
   khi co phong nen (anh co san hoac anh tu tai), cot chat va
   vung tin nhan trong tab Chat trong suot/kinh nhe de anh nen
   hien qua sau cac bong bong; thanh truot do noi dieu chinh
   muc nen hien ro qua lop phu toan trang. Bong bong (.msg) +
   chip file van dac (token hex) nen chu doc ro o moi muc.
   Chu ngoai bong bong trong khung chat (dau phong, o loc, dong
   vong da dung, dong tin cu nhat, form gui tin) dat tren be
   mat dac de khong phai doc chu truc tiep tren anh. Selector
   khoanh trong .center-chat-section nen hop tinh trang chi
   tiet viec (.center-chat-box--static, ngoai section) giu dac. */
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-main {
  background: var(--glass-panel);
  -webkit-backdrop-filter: blur(var(--glass-blur)) saturate(130%);
  backdrop-filter: blur(var(--glass-blur)) saturate(130%);
  border: 1px solid var(--border); border-radius: var(--radius-lg);
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-box {
  background: transparent;
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-rooms {
  background: var(--glass-panel);
  -webkit-backdrop-filter: blur(var(--glass-blur)) saturate(130%);
  backdrop-filter: blur(var(--glass-blur)) saturate(130%);
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  padding: 10px;
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-room-head,
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-sender-filter,
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-form {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-room-head {
  padding: 8px 10px;
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-sender-filter {
  padding: 6px 10px;
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-form {
  padding: 8px 10px;
}
/* (SUA chat mobile 07/12/2026, phuong an A — BAO-CAO-CHAN-DOAN
   loi-chat-dien-thoai-07-12) Mobile + co phong nen: form dinh day
   (sticky bottom: 90px) cuon qua khung chat, nen kinh
   var(--surface) chi dac 70% nen chu/tin phia sau lo mo qua form
   (chu bong "Hoi qua trung tam", the tin, nut "Xoa tin" bi dai mo
   phu). Ep nen dac bang var(--page) kem vien tren + bong do de
   ranh gioi form/khung chat ro. Luat nay chi ap khi co phong nen,
   luc do --page chinh la nen trang dac nen gia tri tinh toan
   khong doi so voi viet cung; dong thoi tu theo theme neu gia tri
   --page doi. Dat SAU luat kinh o tren (cung do dac hieu) de thang
   theo thu tu nguon; chi ap mobile (<=699px) vi desktop form
   position: static, trang khong cuon qua form. Khong doi DOM/JS,
   khong cham loi L1. */
@media (max-width: 699px) {
  html[data-bg]:not([data-bg="none"]) .center-chat-section .center-chat-form {
    background: var(--page);
    border-top: 1px solid var(--border);
    box-shadow: var(--shadow-top);
  }
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-round-stopped {
  background: var(--surface);
}
html[data-bg]:not([data-bg="none"]) .center-chat-section .center-oldest-line {
  width: fit-content; margin: 4px auto; padding: 4px 12px;
  background: var(--surface); color: var(--text);
  border: 1px solid var(--border); border-radius: var(--radius-pill);
}
/* Huy hieu "@" tren tab Chat (tin tag chu nhan chua doc). */
.tab .badge--mention { background: var(--purple); }
@media (max-width: 720px) {
  .center-chat-layout { flex-direction: column; }
  .center-chat-rooms { flex: none; width: 100%; }
  /* (SUA L1, 21/11) Hop 50vh -> 40vh: day toan bo form len
     ~84px (o 844px) de nut "Gửi" sach thanh tab co dinh o vi
     tri doc tu nhien (do that 390px truoc sua: nut de tab 12px,
     day form tran viewport 126px). Hop van du cho vai bong bóng;
     cuon trong hop khong doi. */
  .center-chat-box { height: 40vh; min-height: 320px; }
  /* (SUA L1, 21/11) Rut ngan form o mobile: o "Gửi cho:" chi
     cao 48px (1 hang, cuon noi — chon nhieu van mo bang bo chon
     goc cua trinh duyet, khong mat chuc nang); an 2 ghi chu phu
     (F18 + doi phong mat file) chi o mobile, van hien day du o
     desktop; giu lai ghi chu cach chon nhieu + canh bao mat khau.
     Cung sticky bottom:90px (<=699px) giu form sach tab khi
     cuon xuong day. */
  .center-chat-form .hint--mobile-hide { display: none; }
  /* (Xem truoc anh phuong an A, 21/11) Thu nho 120x90 o mobile. */
  .center-file-preview { width: 120px; height: 90px; }
}
/* --- Link chung trong tab Chat (21/11 — D-LC-12/13/14/18/19/20) --- */
/* Khung muc: cung ngon ngu voi danh sach phong (nen var(--surface),
   vien 1px var(--border), bo 16px), cach danh sach phong 16px.
   Chi dung token co san, khong them mau moi (D-LC-13). */
.shared-links {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); margin-top: 16px; padding: 12px;
}
.shared-links-head {
  display: flex; align-items: center; gap: 8px;
}
.shared-links-head h3 { margin: 0; flex: 1; min-width: 0; }
.shared-links-count { color: var(--gray); font-size: 14px; }
.shared-links-toggle-form { margin: 0; }
.shared-links-toggle {
  min-width: 44px; min-height: 44px; padding: 8px 12px;
}
/* Nhan loai bang CHU (Drive/Docs/Sheets/Slides/Link), khong glyph
   icon: token co san, cap da kiem chung o T3k (toi 10,42:1, sang
   5,09:1 — D-LC-13c). */
.shared-link-kind {
  background: var(--secondary-bg); color: var(--secondary-text);
  border-radius: 8px; padding: 4px 8px; font-size: 13px;
  font-weight: 600; flex: 0 0 auto; align-self: flex-start;
}
.shared-links-list {
  list-style: none; margin: 12px 0 0; padding: 0;
}
.shared-link-row {
  display: flex; align-items: flex-start; gap: 8px;
  min-height: 44px; padding: 6px 0;
  border-top: 1px solid var(--border);
}
.shared-link-main { flex: 1; min-width: 0; }
.shared-link-main a {
  display: block; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; color: var(--accent);
}
.shared-link-domain {
  display: block; font-size: 13px; color: var(--gray);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.shared-link-delete { margin: 0; flex: 0 0 auto; }
.shared-link-delete-btn {
  width: 44px; height: 44px; min-width: 44px; min-height: 44px;
  padding: 0; font-size: 20px; line-height: 1;
}
.shared-links-add { margin-top: 12px; }
.shared-links-add label { display: block; margin: 8px 0 4px; }
.shared-links-add input { width: 100%; }
/* Focus ring cho nut/link moi theo token chung (khong them mau
   moi — D-LC-18/G-11): outline bang --accent. */
.shared-links a:focus-visible,
.shared-links button:focus-visible,
.shared-links input:focus-visible {
  outline: 2px solid var(--accent); outline-offset: 2px;
}
@media (max-width: 720px) {
  /* Chua ai bam bao gio (unset): mobile mac dinh DONG — an danh
     sach + form (desktop van mo). Khi da bam mo thi danh sach
     cuon noi bo toi da 200px (SUA THEO GIA LAP LC-NS-01, 21/11:
     160px la SUY LUAN D-LC-19, do that UC-L-10 thay hang link cao
     61px nen 160px chi lo ~2,6 hang; 200px lo ~3,3 hang, gan dung
     y do ~3,5 hang); form them nam NGOAI khung cuon. */
  .shared-links[data-state="unset"] .shared-links-list,
  .shared-links[data-state="unset"] .shared-links-add {
    display: none;
  }
  .shared-links-list { max-height: 200px; overflow-y: auto; }
}
/* --- Cảnh báo (V2 §5) --- */
.alert {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-sm); padding: 12px; margin: 8px 0;
}
.alert[data-platform="zalo"] { border-left: 8px solid var(--zalo); }
.alert[data-platform="telegram"] { border-left: 8px solid var(--telegram); }
.alert .meta { color: var(--gray); font-size: 15px; }
/* --- GD2 giao dien toan bo (03/12/2026): he the/chip/nut/huy hieu
   MuseHub cho trang Tat ca/Zalo/Telegram/Canh bao, pham vi
   .gd2-page. Be mat chua chu luon dac (var(--surface)/surface2);
   kinh chi o thanh loc (khung dieu huong cua trang). Moi bo goc/
   dem/khoang cach qua token GD1 (radius/density) nen cai dat giao
   dien ap dung duoc; mau nhan qua --accent. Tin hieu muc do giu
   nguyen do day: vien trai canh bao 8px theo muc, do nguy hiem
   khong lam mem. --- */
.gd2-page .node {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card);
}
.gd2-page .node-head { margin-top: 0; }
.gd2-page .stat {
  background: var(--surface2); border-radius: var(--radius-lg);
  box-shadow: var(--shadow-soft); padding: var(--pad-card);
  border-top: 4px solid var(--accent);
}
.gd2-page .stat[data-stat="dead"] { border-top-color: var(--red); }
.gd2-page .stat[data-stat="backlog"] { border-top-color: var(--yellow); }
.gd2-page .stat .num { font-size: 28px; font-weight: 700; }
.gd2-page .stat .lab { font-size: var(--fs-meta); }
.gd2-page .card {
  background: var(--surface2); border-radius: var(--radius-lg);
  padding: var(--pad-card);
}
.card-head { display: flex; align-items: flex-start; gap: 12px; }
.card-head-main { flex: 1; min-width: 0; }
.card-head-main h3 { margin: 0 0 6px; overflow-wrap: anywhere; }
.card-badges { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.card-alert { margin: 6px 0; }
.account-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.avatar {
  position: relative; flex: 0 0 auto; width: 44px; height: 44px;
  border-radius: 50%; display: inline-flex; align-items: center;
  justify-content: center; font-size: 18px; font-weight: 700;
  background: var(--secondary-bg); color: var(--secondary-text);
}
.avatar--small { width: 32px; height: 32px; font-size: 15px; }
.avatar--zalo { background: var(--zalo); color: #fff; }
.avatar--telegram { background: var(--telegram); color: #0b1220; }
.avatar-dot {
  position: absolute; right: -1px; bottom: -1px; width: 12px;
  height: 12px; border-radius: 50%; border: 2px solid var(--surface2);
  background: var(--gray);
}
.avatar-dot--ok { background: var(--dot-ok); }
.avatar-dot--stale { background: var(--dot-stale); }
.avatar-dot--dead { background: var(--dot-dead); }
.gd2-page .chip.red { border: 1px solid var(--red); }
.gd2-page .chip.yellow { border: 1px solid var(--yellow); }
.gd2-page .chip.green { border: 1px solid var(--green); }
.gd2-page .chip.blue { border: 1px solid var(--blue); }
.gd2-page .chip.gray { border: 1px solid var(--gray); }
.gd2-page .filters {
  background: var(--glass-bg); backdrop-filter: blur(var(--glass-blur));
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  padding: 10px; box-shadow: var(--shadow-soft);
}
.gd2-page .chipbtn.active {
  background: var(--accent); border-color: var(--accent);
  color: var(--accent-ink);
}
.gd2-page .feed-row {
  display: flex; gap: 10px; background: var(--surface2);
  border-radius: var(--radius-md); padding: var(--pad-card);
  box-shadow: var(--shadow-soft);
}
.feed-main { flex: 1; min-width: 0; }
.gd2-page .feed-row .head { font-size: var(--fs-meta); }
.gd2-page .feed-row .status { font-size: var(--fs-meta); }
.gd2-page .alert {
  background: var(--surface2); border-radius: var(--radius-md);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
}
.gd2-page .alert[data-level="red"] { border-left: 8px solid var(--red); }
.gd2-page .alert[data-level="yellow"] { border-left: 8px solid var(--yellow); }
.gd2-page .alert[data-level="blue"] { border-left: 8px solid var(--blue); }
.gd2-page .alert[data-level="gray"] { border-left: 8px solid var(--gray); }
.alert-head {
  display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
  margin-bottom: 6px;
}
.alert-text { overflow-wrap: anywhere; }
.gd2-page .alert .meta { font-size: var(--fs-meta); margin-top: 4px; }
.gd2-page .banner, .gd2-page .notice {
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card);
}
.gd2-page .cardlink {
  display: inline-flex; align-items: center; min-height: 44px;
}
.gd2-page .card .actions button, .gd2-page .card .actions .btn {
  min-height: 48px;
}
@media (max-width: 720px) {
  .gd2-page .filters select, .gd2-page .filters input[type="search"] {
    min-width: 0; flex: 1 1 140px;
  }
  .gd2-page .card .actions button, .gd2-page .card .actions .btn {
    flex: 1 1 auto;
  }
}
/* --- GD3 giao dien toan bo (03/12/2026): trang Trung tam + chi
   tiet viec + dien mao Chat theo he the MuseHub. Be mat chua chu
   luon dac (var(--surface)/surface2 + nen bong bong dac); kinh
   chi o thanh loc. Moi bo goc/dem/khoang cach/co chu qua token
   GD1 (radius/density/fs) nen cai dat giao dien ap dung duoc.
   Hop dong DOM/JS chat GĐ0 giu nguyen: chi doi lop trinh bay. --- */
/* The suc khoe trung tam + the viec/tai khoan. */
.gd3-page .center-health { grid-template-columns: repeat(2, 1fr); }
@media (min-width: 700px) {
  .gd3-page .center-health { grid-template-columns: repeat(4, 1fr); }
}
.gd3-page .center-health .stat {
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card); border-top: 4px solid var(--accent);
}
.gd3-page .center-health .stat[data-stat="overdue"] {
  border-top-color: var(--red);
}
.gd3-page .center-health .stat .num { font-size: 28px; font-weight: 700; }
.gd3-page .center-health .stat .lab { font-size: var(--fs-meta); }
.gd3-page .center-filters {
  background: var(--glass-bg); backdrop-filter: blur(var(--glass-blur));
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  padding: 10px; box-shadow: var(--shadow-soft);
}
.gd3-page .center-filters select,
.gd3-page .center-filters input[type="search"] { min-height: 44px; }
.task-card {
  background: var(--surface2); border-radius: var(--radius-lg);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
  border-left: 4px solid var(--accent);
}
.task-card--overdue { border-left: 8px solid var(--red); }
.task-card-head {
  display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
  margin-bottom: 6px;
}
.task-title-link {
  display: inline-flex; align-items: center; min-height: 44px;
  overflow-wrap: anywhere;
}
.task-card-meta {
  display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  margin-top: 4px;
}
.task-avatars { display: inline-flex; flex: 0 0 auto; }
.task-avatars .avatar { margin-left: -8px; border: 2px solid var(--surface2); }
.task-avatars .avatar:first-child { margin-left: 0; }
.account-card {
  background: var(--surface2); border-radius: var(--radius-lg);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
}
.account-card .avatar { margin-right: 6px; vertical-align: middle; }
.gd3-page .center-chat-lead {
  background: var(--surface2); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card);
}
.gd3-page .center-chat-lead a {
  display: inline-flex; align-items: center; min-height: 44px;
}
/* Form tao viec + chi tiet viec dang the. */
.gd3-form-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card); margin: var(--gap-section) 0;
}
.gd3-form-card h2 { margin-top: 0; }
.center-create-form .check-group,
.gd3-task-detail .check-group {
  flex-direction: row; flex-wrap: wrap; gap: 8px;
}
.center-create-form .check-item,
.center-chat-form .check-item,
.gd3-task-detail .check-item {
  border: 1px solid var(--border); border-radius: var(--radius-pill);
  padding: 6px 14px; background: var(--surface);
}
.check-group input[type="radio"] { width: 22px; height: 22px; flex: none; }
.task-head-card {
  background: var(--surface2); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card); margin: 8px 0;
}
.task-head-card h1 { margin-top: 0; overflow-wrap: anywhere; }
.task-body-card {
  background: var(--surface2); border-radius: var(--radius-lg);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
}
.person-card {
  display: flex; gap: 10px; align-items: center;
  background: var(--surface2); border-radius: var(--radius-md);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
}
.history-card {
  background: var(--surface2); border-radius: var(--radius-md);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
}
/* Avatar tai khoan trong chat: tron chu cai 36px theo mau tai
   khoan (nen to qua data-color + JS, chu chon theo tuong phan). */
.avatar--chat { width: 36px; height: 36px; font-size: 16px; }
.avatar--ink-light { color: #fff; }
.avatar--ink-dark { color: #0b1220; }
.avatar.msg-color-dot { margin-right: 0; }
.msg .msg-head {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.room-row .avatar { flex: 0 0 auto; }
/* The bao cao cho tin dai: toi da 860px, be mat dac, chu co so
   (mac dinh 18px)/1.55, khoi mono ma bam + nut Sao chep. */
.msg--report {
  max-width: 860px; margin-left: 0; margin-right: auto;
  background: var(--surface); border: 1px solid var(--border);
  border-left: 4px solid var(--accent);
  border-radius: var(--radius-lg); padding: var(--pad-card);
  box-shadow: var(--shadow-soft);
}
.msg--owner.msg--report { border-left-color: var(--purple); }
.msg--report.msg--mention-owner { border-left-color: var(--purple); }
.msg .msg-body--report {
  font-size: var(--fs-base); line-height: var(--lh-base);
  white-space: normal;
}
.report-p { margin: 0 0 12px; }
.report-list { margin: 0 0 12px; padding-left: 24px; }
.hash-block {
  display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
  background: var(--surface2); border: 1px solid var(--border);
  border-radius: var(--radius-sm); padding: 8px 10px; margin: 0 0 12px;
}
.hash-value {
  font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
  font-size: 14px; word-break: break-all; flex: 1; min-width: 0;
}
.hash-chip {
  font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
  font-size: 14px; background: var(--surface2);
  border: 1px solid var(--border); border-radius: 4px; padding: 0 4px;
  overflow-wrap: anywhere;
}
.hash-inline {
  display: inline-flex; gap: 6px; align-items: center; flex-wrap: wrap;
}
.hash-copy { min-height: 44px; min-width: 44px; padding: 8px 14px; font-size: 15px; }
.hash-copy--small { padding: 6px 10px; font-size: 14px; }
.report-actions { margin-top: 8px; }
.report-read-btn { min-height: 44px; padding: 8px 16px; font-size: 15px; }
/* Che do doc toan man hinh: lop phu dac, cot doc 720px (JS trong
   APP_JS doi lop .msg--reading, khong JS inline). */
.msg.msg--reading {
  position: fixed; inset: 0; z-index: 60; max-width: none;
  margin: 0; border-radius: 0; overflow-y: auto;
  background: var(--surface); padding: 24px 16px;
}
.msg--reading .msg-head,
.msg--reading .msg-task,
.msg--reading .msg-body--report,
.msg--reading .report-actions,
.msg--reading .center-file-chip {
  max-width: 720px; margin-left: auto; margin-right: auto;
}
/* Thanh nhap dang the + loc nguoi gui kinh (khung dieu huong). */
.gd3-chat .center-chat-form {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: 12px;
}
.gd3-chat .center-sender-filter {
  background: var(--glass-bg); backdrop-filter: blur(var(--glass-blur));
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  padding: 8px 10px; box-shadow: var(--shadow-soft);
}
.gd3-chat .center-sender-filter select { min-height: 44px; }
/* (Bo sung 03/12/2026) Desktop: o nhap nam TRONG khung chat
   chung (.center-chat-main da la the khung), khong con the
   rieng ben duoi — chi duong ke ngan tren form. Mobile giu the
   rieng + sticky nhu cu. */
@media (min-width: 721px) {
  .gd3-chat .center-chat-form {
    background: transparent; border: none;
    border-top: 1px solid var(--border); border-radius: 0;
    box-shadow: none; padding: 8px 0 2px;
  }
}
@media (max-width: 720px) {
  .msg--report { max-width: 100%; }
  .gd3-page .center-filters select,
  .gd3-page .center-filters input[type="search"] {
    min-width: 0; flex: 1 1 140px;
  }
  .task-card-meta { align-items: flex-start; }
  .hash-block { flex-direction: column; align-items: stretch; }
  .hash-copy { align-self: flex-start; }
  .gd3-chat .center-chat-form { padding: 10px; }
  .msg.msg--reading { padding: 16px 12px; }
}
/* --- GD4 giao dien toan bo (03/12/2026): trang Tai khoan + Cai
   dat chung theo he the MuseHub. Be mat chua chu luon dac
   (surface/surface2); kinh chi o muc luc Cai dat (khung dieu
   huong cua trang). Moi bo goc/dem/khoang cach/co chu qua token
   GD1. Vung bam moi >= 44px; mobile 390px xep 1 cot, khong tran
   ngang theo cau truc CSS. --- */
.gd4-page { min-width: 0; }
.account-back-link, .settings-back-link, .settings-inline-link {
  display: inline-flex; align-items: center; min-height: 44px;
}
.gd4-accounts-page .account-cards { grid-template-columns: 1fr; }
@media (min-width: 900px) {
  .gd4-accounts-page .account-cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.account-manage-card {
  background: var(--surface2); border-radius: var(--radius-lg);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
  border-left: 4px solid var(--accent); min-width: 0;
}
.account-manage-card[data-center-state="not-participating"] {
  border-left-color: var(--gray);
}
.account-card-head {
  display: flex; align-items: flex-start; gap: 12px; flex-wrap: wrap;
}
.gd4-accounts-page .account-card-head .avatar {
  width: 52px; height: 52px; font-size: 22px;
  border: 2px solid var(--surface2);
}
.account-card-title { flex: 1; min-width: 0; }
.account-card-title h3 { margin: 0 0 4px; overflow-wrap: anywhere; }
.account-card-title .meta {
  font-size: var(--fs-meta); overflow-wrap: anywhere;
}
.account-status-row {
  display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
  margin: 8px 0;
}
.account-subcard {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: var(--pad-card);
  margin-top: 12px; min-width: 0;
}
.account-subcard h4 {
  margin: 0 0 8px; font-size: 19px; font-weight: 500;
}
.account-subhead { font-weight: 700; margin-top: 12px; }
.account-bot-list {
  list-style: none; margin: 0; padding: 0;
  display: flex; flex-direction: column; gap: 6px;
}
.account-bot-list li {
  display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
  min-width: 0;
}
.bot-link {
  display: inline-flex; align-items: center; min-height: 44px;
  padding: 8px 12px; border: 1px solid var(--border);
  border-radius: var(--radius-pill); background: var(--surface2);
  overflow-wrap: anywhere; min-width: 0;
}
.account-alert-form, .account-rename-form {
  display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
}
.account-alert-form label { margin: 0; }
.account-alert-form select {
  width: auto; flex: 1 1 220px; min-width: 0; min-height: 44px;
}
.account-rename-form input[type="text"] {
  flex: 1 1 180px; min-width: 0; min-height: 44px;
}
.account-delete-form { margin-top: 8px; }
.gd4-accounts-page .account-manage-card .actions button,
.gd4-accounts-page .account-manage-card .actions .btn {
  min-height: 48px;
}
.gd4-settings-page .toc {
  background: var(--glass-bg); backdrop-filter: blur(var(--glass-blur));
  border: 1px solid var(--border); border-radius: var(--radius-lg);
  padding: 10px; box-shadow: var(--shadow-soft);
}
.gd4-settings-page .toc a {
  display: inline-flex; align-items: center; min-height: 44px;
  padding: 8px 12px; margin: 2px; border: 1px solid var(--border);
  border-radius: var(--radius-pill); background: var(--surface);
  color: var(--text); text-decoration: none;
}
.settings-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card); margin: var(--gap-section) 0;
  min-width: 0;
}
.settings-card h2 { margin-top: 0; }
.settings-card h3 {
  margin: 20px 0 8px; font-size: 20px; font-weight: 500;
}
.gd4-settings-page input[type="number"] {
  width: 100%; min-height: 44px; padding: 12px; font-size: 17px;
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--text);
}
.gd4-settings-page input[type="text"],
.gd4-settings-page select { min-height: 44px; }
.gd4-settings-page fieldset label {
  display: flex; align-items: center; gap: 10px;
  min-height: 48px; margin: 6px 0;
}
.gd4-settings-page input[type="checkbox"],
.gd4-settings-page input[type="radio"] {
  width: 22px; height: 22px; flex: 0 0 auto;
  accent-color: var(--accent);
}
.appearance-group {
  background: var(--surface2); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: var(--pad-card);
  margin: 12px 0; min-width: 0;
}
.appearance-group legend { font-weight: 700; padding: 0 6px; }
.appearance-options {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}
.gd4-settings-page .appearance-option {
  display: flex; align-items: center; gap: 10px;
  min-height: 52px; margin: 0; padding: 10px 12px;
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--text); cursor: pointer;
  min-width: 0;
}
.appearance-option:has(> input:checked) {
  background: var(--secondary-bg); border-color: var(--accent);
  box-shadow: var(--shadow-soft);
}
.appearance-option:focus-within {
  outline: 2px solid var(--accent); outline-offset: 2px;
}
.appearance-option-main {
  display: flex; align-items: center; gap: 8px; min-width: 0;
}
.appearance-option-label { overflow-wrap: anywhere; }
.appearance-option-note {
  margin-left: auto; color: var(--gray); font-size: var(--fs-meta);
}
/* The chon nen gon (sua 03/12/2026 22:44 — the nen cao thua,
   ten nen xep chu doc): luoi rieng cot rong hon de anh thu nho
   + ten nam ngang mot dong, the thap 56px, ten chi ngat tai
   khoang trang (khong cat giua chu). */
.appearance-options--bg {
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
}
.gd4-settings-page .appearance-option--bg {
  min-height: 56px; padding: 8px 10px;
}
.appearance-option--bg .appearance-option-main { flex: 1; }
.appearance-option--bg .appearance-option-label {
  overflow-wrap: normal; word-break: normal;
}
.appearance-option--bg .appearance-option-note {
  flex: 0 0 auto; white-space: nowrap;
}
.appearance-swatch {
  width: 28px; height: 28px; flex: 0 0 auto; border-radius: 50%;
  border: 1px solid var(--border);
}
.appearance-swatch--tim { background: var(--purple); }
.appearance-swatch--xanh-duong { background: var(--swatch-xanh-duong); }
.appearance-swatch--xanh-ngoc { background: var(--swatch-xanh-ngoc); }
.appearance-swatch--hong-dam { background: var(--swatch-hong-dam); }
.appearance-bg-thumb {
  width: 36px; height: 28px; flex: 0 0 auto;
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface2); background-size: cover;
  background-position: center;
}
.appearance-bg-thumb--be-am { background-image: url("/static/bg/be-am"); }
.appearance-bg-thumb--xanh-suong {
  background-image: url("/static/bg/xanh-suong");
}
.appearance-bg-thumb--dem-sau { background-image: url("/static/bg/dem-sau"); }
.appearance-bg-thumb--tim-khoi {
  background-image: url("/static/bg/tim-khoi");
}
.appearance-bg-thumb--custom {
  background-image: url("/static/bg-custom");
}
/* Anh thu nho bo 10 nen anh co san: lon hon mau gradient de nhan
   ra anh; anh lay tu route cung nguon nhu nen trang. */
.appearance-bg-thumb--photo { width: 56px; height: 36px; }
.appearance-bg-thumb--vu-tru { background-image: url("/static/bg/vu-tru"); }
.appearance-bg-thumb--thien-nhien { background-image: url("/static/bg/thien-nhien"); }
.appearance-bg-thumb--anime { background-image: url("/static/bg/anime"); }
.appearance-bg-thumb--thanh-pho-tuong-lai { background-image: url("/static/bg/thanh-pho-tuong-lai"); }
.appearance-bg-thumb--bien-dao { background-image: url("/static/bg/bien-dao"); }
.appearance-bg-thumb--nui-tuyet-1 { background-image: url("/static/bg/nui-tuyet-1"); }
.appearance-bg-thumb--nui-tuyet-2 { background-image: url("/static/bg/nui-tuyet-2"); }
.appearance-bg-thumb--hoa-anh-dao-1 { background-image: url("/static/bg/hoa-anh-dao-1"); }
.appearance-bg-thumb--hoa-anh-dao-2 { background-image: url("/static/bg/hoa-anh-dao-2"); }
.appearance-bg-thumb--sa-mac { background-image: url("/static/bg/sa-mac"); }
/* Mau phong chu (bo sung 03/12/2026): chu "Aa" theo tung phong
   he thong de xem truoc, cung stack voi token --font-family. */
.appearance-ff-sample { font-size: 18px; line-height: 1; }
.appearance-ff-sample--he-thong {
  font-family: system-ui, "Segoe UI", Roboto, Arial, sans-serif;
}
.appearance-ff-sample--serif {
  font-family: Georgia, "Times New Roman", "Noto Serif", serif;
}
.appearance-ff-sample--mono {
  font-family: ui-monospace, "Cascadia Mono", Consolas,
    "Liberation Mono", monospace;
}
.appearance-ff-sample--rounded {
  font-family: ui-rounded, "SF Pro Rounded", "Segoe UI", Roboto,
    Arial, sans-serif;
}
.appearance-fw-sample--dam { font-weight: 700; }
/* Thanh truot do noi phong nen (bo sung 22:47, chot chieu
   23:22 03/12/2026): keo chinh 0-100%, 100% nen hien ro nhat,
   so phan tram hien ben phai (JS cap nhat khi keo, tat JS van
   luu duoc qua form thuong). */
.bg-overlay-slider {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
}
.bg-overlay-slider label { font-weight: 700; }
.bg-overlay-slider input[type="range"] {
  flex: 1; min-width: 0; min-height: 44px;
  accent-color: var(--accent);
}
.bg-overlay-slider output {
  min-width: 56px; text-align: right; font-weight: 700;
}
.bg-overlay-scale {
  display: flex; justify-content: space-between; gap: 8px;
  color: var(--gray); font-size: var(--fs-meta);
}
/* Form tai/go anh nen tu chon (bo sung 03/12/2026). */
.bg-custom-form { margin: 12px 0; }
.bg-custom-form input[type="file"] { min-height: 44px; }
.appearance-theme-sample {
  width: 28px; height: 28px; flex: 0 0 auto; border-radius: 50%;
  border: 1px solid var(--border); background: #fff;
}
.appearance-theme-sample--dark { background: #0b1220; }
.appearance-theme-sample--system { background: var(--secondary-bg); }
.appearance-font-sample { font-weight: 700; line-height: 1; }
.appearance-font-sample--nho { font-size: 16px; }
.appearance-font-sample--vua { font-size: 18px; }
.appearance-font-sample--lon { font-size: 20px; }
.appearance-radius-sample {
  width: 28px; height: 28px; flex: 0 0 auto;
  background: var(--secondary-bg); border: 1px solid var(--accent);
}
.appearance-radius-sample--vuong { border-radius: 6px; }
.appearance-radius-sample--vua { border-radius: 16px; }
.appearance-radius-sample--tron { border-radius: 28px; }
.settings-table-wrap { overflow-x: auto; }
.settings-table-wrap table { min-width: 480px; }
/* Dong phien ban cuoi trang Cai dat (04/12/2026): chu phu,
   khong phai o sua. */
.app-version {
  color: var(--gray); font-size: var(--fs-meta); margin: 24px 0 8px;
}
@media (max-width: 720px) {
  .appearance-options {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .appearance-options--bg { grid-template-columns: 1fr; }
  .account-alert-form select,
  .account-rename-form input[type="text"] { flex-basis: 100%; }
  .account-card-head .chip { margin-right: 0; }
}
/* --- GD5+GD6 giao dien toan bo (03/12/2026): Kho file, chi tiet
   bot, dang nhap theo he the MuseHub. Be mat chua chu luon dac
   (surface/surface2); kinh khong dung tren vung chu. Desktop Kho
   file giu bang du cot (ke ca Vi tri luu); mobile <=720px chuyen
   tung hang thanh the doc nhan data-label. Moi bo goc/dem/co chu
   qua token GD1; vung bam moi >= 44px; mobile 390px khong tran
   ngang theo cau truc CSS (min-width: 0 + overflow-wrap). --- */
.gd5-page { min-width: 0; }
.files-back-link, .bot-detail-back {
  display: inline-flex; align-items: center; min-height: 44px;
}
.files-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card); margin: var(--gap-section) 0;
  min-width: 0;
}
.files-filter label { margin-top: 8px; }
.files-filter input[type="text"], .files-filter select {
  min-height: 44px;
}
.files-table-wrap { overflow-x: auto; }
/* (Bo sung 03/12/2026 — chu nhan thay tren trinh duyet that:
   cot hanh dong qua hep lam chu "Xoa" xuong dong "Xo / a", vai
   cot khac cung hep gay xuong dong vun.) Bang co chieu rong
   toi thieu va cuon ngang trong khung .files-table-wrap thay
   vi ep cot; cot ngan (dung luong, ngay, phong, hanh dong) giu
   chu mot dong, cot dai (ten file, vi tri luu) van xuong dong
   duoc. Mobile <=720px bang chuyen thanh the (min-width ve 0 o
   khoi mobile ben duoi) nen khong tran ngang 390px. */
.files-table { width: 100%; min-width: 1424px; border-collapse: collapse; }
.files-table th, .files-table td {
  padding: 10px 8px; text-align: left; vertical-align: top;
  border-bottom: 1px solid var(--border); min-width: 0;
  overflow-wrap: anywhere;
}
/* (Sua 03/12/2026 22:42 — nghiem thu trinh duyet that: cot Xoa
   da dat nhung cot Nguoi gui con tach ten tai khoan thanh hai
   dong, cot Vi tri luu tach cuoi duong dan.) Moi cot co be
   rong toi thieu rieng; cot ngan giu mot dong, Vi tri luu chi
   ngat tai dau gach (HTML chen <wbr> sau dau gach), Trang thai
   chi ngat tai khoang trang. Tong be rong toi thieu cac cot =
   1424px (be rong toi thieu cua bang) nen bang cuon ngang
   trong khung thay vi ep cot o man hep. */
.files-table .file-select { min-width: 48px; }
.files-table .file-name { min-width: 220px; }
.files-table .file-size {
  min-width: 110px; white-space: nowrap; overflow-wrap: normal;
}
.files-table .file-sender {
  min-width: 200px; white-space: nowrap; overflow-wrap: normal;
  word-break: keep-all;
}
.files-table .file-date {
  min-width: 140px; white-space: nowrap; overflow-wrap: normal;
}
.files-table .file-room {
  min-width: 170px; white-space: nowrap; overflow-wrap: normal;
}
.files-table .file-store {
  min-width: 280px; overflow-wrap: normal; word-break: normal;
}
.files-table .file-state {
  min-width: 160px; overflow-wrap: normal; word-break: normal;
}
.files-current-store { overflow-wrap: normal; word-break: normal; }
.files-table .file-actions {
  min-width: 96px; white-space: nowrap; overflow-wrap: normal;
}
.files-table .file-actions button {
  white-space: nowrap; min-height: 44px;
}
.files-table tbody tr { min-height: var(--row-h); }
.files-table .file-name a {
  display: inline-flex; align-items: center; min-height: 44px;
  overflow-wrap: anywhere;
}
.files-table input[type="checkbox"] {
  width: 22px; height: 22px; accent-color: var(--accent);
}
.gd5-files-page .check-item {
  display: flex; align-items: flex-start; gap: 10px;
  min-height: 44px; margin: 12px 0 0;
}
.gd5-files-page .actions button { min-height: 48px; }
.bot-detail-hero {
  display: flex; align-items: flex-start; gap: 14px; flex-wrap: wrap;
  background: var(--surface2); border-radius: var(--radius-lg);
  padding: var(--pad-card); box-shadow: var(--shadow-soft);
  border-top: 4px solid var(--accent); min-width: 0;
  margin: var(--gap-section) 0;
}
.gd5-bot-detail .bot-detail-hero .avatar {
  width: 56px; height: 56px; font-size: 24px;
  border: 2px solid var(--surface2);
}
.bot-detail-title { flex: 1; min-width: 0; }
.bot-detail-title h1 { margin: 0 0 4px; overflow-wrap: anywhere; }
.bot-detail-title .meta {
  font-size: var(--fs-meta); overflow-wrap: anywhere;
}
.gd5-bot-detail .node {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card); margin: var(--gap-section) 0;
  min-width: 0;
}
.gd5-bot-detail .node h2 { margin-top: 0; }
.gd5-bot-detail .kv, .gd5-bot-detail .notice,
.gd5-bot-detail .banner, .gd5-bot-detail .hint {
  overflow-wrap: anywhere;
}
.gd5-bot-detail .actions button, .gd5-bot-detail .actions .btn,
.gd5-bot-detail form.inline button { min-height: 48px; }
.gd5-bot-detail dl.config { overflow-wrap: anywhere; }
.gd5-bot-detail .history li { overflow-wrap: anywhere; }
.gd5-bot-detail pre.log { overflow-x: auto; }
.gd6-login {
  display: flex; justify-content: center; padding: 24px 12px;
  min-width: 0;
}
.login-card {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-lg); box-shadow: var(--shadow-soft);
  padding: var(--pad-card); width: 100%; max-width: 440px;
  min-width: 0;
}
.login-brand {
  margin: 0 0 8px; font-size: 22px; font-weight: 700;
  color: var(--text);
}
.login-card h1 { margin-top: 0; }
.login-card input[type="password"] { min-height: 48px; }
.login-card .primary-action { min-height: 52px; width: 100%; }
@media (max-width: 720px) {
  .files-table thead { display: none; }
  .files-table { min-width: 0; }
  .files-table, .files-table tbody, .files-table tr,
  .files-table td { display: block; width: 100%; }
  .files-table tr.file-row {
    background: var(--surface2); border: 1px solid var(--border);
    border-radius: var(--radius-md); padding: var(--pad-card);
    margin: 0 0 12px;
  }
  .files-table tr.file-row--empty { padding: var(--pad-card); }
  .files-table td {
    border-bottom: none; padding: 6px 0;
  }
  .files-table td::before {
    content: attr(data-label); display: block;
    font-size: var(--fs-meta); color: var(--gray); font-weight: 700;
  }
  .files-table td.file-select::before,
  .files-table td.file-actions::before { display: none; }
  .files-table .file-actions button { min-height: 44px; }
  .bot-detail-hero { flex-direction: column; }
  .gd6-login { padding: 16px 8px; }
}
/* --- Dải sức khỏe + bảng ngày (trang chi tiết) --- */
.health { display: flex; flex-wrap: wrap; gap: 3px; margin: 8px 0; }
.dot {
  display: inline-block; width: 14px; height: 14px; border-radius: 50%;
}
.dot.ok { background: var(--dot-ok); }
.dot.stale { background: var(--dot-stale); }
.dot.dead { background: var(--dot-dead); }
.dot.unknown { background: var(--border); }
table { border-collapse: collapse; width: 100%; }
th, td {
  border-bottom: 1px solid var(--border); padding: 10px 8px;
  text-align: left; vertical-align: top; font-size: 16px;
}
table.daily th { background: var(--surface); }
pre.log {
  background: var(--log-bg); color: var(--log-text); padding: 12px;
  border-radius: var(--radius-sm);
  font-size: 14px; overflow-x: auto; white-space: pre-wrap;
  word-break: break-word;
}
.pager { display: flex; gap: 8px; align-items: center; margin: 16px 0; }
.secret-box {
  border: 2px solid var(--yellow); background: var(--yellow-bg);
  padding: 12px; border-radius: var(--radius-sm); margin: 12px 0;
}
.secret-box code {
  display: block; word-break: break-all; background: var(--surface);
  padding: 8px; border: 1px solid var(--border); border-radius: 8px;
  margin: 6px 0; font-size: 15px;
}
dl.config { margin: 8px 0; }
dl.config dt { font-weight: 600; }
dl.config dd { margin: 0 0 8px; }
ul.alerts { list-style: none; padding: 0; margin: 8px 0; }
ul.alerts li { margin: 6px 0; }
"""


def _bg_overlay_css():
    """Sinh quy tac alpha cho do noi phong nen 0..100% (23:22 03/12/2026).

    Thanh truot gui phan tram DO NOI nguyen: 100% phong nen
    hien hoan toan, 0% nen diu nhat. Alpha lop phu mau nen
    trang = 100 - do noi (100% -> alpha 0, 0% -> alpha 1,
    50% -> alpha 0.5 nhu mac dinh cu). Moi muc co mot quy tac
    ``--bg-overlay`` rieng cho theme sang, theme toi Hades va
    theme tu dong (media prefers-color-scheme: dark) de trang
    dung ngay ca khi tat JS. Mau lop phu giu nguyen mau nen
    trang cua tung theme (sang 242,240,235; toi 4,6,15). Ten
    khoa/thuoc tinh ``bg-overlay`` giu nguyen de khong doi du
    lieu da luu; chi nghia cua gia tri doi theo chot 23:22.
    """

    def _alpha(prominence):
        overlay = 100 - prominence
        if overlay == 0:
            return "0"
        if overlay == 100:
            return "1"
        return ("0.%02d" % overlay).rstrip("0")

    lines = []
    for pct in range(101):
        alpha = _alpha(pct)
        lines.append(
            'html[data-bg-overlay="%d"] '
            '{ --bg-overlay: rgba(242, 240, 235, %s); }'
            % (pct, alpha))
        lines.append(
            'html[data-theme="hades"][data-bg-overlay="%d"] '
            '{ --bg-overlay: rgba(4, 6, 15, %s); }' % (pct, alpha))
    lines.append("@media (prefers-color-scheme: dark) {")
    for pct in range(101):
        lines.append(
            '  html[data-theme="system"][data-bg-overlay="%d"] '
            '{ --bg-overlay: rgba(4, 6, 15, %s); }'
            % (pct, _alpha(pct)))
    lines.append("}")
    return "\n".join(lines)


APP_CSS += "\n" + _bg_overlay_css() + "\n"
from pc.ui.ui_toa_soan_css import TOA_SOAN_CSS as _TOA_SOAN_CSS
APP_CSS += "\n" + _TOA_SOAN_CSS + "\n"

APP_JS = """
// Làm tươi fragment: polling, dừng khi tab ẩn, backoff khi mất kết nối,
// bỏ qua lượt làm tươi khi người dùng đang gõ/chọn trong fragment.
(function () {
  "use strict";
  var STALE_AFTER_MS = 60000;

  function hasFocus(el) {
    var active = document.activeElement;
    return active && el.contains(active) &&
      /^(INPUT|SELECT|TEXTAREA)$/.test(active.tagName);
  }

  // (P0 CSP — doi SỬA LỖI UI, 21/11/2026) To mau cham tai khoan
  // (.msg-color-dot) tu thuoc tinh data-color qua CSSOM: gan qua
  // el.style.* bang JS KHONG bi CSP chan (chi thuoc tinh style
  // trong HTML moi bi chan). Goi sau moi lan noi dung chua cham
  // mau duoc render/chen vao trang — xem 4 diem goi ben duoi.
  function paintColorDots(root) {
    if (!root || !root.querySelectorAll) { return; }
    root.querySelectorAll(".msg-color-dot[data-color]")
      .forEach(function (dot) {
        dot.style.background = dot.getAttribute("data-color");
      });
  }

  // (22:47, chot chieu 23:22 03/12/2026) Thanh truot do noi
  // phong nen: cap nhat so phan tram ngay khi keo; gia tri chi
  // luu khi bam Luu giao dien (form POST thuong, tat JS van
  // dung duoc).
  document.addEventListener("input", function (event) {
    var slider = event.target;
    if (!slider || slider.id !== "bg-overlay") { return; }
    var output = document.getElementById("bg-overlay-value");
    if (output) { output.textContent = slider.value + "%"; }
  });

  // (GD3 03/12/2026) Nut Sao chep ma bam trong the bao cao: lang
  // nghe tap trung o document nen bong bong chen qua polling van
  // bam duoc; ma day du nam o data-copy. Du phong textarea nhu
  // nut sao chep ma bi mat hien co.
  document.addEventListener("click", function (event) {
    var btn = event.target && event.target.closest ?
      event.target.closest(".hash-copy") : null;
    if (!btn) { return; }
    var text = btn.getAttribute("data-copy") || "";
    function done() {
      var old = btn.textContent;
      btn.textContent = "Đã chép";
      setTimeout(function () { btn.textContent = old; }, 1500);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, done);
    } else {
      var area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      document.body.removeChild(area);
      done();
    }
  });

  // (GD3) Che do doc toan man hinh cho the bao cao: doi lop
  // .msg--reading tren bong bong (CSS phu kin man hinh, cot doc
  // 720px); Esc dong va tra tieu diem ve nut mo. Khong route moi,
  // khong JS inline — chi APP_JS nay.
  function setReading(msg, on) {
    if (!msg) { return; }
    msg.classList.toggle("msg--reading", on);
    var btn = msg.querySelector(".report-read-btn");
    if (btn) {
      btn.setAttribute("aria-expanded", on ? "true" : "false");
      btn.textContent = on ? "Đóng" : "Đọc toàn màn hình";
      if (!on) { btn.focus(); }
    }
  }
  document.addEventListener("click", function (event) {
    var btn = event.target && event.target.closest ?
      event.target.closest(".report-read-btn") : null;
    if (!btn) { return; }
    var msg = btn.closest(".msg");
    setReading(msg, !(msg && msg.classList.contains("msg--reading")));
  });
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") { return; }
    var open = document.querySelector(".msg--reading");
    if (open) { setReading(open, false); }
  });

  // (Xem truoc anh phuong an A, 21/11) Anh thu nho loi (404/file
  // bi xoa): an ca khung preview, chi con chip file ben duoi.
  // Khong dung onerror inline (CSP cam handler inline) — lang
  // nghe tap trung o document (su kien error khong noi bot nen
  // dung capture). Anh loi truoc khi script chay thi quet 1 lan
  // o DOMContentLoaded (complete + naturalWidth 0).
  function hideBrokenPreview(img) {
    var wrap = img.closest ? img.closest(".center-file-preview") : null;
    if (wrap) { wrap.hidden = true; }
  }
  document.addEventListener("error", function (event) {
    var target = event.target;
    if (target && target.classList &&
        target.classList.contains("center-file-preview-img")) {
      hideBrokenPreview(target);
    }
  }, true);
  document.addEventListener("DOMContentLoaded", function () {
    var imgs = document.querySelectorAll(".center-file-preview-img");
    for (var i = 0; i < imgs.length; i++) {
      if (imgs[i].complete && imgs[i].naturalWidth === 0) {
        hideBrokenPreview(imgs[i]);
      }
    }
  });

  // (Link chung, D-LC-18/G-11 — SUA THEO AUDIT A-NS-01, 21/11)
  // Khi trang thai thu gon la "unset", may chu khong biet co man
  // hinh nguoi xem nen luon render aria-expanded="false" theo
  // mobile-dong; tren desktop (>= 721px, nguoc voi media query
  // max-width: 720px ben CSS) muc dang MO san nen sua thanh
  // "true" cho dung trang thai hien thi that (trinh doc man
  // hinh). Chi sua thuoc tinh aria, khong doi nhan nut hay
  // data-state; mobile giu nguyen "false".
  document.addEventListener("DOMContentLoaded", function () {
    if (!window.matchMedia ||
        !window.matchMedia("(min-width: 721px)").matches) { return; }
    document.querySelectorAll(
      '.shared-links[data-state="unset"] .shared-links-toggle')
      .forEach(function (btn) {
        btn.setAttribute("aria-expanded", "true");
      });
  });

  function refreshOne(el, delayMs, failures) {
    var url = el.getAttribute("data-fragment-url");
    if (!url) { return; }
    if (document.visibilityState === "hidden") {
      schedule(el, delayMs, 0);
      return;
    }
    if (hasFocus(el)) {
      // Đang gõ ô tìm kiếm / chọn bộ lọc: để yên, hẹn lượt sau để
      // nội dung đang nhập không bị fragment mới xóa mất.
      schedule(el, delayMs, failures);
      return;
    }
    // P1 (sua sau audit PC): luu gia tri cac o nhap trong fragment
    // + id phan tu dang focus truoc khi thay innerHTML, de poll
    // khong xoa chu nguoi dung vua go nhung chua gui (vi du go
    // "xin chao" roi blur — truoc day node #q-filter bi thay moi
    // nen gia tri ve rong). Dang go (focus) thi da duoc hasFocus()
    // bo qua o tren, khong toi day.
    var savedValues = {};
    var savedFocusId = null;
    // (NS-01, nhom B 21/11/2026) Luu them vi tri con tro + tick
    // checkbox: code cu chi luu value nen sau poll con tro ve dau/
    // cuoi o, va 2 checkbox khong co id (need_owner, overdue) mat
    // tick khi poll toi. Checkbox khoa theo name (khong them id de
    // khoi lo trung id); con tro chi luu cho o nhap text.
    var savedCarets = {};
    var savedChecked = {};
    var formFields = el.querySelectorAll("input, select, textarea");
    for (var i = 0; i < formFields.length; i++) {
      if (formFields[i].id) {
        savedValues[formFields[i].id] = formFields[i].value;
        // Guard (a): doc selectionStart co the nem InvalidStateError
        // voi input checkbox/hidden/file — boc try/catch, chi luu
        // khi doc duoc so (input text/search/textarea).
        try {
          if (typeof formFields[i].selectionStart === "number") {
            savedCarets[formFields[i].id] = {
              start: formFields[i].selectionStart,
              end: formFields[i].selectionEnd,
            };
          }
        } catch (e) { /* o nhap khong ho tro chon text: bo qua */ }
      }
      if (formFields[i].type === "checkbox" && formFields[i].name) {
        // (Gop UI checkbox, 22/11) Khoa theo name + value: nhieu
        // checkbox cung name (nhom chon tai khoan) thi moi o co khoa
        // rieng; checkbox khong co value thi value mac dinh "on".
        savedChecked[formFields[i].name + "=" + formFields[i].value] =
          formFields[i].checked;
      }
    }
    var activeEl = document.activeElement;
    if (activeEl && el.contains(activeEl) && activeEl.id) {
      savedFocusId = activeEl.id;
    }
    fetch(url, { credentials: "same-origin", cache: "no-store" })
      .then(function (resp) {
        if (!resp.ok) { throw new Error("HTTP " + resp.status); }
        return resp.text();
      })
      .then(function (html) {
        if (hasFocus(el)) {
          // Nguoi dung bat dau go trong luc fetch dang chay: de yen,
          // khong thay fragment de khoi xoa chu vua go.
          schedule(el, delayMs, failures);
          return;
        }
        el.innerHTML = html;
        paintColorDots(el);
        // Khoi phuc gia tri + focus da luu truoc khi thay fragment.
        for (var savedId in savedValues) {
          var savedNode = el.querySelector("#" + savedId);
          if (savedNode && "value" in savedNode) {
            if (savedNode.tagName === "SELECT") {
              var hasOption = false;
              for (var j = 0; j < savedNode.options.length; j++) {
                if (savedNode.options[j].value === savedValues[savedId]) {
                  hasOption = true;
                  break;
                }
              }
              if (hasOption) { savedNode.value = savedValues[savedId]; }
            } else {
              savedNode.value = savedValues[savedId];
            }
          }
        }
        if (savedFocusId) {
          var focusNode = el.querySelector("#" + savedFocusId);
          if (focusNode && focusNode.focus) { focusNode.focus(); }
        }
        // (NS-01) Khoi phuc tick checkbox theo name (tra cuu trong
        // fragment — el.querySelector — nhu guard (d), khong dung
        // document.getElementById toan cuc).
        var savedBoxes = el.querySelectorAll('input[type="checkbox"]');
        for (var k = 0; k < savedBoxes.length; k++) {
          if (savedBoxes[k].name) {
            var boxKey = savedBoxes[k].name + "=" + savedBoxes[k].value;
            if (boxKey in savedChecked) {
              savedBoxes[k].checked = savedChecked[boxKey];
            }
          }
        }
        // (NS-01) Khoi phuc vi tri con tro sau khi da gan lai value
        // (gan value dat lai selection ve cuoi) va focus; kep trong
        // do dai value moi de khong vuot qua cuoi o.
        for (var caretId in savedCarets) {
          var caretNode = el.querySelector("#" + caretId);
          if (caretNode && caretNode.setSelectionRange) {
            try {
              var caretLen = caretNode.value
                ? caretNode.value.length : 0;
              caretNode.setSelectionRange(
                Math.min(savedCarets[caretId].start, caretLen),
                Math.min(savedCarets[caretId].end, caretLen));
            } catch (e) { /* o moi khong ho tro chon text */ }
          }
        }
        el.setAttribute("data-last-ok", String(Date.now()));
        var stamp = document.getElementById("data-freshness");
        if (stamp) {
          stamp.textContent = "Dữ liệu cập nhật lúc " +
            new Date().toLocaleTimeString("vi-VN");
        }
        var stale = document.getElementById("stale-warning");
        if (stale) { stale.style.display = "none"; }
        schedule(el, delayMs, 0);
      })
      .catch(function () {
        var next = Math.min(delayMs * Math.pow(2, failures + 1), 60000);
        var lastOk = parseInt(el.getAttribute("data-last-ok") || "0", 10);
        if (Date.now() - lastOk > STALE_AFTER_MS) {
          var stale = document.getElementById("stale-warning");
          if (stale) { stale.style.display = "block"; }
        }
        schedule(el, next, failures + 1);
      });
  }

  function schedule(el, delayMs, failures) {
    window.setTimeout(function () {
      refreshOne(el, delayMs, failures);
    }, delayMs);
  }

  // Tab Chat (v0.6.0, T3i): hop chat co dinh + polling delta +
  // vien "N tin moi" + nut "Ve cuoi" + tin hieu "dang tra loi".
  // Hop chat KHONG qua polling fragment chung nua (khong co
  // data-fragment-url): JS rieng o day tu di polling delta
  // (after_seq) + tai tin cu (before_seq) + /api/center/unread,
  // cung nhip 5 giay, khong tao nhip rieng.
  var CHAT_NEAR_BOTTOM_PX = 150; // cach day <= 150px la "sat day"
  var CHAT_LOAD_TOP_PX = 24;     // scrollTop <= 24px thi tai tin cu
  var CHAT_MAX_BUBBLES = 300;    // Q-V060-06: gioi han ve ~300 bong bóng
  var CHAT_POLL_MS = 5000;

  function chatCsrfToken() {
    var input = document.querySelector('input[name="csrf_token"]');
    return input ? input.value : "";
  }

  // Tach fragment chat tra ve thanh {meta, bubbles}: the meta an
  // [data-chat-meta] mang data-has-more/data-oldest-seq/
  // data-newest-seq; cac bong bóng la cac the .msg (moi bong bóng
  // co data-seq).
  // (SUA B1 — phong thu them) Bo qua node .notice ("Chưa có tin
  // nhắn nào.") khi tach bong bóng: fragment delta khong bao gio
  // duoc them o trong vao hop chat, ke ca khi may chu cu vo tinh
  // tra o trong.
  function chatParseFragment(html) {
    var tmp = document.createElement("div");
    tmp.innerHTML = html;
    var meta = tmp.querySelector("[data-chat-meta]");
    var bubbles = [];
    Array.prototype.forEach.call(tmp.childNodes, function (node) {
      if (node.nodeType === 1 && !node.hasAttribute("data-chat-meta")
          && !(node.classList
               && node.classList.contains("notice"))) {
        bubbles.push(node);
      }
    });
    return { meta: meta, bubbles: bubbles };
  }

  function initCenterChat() {
    var box = document.getElementById("center-chat-box");
    if (!box || !box.hasAttribute("data-center-chat-box")) { return; }
    var room = box.getAttribute("data-room") || "chung";
    var archived = box.getAttribute("data-archived") === "1";
    var oldestSeq = parseInt(box.getAttribute("data-oldest-seq") || "", 10);
    var newestSeq = parseInt(box.getAttribute("data-newest-seq") || "", 10);
    if (isNaN(oldestSeq)) { oldestSeq = null; }
    if (isNaN(newestSeq)) { newestSeq = null; }
    // (Sua badge chua doc 22/11 — Q-UR-FIX-02) Seq da danh dau gan
    // nhat: tranh goi markRead lap lai tren moi su kien scroll khi
    // nguoi dung keo xuong sat day.
    var lastMarkedSeq = null;
    var hasMore = box.getAttribute("data-has-more") === "true";
    var loadingOlder = false;
    var pill = document.getElementById("center-new-pill");
    var toBottomBtn = document.getElementById("center-scroll-bottom");
    // (SUA B3, 21/11) Vien + nut gio la con cua wrap (ngoai hop
    // cuon) nen khong con wrapper anchor trong hop — bong bóng
    // moi append thang vao hop.
    var typingLine = document.getElementById("center-typing-line");

    // (SUA B1 — phong thu them) Khi co bong bóng that duoc them
    // vao hop thi xoa moi o trong (.notice) dang co trong hop:
    // phong co tin thi khong con o trong nao.
    function removeEmptyNotice() {
      box.querySelectorAll(".notice").forEach(function (el) {
        el.remove();
      });
    }

    function distanceToBottom() {
      return box.scrollHeight - box.scrollTop - box.clientHeight;
    }
    function nearBottom() {
      return distanceToBottom() <= CHAT_NEAR_BOTTOM_PX;
    }

    function updateOldestLine() {
      if (hasMore) { return; }
      if (box.querySelector(".center-oldest-line")) { return; }
      var line = document.createElement("div");
      line.className = "center-oldest-line";
      line.textContent = "Đã tới tin cũ nhất còn lưu…";
      box.insertBefore(line, box.firstChild);
    }

    function trimBubbles() {
      // Gioi han ve ~300 bong bóng (Q-V060-06): vuot thi bo bot o
      // dau xa cho doc — dang o sat day thi bo tin cu nhat (tren
      // cung), dang doc tin cu thi bo tin moi nhat (duoi cung);
      // moc seq cao nhat giu nguyen (khong tai lai tin da thay).
      var bubbles = box.querySelectorAll(".msg");
      while (bubbles.length > CHAT_MAX_BUBBLES) {
        if (nearBottom()) {
          bubbles[0].remove();
          var first = box.querySelector(".msg");
          if (first) {
            var seq = parseInt(first.getAttribute("data-seq") || "", 10);
            if (!isNaN(seq)) { oldestSeq = seq; }
          }
        } else {
          bubbles[bubbles.length - 1].remove();
        }
        bubbles = box.querySelectorAll(".msg");
      }
    }

    function markRead(seq, onOk) {
      // Danh dau da doc khi: bam vien "N tin moi", tin moi ve trong
      // luc dang o sat day (ngoai le Q-V060-07), HOAC keo xuong sat
      // day (Q-UR-FIX-01, 22/11 — noi luat Q4/D17 v0.6.0 "chi bam
      // vien moi danh dau": keo doc het ma badge khong tat thi sai
      // thoi quen app nhan tin). Mo khung/polling khong tu danh dau.
      // Phong luu tru khong danh dau.
      // (v0.6.0, NS-K21-3 — D17) Chi goi onOk (an vien) khi may chu
      // tra OK (HTTP 200 + {"ok": true}); goi that bai thi vien o
      // lai de bam lai — polling refreshUnread (<=5 giay sau) van
      // hien lai vien neu tin chua doc.
      if (archived || seq === null || seq === undefined) { return; }
      var body = "csrf_token=" + encodeURIComponent(chatCsrfToken()) +
        "&room=" + encodeURIComponent(room) +
        "&seq=" + encodeURIComponent(String(seq));
      fetch("/center/mark-read", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: body,
      }).then(function (resp) {
        if (!resp.ok) { throw new Error("HTTP " + resp.status); }
        return resp.json();
      }).then(function (data) {
        if (data && data.ok === true && typeof onOk === "function") {
          onOk();
        } else if (typeof console !== "undefined") {
          // (SUA B4, 21/11) Ghi ly do de lan kiem live sau doc
          // duoc console neu vien van khong an (truoc day chi
          // lang lang giu vien).
          console.warn("[center] mark-read khong OK:", data);
        }
      }).catch(function (err) {
        // Doi chu ky sau — vien o lai; ghi log de chan doan.
        if (typeof console !== "undefined") {
          console.warn("[center] mark-read loi:", err);
        }
      });
    }

    box.addEventListener("click", function (event) {
      var msgBtn = event.target.closest("[data-delete-message]");
      var fileBtn = event.target.closest("[data-delete-file]");
      if (!msgBtn && !fileBtn) { return; }
      if (!window.confirm("Xóa mục này khỏi trung tâm?")) { return; }
      var url = msgBtn ? "/center/delete-message" : "/center/delete-file";
      var body = "csrf_token=" + encodeURIComponent(chatCsrfToken()) +
        (msgBtn ? "&seq=" + encodeURIComponent(msgBtn.getAttribute("data-delete-message"))
                : "&file_id=" + encodeURIComponent(fileBtn.getAttribute("data-delete-file")));
      fetch(url, {method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/x-www-form-urlencoded"}, body: body})
        .then(function (resp) { return resp.json(); })
        .then(function (data) {
          if (data && data.ok === true) {
            var bubble = event.target.closest(".msg");
            if (msgBtn && bubble) { bubble.remove(); }
            if (fileBtn) { fileBtn.closest(".center-file-chip").textContent = "Tệp đính kèm đã bị xóa."; }
          } else { window.alert("Không xóa được: " + ((data && data.error) || "lỗi")); }
        }).catch(function () { window.alert("Không xóa được, thử lại sau."); });
    });

    function loadOlder() {
      // Dang tai them thi cuon tiep khong goi them request — toi da
      // 1 request before_seq tai mot thoi diem (NT-2.5).
      if (loadingOlder || !hasMore || oldestSeq === null) { return; }
      loadingOlder = true;
      var url = "/fragments/center-chat?room=" +
        encodeURIComponent(room) + "&before_seq=" + oldestSeq;
      fetch(url, { credentials: "same-origin", cache: "no-store" })
        .then(function (resp) {
          if (!resp.ok) { throw new Error("HTTP " + resp.status); }
          return resp.text();
        })
        .then(function (html) {
          var parsed = chatParseFragment(html);
          if (parsed.meta) {
            var nextOldest = parseInt(
              parsed.meta.getAttribute("data-oldest-seq") || "", 10);
            if (!isNaN(nextOldest)) { oldestSeq = nextOldest; }
            hasMore = parsed.meta.getAttribute("data-has-more") === "true";
            box.setAttribute("data-has-more", hasMore ? "true" : "false");
            box.setAttribute("data-oldest-seq", String(oldestSeq));
          }
          if (parsed.bubbles.length) {
            // Neo vi tri bang hieu scrollHeight: tin dang doc
            // khong nhay khi chen tin cu len dau hop.
            var prevHeight = box.scrollHeight;
            var frag = document.createDocumentFragment();
            parsed.bubbles.forEach(function (node) {
              frag.appendChild(node);
            });
            box.insertBefore(frag, box.firstChild);
            paintColorDots(box);
            box.scrollTop += box.scrollHeight - prevHeight;
            // (SUA B1) Co bong bóng that -> xoa o trong neu con.
            removeEmptyNotice();
            trimBubbles();
            applySenderFilter();
          }
          updateOldestLine();
          loadingOlder = false;
        })
        .catch(function () { loadingOlder = false; });
    }

    function updateTyping(typing, typingNames) {
      var roomsWithTyping = Object.keys(typing || {});
      // Dong "dang tra loi…" duoi ten phong dang mo (ten lay tu
      // endpoint — doc tu hub, khong tu suy ra tu phia Muse).
      if (typingLine) {
        var names = (typingNames && typingNames[room]) || [];
        typingLine.textContent = names.length ?
          names.join(", ") + " đang trả lời…" : "";
      }
      // Cham tren ten phong trong danh sach phong.
      document.querySelectorAll(".room-row").forEach(function (btn) {
        var form = btn.closest("form");
        var input = form ? form.querySelector('input[name="room"]') : null;
        var r = input ? input.value : "";
        if (!r) { return; }
        var dot = btn.querySelector("[data-room-typing]");
        if (roomsWithTyping.indexOf(r) >= 0) {
          if (!dot) {
            dot = document.createElement("span");
            dot.className = "room-typing-dot";
            dot.setAttribute("data-room-typing", r);
            dot.setAttribute("title", "Đang trả lời…");
            var badge = btn.querySelector("[data-room-badge]");
            btn.insertBefore(dot, badge || null);
          }
        } else if (dot) {
          dot.remove();
        }
      });
    }

    function refreshUnread() {
      fetch("/api/center/unread",
        { credentials: "same-origin", cache: "no-store" })
        .then(function (resp) {
          if (!resp.ok) { throw new Error("HTTP " + resp.status); }
          return resp.json();
        })
        .then(function (data) {
          if (!data || data.ok !== true) { return; }
          var rooms = data.rooms || {};
          var count = rooms[room] || 0;
          // Vien "N tin moi": so = so tin chua doc cua phong dang
          // mo (may chu dem theo moc da doc) — hien khi > 0.
          if (pill) {
            if (count > 0) {
              pill.textContent = count + " tin mới";
              pill.hidden = false;
            } else {
              pill.hidden = true;
            }
          }
          // Huy hieu tung phong trong danh sach phong (cap nhat
          // khong can tai lai trang).
          document.querySelectorAll("[data-room-badge]")
            .forEach(function (el) {
              var n = rooms[el.getAttribute("data-room-badge")] || 0;
              if (n > 0) {
                el.textContent = String(n);
                el.hidden = false;
              } else {
                el.textContent = "";
                el.hidden = true;
              }
            });
          var mentions = data.mention_rooms || [];
          document.querySelectorAll("[data-room-mention]")
            .forEach(function (el) {
              el.hidden = mentions.indexOf(
                el.getAttribute("data-room-mention")) < 0;
            });
          updateTyping(data.typing || {}, data.typing_names || {});
        })
        .catch(function () { /* doi chu ky sau */ });
    }

    function pollTick() {
      // Polling delta: chi lay tin moi hon after_seq, toi da 100
      // tin; khong thu hep danh sach ve lai 50 tin.
      if (newestSeq !== null) {
        var url = "/fragments/center-chat?room=" +
          encodeURIComponent(room) + "&after_seq=" + newestSeq;
        fetch(url, { credentials: "same-origin", cache: "no-store" })
          .then(function (resp) {
            if (!resp.ok) { throw new Error("HTTP " + resp.status); }
            return resp.text();
          })
          .then(function (html) {
            var parsed = chatParseFragment(html);
            if (!parsed.bubbles.length) { return; }
            var wasNear = nearBottom();
            var frag = document.createDocumentFragment();
            parsed.bubbles.forEach(function (node) {
              frag.appendChild(node);
            });
            // Tin moi chi xuat hien o cuoi hop: tin dang doc o dau
            // hop khong nhay (NT-2.6).
            // (SUA B3, 21/11) Vien + nut da ra khoi hop (con cua
            // wrap) nen append thang — khong con chen truoc
            // wrapper anchor.
            box.appendChild(frag);
            // (SUA B1) Co bong bóng that -> xoa o trong neu con.
            removeEmptyNotice();
            paintColorDots(box);
            if (parsed.meta) {
              var nextNewest = parseInt(
                parsed.meta.getAttribute("data-newest-seq") || "", 10);
              if (!isNaN(nextNewest)) { newestSeq = nextNewest; }
            }
            trimBubbles();
            applySenderFilter();
            if (wasNear) {
              box.scrollTop = box.scrollHeight;
              // NGOAI LE Q-V060-07 (QUYET-DINH-QUA-DEM-20-11):
              // dang o sat day (<=150px) ma tin moi ve thi TU
              // DANH DAU DA DOC — trai luat Q4 da chot ("chi bam
              // vien moi danh dau"), toi da 1 lan/chu ky polling
              // (moi chu ky chi co 1 lan goi after_seq nen chi co
              // toi da 1 lan danh dau). Chu nhan soat lai sang mai;
              // neu doi y thi xoa khoi nay (chi giu tu cuon, khong
              // tu danh dau).
              lastMarkedSeq = newestSeq;
              markRead(newestSeq);
            }
          })
          .catch(function () { /* doi chu ky sau */ });
      } else {
        // (D5/NS-02, nhom B 21/11/2026) Phong mo ra dang RONG thi
        // newestSeq = null nen nhanh delta o tren khong bao gio
        // chay — tin moi ve khong hien cho toi khi tai lai trang.
        // Fetch fragment THUONG (khong after_seq): tra N tin gan
        // nhat + meta co newestSeq moi. Hop dang rong nen chi chen
        // tin CHUA CO (chong trung lap theo data-seq — phong khi
        // fragment tra lai tin da hien); co bong bóng moi thi xoa
        // o trong (B1) + cap nhat newestSeq/oldestSeq. Cung 1 duong
        // code cho ca phong rieng (dm:) va phong chung (chung):
        // chi khac tham so room.
        var emptyUrl = "/fragments/center-chat?room=" +
          encodeURIComponent(room);
        fetch(emptyUrl, { credentials: "same-origin", cache: "no-store" })
          .then(function (resp) {
            if (!resp.ok) { throw new Error("HTTP " + resp.status); }
            return resp.text();
          })
          .then(function (html) {
            var parsed = chatParseFragment(html);
            if (!parsed.bubbles.length) { return; }
            // Chong trung lap: chi giu bong bóng co seq chua co
            // trong hop (fragment thuong tra lai ca danh sach).
            var seenSeqs = {};
            box.querySelectorAll(".msg[data-seq]").forEach(function (m) {
              seenSeqs[m.getAttribute("data-seq")] = true;
            });
            var fresh = parsed.bubbles.filter(function (node) {
              var s = node.getAttribute
                ? node.getAttribute("data-seq") : null;
              return s === null || !seenSeqs[s];
            });
            if (!fresh.length) { return; }
            var wasNear = nearBottom();
            var frag = document.createDocumentFragment();
            fresh.forEach(function (node) {
              frag.appendChild(node);
            });
            // (SUA B3, 21/11) Append thang nhu nhanh delta
            // (khong con wrapper anchor trong hop).
            box.appendChild(frag);
            // (SUA B1) Co bong bóng that -> xoa o trong neu con.
            removeEmptyNotice();
            paintColorDots(box);
            if (parsed.meta) {
              var nextNewest = parseInt(
                parsed.meta.getAttribute("data-newest-seq") || "", 10);
              if (!isNaN(nextNewest)) { newestSeq = nextNewest; }
              var nextOldest = parseInt(
                parsed.meta.getAttribute("data-oldest-seq") || "", 10);
              if (!isNaN(nextOldest)) { oldestSeq = nextOldest; }
              hasMore = parsed.meta.getAttribute("data-has-more")
                === "true";
            }
            trimBubbles();
            applySenderFilter();
            if (wasNear) {
              box.scrollTop = box.scrollHeight;
              lastMarkedSeq = newestSeq;
              markRead(newestSeq);
            }
          })
          .catch(function () { /* doi chu ky sau */ });
      }
      // Cung nhip 5 giay voi polling fragment, khong tao nhip rieng.
      refreshUnread();
      window.setTimeout(pollTick, CHAT_POLL_MS);
    }

    // (v0.6.0, T3l — doc 10 §3.8 §6b) O loc tin theo nguoi gui:
    // CHI an/hien bong bóng dang hien thi bang JS (theo
    // data-from-account cua moi bong bóng), KHONG tai lai, KHONG
    // them loc theo phong, KHONG goi fetch. Tin moi ve qua polling
    // hoac tai tin cu deu chay lai bo loc de khong lot tin sai
    // nguoi gui vao khung.
    var senderFilter = document.getElementById("center-sender-filter");
    function applySenderFilter() {
      if (!senderFilter) { return; }
      var wanted = senderFilter.value || "";
      box.querySelectorAll(".msg").forEach(function (bubble) {
        var from = bubble.getAttribute("data-from-account") || "";
        bubble.style.display =
          (wanted === "" || from === wanted) ? "" : "none";
      });
    }
    if (senderFilter) {
      senderFilter.addEventListener("change", applySenderFilter);
      applySenderFilter();
    }

    if (pill) {
      pill.addEventListener("click", function () {
        box.scrollTop = box.scrollHeight;
        // (v0.6.0, NS-K21-3 — D17) Vien chi an khi may chu tra OK:
        // goi markRead kem callback an vien; goi that bai thi vien
        // o lai de bam lai. Phong luu tru (Q-V060-12) chi cuon
        // xuong cuoi, KHONG danh dau da doc nen an vien ngay.
        if (archived || newestSeq === null) {
          pill.hidden = true;
          return;
        }
        markRead(newestSeq, function () { pill.hidden = true; });
      });
    }
    if (toBottomBtn) {
      // Nut "Ve cuoi" (Q-V060-08): cuon xuong day; su kien scroll
      // se danh dau da doc theo Q-UR-FIX-01 (22/11).
      toBottomBtn.addEventListener("click", function () {
        box.scrollTop = box.scrollHeight;
      });
    }
    box.addEventListener("scroll", function () {
      if (box.scrollTop <= CHAT_LOAD_TOP_PX) { loadOlder(); }
      // (Sua badge chua doc 22/11 — Q-UR-FIX-01) Keo xuong sat day
      // (<=150px, cung nguong nearBottom) = da doc het tin: danh
      // dau da doc toi newestSeq. Chi goi 1 lan moi seq moi
      // (lastMarkedSeq, Q-UR-FIX-02); may chu cung luy tien nen goi
      // thua cung an toan. Phong luu tru khong danh dau.
      if (!archived && newestSeq !== null
          && newestSeq !== lastMarkedSeq && nearBottom()) {
        lastMarkedSeq = newestSeq;
        markRead(newestSeq, function () {
          if (pill) { pill.hidden = true; }
        });
      }
    });
    // Mo tab lan dau: xuong tin moi nhat (khong danh dau da doc —
    // chi bam vien hoac keo xuong sat day moi danh dau).
    box.scrollTop = box.scrollHeight;
    updateOldestLine();
    window.setTimeout(pollTick, CHAT_POLL_MS);
  }

  document.addEventListener("DOMContentLoaded", function () {
    // To mau cac cham tai khoan da render tinh tu server (khung
    // chat tinh trang chi tiet viec + dong mau chat trang Tai khoan).
    paintColorDots(document);
    // (P0 CSP — doi SỬA LỖI UI, 21/11/2026) Nut "Tai lai" canh chip
    // du lieu cu: bam thi tai lai trang de thu lay du lieu tuoi.
    var staleReload = document.getElementById("stale-reload");
    if (staleReload) {
      staleReload.addEventListener("click", function () {
        window.location.reload();
      });
    }
    var nodes = document.querySelectorAll("[data-fragment-url]");
    nodes.forEach(function (el) {
      var delay = parseInt(el.getAttribute("data-interval") || "5000", 10);
      el.setAttribute("data-last-ok", String(Date.now()));
      schedule(el, delay, 0);
    });
    // Tab Chat (v0.6.0, T3i): khoi dong polling delta + cuon.
    initCenterChat();
    // Form chat trung tâm (T3b): hiện tên file đã chọn lên nhãn
    // "Đính kèm file" (input file ẩn để vừa hàng nút 360px).
    var fileInput = document.getElementById("center-hoi-file");
    if (fileInput) {
      fileInput.addEventListener("change", function () {
        var label = document.querySelector(
          'label[for="center-hoi-file"]');
        if (!label) { return; }
        var name = (fileInput.files && fileInput.files[0])
          ? fileInput.files[0].name : "";
        label.textContent = name || "Đính kèm file";
      });
    }
    // Form chat trung tam (fix gop 21/11, S2-b): gui bang fetch de
    // bat 400 unknown_mentions — ten tag khong co that thi hoi xac
    // nhan ("... không có thật, gửi tiếp?") roi gui lai kem
    // confirmed=1; khong co ten la thi gui nhu thuong. Loi 400
    // khac (vd qua 5 tag) thi gui lai bang form thuong de hien
    // trang loi HTML nhu cu. Neu JS tat thi form POST nhu cu
    // (server tra JSON 400 — van doc duoc ten la).
    var centerForm = document.querySelector(".center-chat-form");
    if (centerForm) {
      centerForm.addEventListener("submit", function (event) {
        if (centerForm.dataset.confirmed === "1") { return; }
        event.preventDefault();
        var data = new FormData(centerForm);
        fetch(centerForm.action, {method: "POST", body: data,
          credentials: "same-origin"})
          .then(function (resp) {
            if (resp.status === 400) {
              resp.clone().json().then(function (payload) {
                if (payload && payload.error === "unknown_mentions") {
                  var names = (payload.unknown || []).join(", ");
                  var ok = window.confirm(
                    "Tên tag không có thật: " + names +
                    ". Gửi tiếp?");
                  if (!ok) { return; }
                  var flag = centerForm.querySelector(
                    'input[name="confirmed"]');
                  if (flag) { flag.value = "1"; }
                  centerForm.dataset.confirmed = "1";
                  centerForm.submit();
                  return;
                }
                centerForm.dataset.confirmed = "1";
                centerForm.submit();
              }).catch(function () {
                centerForm.dataset.confirmed = "1";
                centerForm.submit();
              });
              return;
            }
            window.location.href = resp.url;
          })
          .catch(function () {
            centerForm.dataset.confirmed = "1";
            centerForm.submit();
          });
      });
    }
    // Chuyen phong chat trung tam (v0.3.0, T3c — CHANG-5): truoc khi
    // submit form doi phong thi chep noi dung textarea hien tai vao
    // truong an "draft" cua form do + danh dau "draft_copied" = "1"
    // (server chi luu nhap khi co dau hieu nay — JS tat thi giu
    // nguyen ban nhap da luu, khong xoa). File da chon thi mat khi
    // doi phong (chi giu chu — P9).
    var chatBody = document.getElementById("center-hoi-body");
    if (chatBody) {
      document.querySelectorAll(".room-form").forEach(function (form) {
        form.addEventListener("submit", function () {
          var draft = form.querySelector('input[name="draft"]');
          var copied = form.querySelector('input[name="draft_copied"]');
          if (draft) { draft.value = chatBody.value; }
          if (copied) { copied.value = "1"; }
        });
      });
      // Form doi giao dien/thanh ben (GD1): tai lai trang sau POST
      // se mat chu dang go do neu khong chep nhap — chep textarea
      // + phong hien tai vao truong an nhu form doi phong; server
      // chi luu nhap khi draft_copied = "1".
      document.querySelectorAll(".prefs-draft-form")
        .forEach(function (form) {
          form.addEventListener("submit", function () {
            var draft = form.querySelector('input[name="draft"]');
            var copied = form.querySelector(
              'input[name="draft_copied"]');
            var room = form.querySelector('input[name="room"]');
            var chatForm = document.querySelector(".center-chat-form");
            var roomInput = chatForm ? chatForm.querySelector(
              'input[name="room"]') : null;
            if (draft) { draft.value = chatBody.value; }
            if (copied) { copied.value = "1"; }
            if (room && roomInput) { room.value = roomInput.value; }
          });
        });
      // Enter gui tin (v0.6.0, T3i — van de 5): keydown trong
      // DOMContentLoaded, sau doan chep ban nhap (T3c). Enter gui,
      // Shift+Enter xuong dong, bo qua khi isComposing (dang go
      // tieng Viet bang bo go). Enter khi o nhap trong (khong co
      // file dinh kem) -> khong gui gi; chi co file (o nhap trong)
      // -> gui duoc. Khong them nut "Xuong dong" tren dien thoai
      // (Q-V060-13).
      chatBody.addEventListener("keydown", function (event) {
        if (event.isComposing) { return; }
        if (event.key !== "Enter" || event.shiftKey) { return; }
        event.preventDefault();
        var fileInput = document.getElementById("center-hoi-file");
        var hasFile = !!(fileInput && fileInput.files &&
          fileInput.files.length);
        if (!chatBody.value.trim() && !hasFile) { return; }
        var form = chatBody.closest("form");
        if (form) { form.requestSubmit(); }
      });
    }
  });
})();

// Trang hiện mã bí mật (v0.6.0, T3j — ngoại lệ F18(3)): đếm ngược 30
// giây (CENTER_VIEW_AUTO_HIDE_SECONDS) + xóa mã khỏi trang + nút
// "Sao chép" + nút "Đã chép xong, ẩn ngay" + xóa mã khi quay lại từ
// bfcache (pageshow persisted). JS chỉ là tiện ích — rào chắn thật
// là cờ "đã xem" phía máy chủ (DESIGN §3.11 bước 5).
// Hien ma khi cap (21/11): nut "Hien lai ma" + giu gia tri trong closure
(function () {
  "use strict";

  // Giữ giá trị mã trong closure của trang (không ghi vào bộ nhớ
  // trình duyệt, không gọi lại máy chủ). Ẩn chỉ thay text hiển thị; hiện lại khôi phục text
  // từ closure + đếm ngược 30 giây mới. Đóng/tải lại trang thì closure
  // mất; bfcache (pageshow persisted) hủy cả closure.
  var secretValues = null; // {fetch: "...", push: "..."} | null
  var countdownTimer = null; // id của setInterval đang chạy (G-01:
  // showSecrets luu id timer MOI vao cung bien nay; hideSecrets dung
  // dung timer hien tai — khong de 2 timer chay song song lam dem
  // nguoc nhay 2 giay/lan)

  function stopCountdown() {
    if (countdownTimer !== null) {
      window.clearInterval(countdownTimer);
      countdownTimer = null;
    }
  }

  function startCountdown(seconds) {
    var countdown = document.getElementById("view-secret-countdown");
    var remaining = seconds ||
      (countdown ? (parseInt(countdown.textContent, 10) || 30) : 30);
    if (countdown) { countdown.textContent = String(remaining); }
    stopCountdown();
    countdownTimer = window.setInterval(function () {
      remaining -= 1;
      if (remaining <= 0) {
        stopCountdown();
        hideSecrets();
        return;
      }
      if (countdown) { countdown.textContent = String(remaining); }
    }, 1000);
  }

  function showSecrets() {
    if (!secretValues) { return; }
    var fetchEl = document.getElementById("view-secret-fetch");
    var pushEl = document.getElementById("view-secret-push");
    if (fetchEl) { fetchEl.textContent = secretValues.fetch; }
    if (pushEl) { pushEl.textContent = secretValues.push; }
    document.querySelectorAll(".view-secret-copy").forEach(
      function (btn) { btn.disabled = false; });
    var showAgain = document.getElementById("view-secret-show-again");
    if (showAgain) { showAgain.hidden = true; }
    startCountdown(30);
  }

  function hideSecrets() {
    // Cau giu cho theo nut co render hay khong (duong du phong
    // §3.3b: nut vang -> cau cu "xoay ma moi de xem lai").
    var showAgain = document.getElementById("view-secret-show-again");
    var hiddenText = showAgain ?
      "Đã ẩn — bấm “Hiện lại mã” để xem lại." :
      "Đã ẩn — xoay mã mới để xem lại.";
    document.querySelectorAll(".view-secret-value").forEach(
      function (el) { el.textContent = hiddenText; });
    document.querySelectorAll(".view-secret-copy").forEach(
      function (btn) { btn.disabled = true; });
    var countdown = document.getElementById("view-secret-countdown");
    if (countdown) { countdown.textContent = "0"; }
    stopCountdown();
    if (showAgain) { showAgain.hidden = false; }
  }

  function clearViewSecrets() {
    secretValues = null;
    stopCountdown();
    document.querySelectorAll(".view-secret-value").forEach(
      function (el) {
        el.textContent = "Đã ẩn — xoay mã mới để xem lại.";
      });
    document.querySelectorAll(".view-secret-copy").forEach(
      function (btn) { btn.disabled = true; });
    var countdown = document.getElementById("view-secret-countdown");
    if (countdown) { countdown.textContent = "0"; }
    var showAgain = document.getElementById("view-secret-show-again");
    if (showAgain) { showAgain.hidden = true; showAgain.disabled = true; }
  }

  function copySecret(button) {
    var target = document.getElementById(
      button.getAttribute("data-target"));
    if (!target) { return; }
    var text = target.textContent;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text);
    } else {
      var area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      document.body.removeChild(area);
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    if (!document.getElementById("view-secret-values")) { return; }
    var fetchEl = document.getElementById("view-secret-fetch");
    var pushEl = document.getElementById("view-secret-push");
    if (fetchEl && pushEl) {
      secretValues = {
        fetch: fetchEl.textContent,
        push: pushEl.textContent
      };
    }
    startCountdown();
    document.querySelectorAll(".view-secret-copy").forEach(
      function (btn) {
        btn.addEventListener("click", function () { copySecret(btn); });
      });
    var hideNow = document.getElementById("view-secret-hide-now");
    if (hideNow) {
      hideNow.addEventListener("click", function () { hideSecrets(); });
    }
    var showAgain = document.getElementById("view-secret-show-again");
    if (showAgain) {
      showAgain.addEventListener("click", function () { showSecrets(); });
    }
  });

  // bfcache: rời trang hiện mã rồi bấm Quay lại — trình duyệt khôi
  // phục trang từ bộ nhớ đệm (pageshow persisted=true) thì trang
  // phải không còn mã (PLAN T3j tiêu chí 12).
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) { clearViewSecrets(); }
  });
})();
"""

# Anh nen preset (GD1 03/12/2026): 4 preset WebP da mo san trong
# file (gradient mo, moi file < 1 KB), phuc vu cung nguon qua route
# /static/bg/<preset> (thoa img-src 'self', khong noi CSP). Chi tai
# preset dang chon; scrim 60% o CSS la bat buoc khi co nen.
BG_IMAGES_B64 = {
    "be-am": "UklGRjwDAABXRUJQVlA4IDADAABQJQCdASrgAQ4BPp1OpE4lpCOiICgAsBOJaW7hJ1gVl1uC0h/Pp0awSVy52l3gC1WoQXaVAsl2vaH2yciII7we9sxl4lYBS3rO7UkwSy+kdd1rzMQ6y31MUitIlgK92ygji8vQ678ZO8fBBNCO0qBksigv7L6W4k825UuUUT0qBoqnGu/GT3t+yabdtKnFpjx1tjiHWDsPkwQOOBAPfxLxDrJryBAfqdKhafueTyKybbAOSfp7ZOW9hBgpb2j9EeEFRhvODzZmEv8d7R+iPXfMuhLT8UHPuCynV97R+iKz2GmyXj72Y7V3nqKnhzzJdrxcs795l0rAVZNpPh+GLJdsFOQp9yMRW8Q6xeaiv7mt33OAVMp2gj1Y6qwfxvaVarGfBFToPQwdvL2y6e2TkYqyVigAAP7nELoeMbQjEGhgrsOjYxM8hFLXZuclDEzAR0rw+aoccUkrDxdcGRaVc8oyyRj32FCySp6E8JHd1f5LyInlEascwuoYiBWga1h/wM1qe7kTj9NUrCHh/EAu2NHCTI1/DeIXIa+kCr8FYFNxE6RSQ4n/fsk/2f+9czvHDGBQml+UPOnYRzdbyDHim60fJYQI/lxCR3/X/njJsiaEEfvWg6i5dh1CGCNXnhJlnXWpqQmyGIae3lJTym7NRu/sihLliD1r6l95efCCxt97hjIE7Omw/QqoQaEiP/PK+SJ2mANh2UxalvnN+xuqfFCXxPOVQOShoGsVKp2zt5kRvJ4stJ/Mlo/WTnaoPjzpqtENWgGraS6t9ilSAcB6TCMtkrOSfHXs/WSNvlw+IVBEmJ98xbZkfBvhOROELEGD9rDOY2qfsyNhvwbIQ/6ckBRkLHcASlV76mPCyQbX8W2g1kdJcGaHoJrBVr8ueQICGT2AnUeRZDYWzOK+pW/f6LiWJc+8/f7B8j6ZMq8T78u9RQRlJJeBAROEoJ9pEQQYqljMo97sCfrFz0premTz8fsWL05Cht4SLbxsdyqKCglZ91zgseqPi1cFLSeblOV/dgi+eCVuEOQYATyHynx2bDQMClecvjQQ44bu0bFEuK4Cy5SJA0GuVt3ogsBg3AkAAAA=",
    "xanh-suong": "UklGRtwCAABXRUJQVlA4INACAAAQJQCdASrgAQ4BPp1OpE4lpCOiICgAsBOJaW7hKO8AtMJ53f3ArPu/6APFATGx6ABarUILtKgWS7Xi5OQ+C8eZ5ShafioomT4IuKG1CDHmuFkQTCXeu9j64g/wZvtszIQfEvH3tH9tm0bhvHBjAk5D391NDd56hAWZ6VOLWppkBo7xDrB0r5D32yckB+GPZ3nqKn7zopdrxcnIfI0fojrJrq7T0NubXi5W77z1FT92PLU2WVYJhLtLZtRf/+bPGO25tePzqS7eNo/RHWSJ/97t7S7PMmI7WTbYCof7uLS7YrAKFe/xHiHWW+p8ANubYCdFT7g0VP3nqKG0wxdjlNmWp0eNo/RHWDnybc2vNI5f3mX7bNo/QhKFfIWu9d6scvjit2Jr0N3mWl2vNI8Qr5x8AAD+3LRPdxnjF9WGMxh6lD1izpxw6suST8zY7MG1A9/lXK1rCFGhnkMt4awDm0ZIrpy9zsFYSBMP/T8M3Cay/QzaARFlrVgLJuzLljGu5ljseJU7BgUbAsc228FopqqJSRX4jgCQ4ev/fsy6plAlyMGZYmmyBBKUOY2RolB5X2Ff8UIjiInbonLlhQABzIpS44KAG6sL8eW9XHVhBBk7Bwm0sxU5xNn+G/N+287EYg+dfxtX+Lddrakhn3RSmIoBYTWWx0g3RAP70Qmqcyt0ckmZhLIws8wQJY4kcaubOqKoAnHpnvVRL0aAmyPdqULAHDKCCEv0EUDZ3j2Zv+SPWnpzZQ7nttU+zzLkcvnarsqez/FRTyU9H2eHTodX08hLgXxvm9k0bEwj79mOMpUkP/BCJWwfsDm6YzXKipYO0pHImZ/f2vK6tO7tAojQo15MrYmoQLXjZ/SCRcDmEBYshuDq/JBnrNNC6yMlmqLox+SfX4W5pcAjCkRFV1/LpfsyNO3B1cyRSHCCfTGLDLGIRarBSFkFNys/J5QC3bgQAAA=",
    "dem-sau": "UklGRmICAABXRUJQVlA4IFYCAACQIgCdASrgAQ4BPp1OpE4lpCOiICgAsBOJaW7hOs8A8NQ0v7780TgNSfpd4AnsA99snIe+2TkPfbJy57Nub2KWl0uihcUwl2rcFku14uWVcUw8BkmDbm14uTkPf3NnZa9mlLtKgWS7Xi5ZVxTCYKWpsnIiB6ES5ZVxTQkEDi5OQ/uNKgWoS4NCQUtTZOQ+A/S7Xi5OXQRb+B77ZOuwj3k5D3+H70OeTkPfbmX6fuZy57RXv09vZlK1qU03/4MUw64bxcnq7lwmtTfg+jMfv8XJyHxkR4kcPm4/vZjD2APf4futagQc9oxk+B23NuQ0foCMKYHPaMZPezbm14zvEOYS71yx3iHMJdpUDRU/ctkx4f9EKfcFku15o/xUgEAA/uyvvBtRafO3imTLmWuTC1WB0HXJFWW9cPOPl8AfE+KNRrnAoGcT7uKAWKjRwAFQduMrIoGZ7tSx62C1281XiG1hIYEFziNYeOC0m2yYfYn1Siah46QW76FFLDU6X0+uh0GkpNP4ylKGODU9WJ0Sw3+sIFHA4SEXhnhPN8ADoRpgky0ZTJf0z4eQV5tzkJdJMbn6k72eNxyrm5432r4W5z1TDgNyJFcQJAmDDtXINwi3twBm/tKe/Pu3DwM5pX6pAiu0IDzjpDgjcZRYzalLH3vntge/YuknBYV50LbLWApra45/R5FLCHBoXdRdhvJeFtPUf+xLXiQOeT4TrGno64KlwNt6y3TReMkg6vpewD25syag290FDD0HaE4jBdHOl3IFryJEDQ8aJk+fmuaGgTPqnqHhwU4A",
    "tim-khoi": "UklGRsICAABXRUJQVlA4ILYCAADwIwCdASrgAQ4BPp1OpE4lpCOiICgAsBOJaW7hMo8A/4FourFo4WCO/N0Om5fmPQAJ7APfbJyHvtk5D32ycibS8AwsDc444gnLoo1S9d3BOW9hBd1v8FnZcPJ6gHcog4IJh3z/fxAKQS5ZVgq6peu7rcnBFbk3i5OQ/eoNFT95ngBUqdMb74BILM5c97fwP5KG0CyXcdd69np/BBWTXkB/czkPkLYKQ4gnq7z0gDew2/cXzreNmeT42jcN4uTor+tvbLOzszyp9wWU//fxHL4S5ZYnvUp0XjN7S6b8B53vXeopn4cPiXbBx0XFC4pom+Pok9tLteV6zv3mXSru+2zaJcXjN7Sp2oqZ2eahLhbYRbzR+0qdqKn3dupceNR8RNKgVrfRl6io0AD+m5nwb2z8PdC1FoP9EhwbDKLsGkG+e4W7Z4DELqrrnwrs7DFPB6AzfRRN1K0BGRhJ9P8YFKAA81vZMOII/r/gsCy9Xw7Sx83A9ifP7RQW6zhNpiBZA3+0RoWGpSiBS69rplTTVx0HgMtVCRkkkuBwRi6SvTXcxqw75t2pafpm/GbdiNTNwfHoZAE9vRff45n0MrrajLA5vOPhe51iejnFmQSlWeBFKdZccWG3he51bCWBDvMcRly69JbdLjHiXyGSnAs62iuwGfPno+vowOIdYyifCalWPJsczG6BvP+JhRWMIB/WhYk7dngFGZz5Aujufzx8zCWZ7KvHyLwlNlbHQrJftgSU+TqnBi95+KdTdbRR/3p+NfuM4lYDiv4eddbh7QM4dq2KGXXTdUrJyWjhtLixiwWAK2qJYv6qzW9pSYIUyiiNGfBkV9/DfEFxM3QiVApeFS7lXsqhmL1oZYk2/vsYoI3jMCc8KbLEeV8QFTEk2Jsfu52Vh9pDDvmIiF7gDcWG/1SbvIy7ARAA",
}
