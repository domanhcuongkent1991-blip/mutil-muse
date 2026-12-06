"""Kieu trinh bay module Toa soan (tach khoi ui_static, L0 06/12).

Dung token mau hien co cua Mutil Agent; tuong phan chu toi thieu
4.5:1 o ca 2 theme; vung bam toi thieu 44px tren dien thoai.
"""

TOA_SOAN_CSS = """
.ts-page { max-width: 1100px; margin: 0 auto; padding: 16px; }
.ts-page h1 { font-size: 1.4rem; margin: 8px 0 12px; }
.ts-lead { color: var(--muted); margin: 0 0 12px; }
.ts-actions { margin: 12px 0; }
.ts-actions a, .ts-back { display: inline-flex; align-items: center;
  min-height: 44px; }
.ts-card { background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 14px; margin: 0 0 12px; }
.ts-card h2 { font-size: 1.1rem; margin: 0 0 6px; }
.ts-meta { color: var(--muted); font-size: .92rem; }
.ts-chip { display: inline-block; padding: 2px 10px;
  border-radius: var(--radius-pill);
  background: var(--blue-bg); color: var(--text); font-size: .85rem;
  margin-right: 6px; }
.ts-chip--ok { background: var(--green-bg); }
.ts-chip--warn { background: var(--yellow-bg); }
.ts-chip--bad { background: var(--red-bg); }
.ts-warn { background: var(--yellow-bg); color: var(--text);
  border-radius: var(--radius-sm); padding: 8px 12px; margin: 8px 0; }
.ts-table-wrap { overflow-x: auto; }
.ts-table { width: 100%; border-collapse: collapse; }
.ts-table th, .ts-table td { border-bottom: 1px solid var(--border);
  padding: 8px; text-align: left; vertical-align: top;
  overflow-wrap: anywhere; }
.ts-table th { background: var(--surface2); }
.ts-sha { font-family: monospace; font-size: .85rem;
  overflow-wrap: anywhere; }
.ts-gates { display: flex; flex-wrap: wrap; gap: 10px; }
.ts-gate { flex: 1 1 200px; background: var(--surface);
  border: 1px solid var(--border); border-radius: var(--radius-md);
  padding: 12px; }
.ts-read { max-width: 720px; margin: 0 auto; line-height: 1.7; }
.ts-read p { margin: 0 0 1em; overflow-wrap: anywhere; }
.ts-brief { background: var(--surface2); border: 1px solid var(--border);
  border-radius: var(--radius-md); padding: 12px; margin-top: 20px; }
.ts-form label { display: block; margin: 14px 0 4px; font-weight: 600; }
.ts-form input[type="text"], .ts-form input[type="number"],
.ts-form input[type="date"], .ts-form textarea, .ts-form select {
  width: 100%; min-height: 44px; padding: 8px; box-sizing: border-box;
  border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--text); }
.ts-form textarea { min-height: 120px; }
.ts-form .ts-error { color: var(--red); margin: 4px 0 0; }
.ts-form button[type="submit"] { min-height: 44px; margin-top: 16px;
  padding: 0 20px; }
.ts-versions { margin: 10px 0; }
.ts-versions a { display: inline-flex; align-items: center;
  min-height: 44px; margin-right: 10px; }
@media (max-width: 720px) {
  .ts-table thead { display: none; }
  .ts-table tr { display: block; border-bottom: 1px solid var(--border);
    padding: 8px 0; }
  .ts-table td { display: block; border-bottom: none; padding: 3px 8px; }
  .ts-table td::before { content: attr(data-label) ": ";
    font-weight: 600; }
}
"""
