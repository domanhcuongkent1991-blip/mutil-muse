"""Trang module Toa soan (ban dau, 06/12/2026): danh sach truyen,
chi tiet truyen, doc chuong, bieu mau Y tuong moi. Moi gia tri
dong deu ma hoa khi hien thi; chi chu thuan theo doan (S-02).
"""

from pc.ui.ui_pages import esc, layout
from pc.ui.ui_store import format_date_saigon, parse_iso_to_epoch

GATE_LABELS = {"A": "Cổng A — Giàn khung", "B": "Cổng B — Pilot",
               "C": "Cổng C — Bàn giao"}


def _name(names, account_id):
    if not account_id:
        return "—"
    return (names or {}).get(account_id, account_id)


def _names(names, account_ids):
    values = [_name(names, a) for a in account_ids or []]
    return ", ".join(values) if values else "—"


def _date_text(value):
    if not value:
        return "—"
    epoch = parse_iso_to_epoch(value)
    if epoch is not None:
        return format_date_saigon(epoch)
    text = str(value).strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return "%s/%s/%s" % (text[8:10], text[5:7], text[:4])
    return text


def _chip(label, kind=""):
    cls = "ts-chip" + (" ts-chip--%s" % kind if kind else "")
    return '<span class="%s">%s</span>' % (cls, esc(label))


def _warnings_html(warnings):
    if not warnings:
        return ""
    items = "".join("<li>%s</li>" % esc(w) for w in warnings)
    return '<div class="ts-warn"><ul>%s</ul></div>' % items


def _gate_chip(gate):
    state = gate.get("state")
    kind = "ok" if state == "da-duyet" else (
        "warn" if state == "cho-chu-nhan" else (
            "bad" if state in ("trung-viec-cong", "lech-cong",
                               "da-huy") else ""))
    return _chip(gate.get("label") or "", kind)


def list_page_html(data, csrf_token, names, toa_soan_waiting=0):
    cards = []
    for story in data.get("stories") or []:
        waiting = [code for code in ("A", "B", "C")
                   if story["gates"][code]["state"] == "cho-chu-nhan"]
        waiting_html = ""
        if waiting:
            code = waiting[0]
            task_id = story["gates"][code].get("task_id")
            waiting_html = (
                '<p class="ts-meta">Cổng %s đang chờ chủ nhân · '
                '<a href="/center/tasks/%s">Mở việc cổng</a></p>'
                % (code, esc(task_id or "")))
        holder_text = (
            "Đang chờ chủ nhân duyệt" if waiting else
            "Đang giữ việc: %s" % _names(names, story.get("holders")))
        cards.append(
            '<article class="ts-card"><h2>'
            '<a href="/toa-soan/%s">%s</a></h2>'
            '<p>%s %s</p>'
            '<p class="ts-meta">%s · Hạn gần nhất: %s · %s</p>%s%s</article>'
            % (esc(story["slug"]), esc(story["title"]),
               _chip(story["status_label"],
                     "ok" if story["status_label"] == "Đã bàn giao"
                     else ""),
               _chip(story["progress_label"]),
               esc(story["slug"]),
               esc(_date_text(story.get("nearest_due"))),
               esc(holder_text),
               waiting_html,
               _warnings_html(story.get("warnings"))))
    if not cards:
        cards.append(
            '<div class="ts-card"><p>Chưa có truyện nào. Tạo yêu cầu '
            "viết bằng biểu mẫu Ý tưởng mới, hoặc tạo việc mẹ theo "
            "quy ước TOASOAN trong tab Trung tâm.</p></div>")
    unrecognized = data.get("unrecognized") or []
    unrec_html = ""
    if unrecognized:
        items = "".join(
            "<li>%s — %s</li>" % (esc(u.get("label")),
                                  esc(u.get("reason")))
            for u in unrecognized)
        unrec_html = ('<section class="ts-card"><h2>Chưa nhận diện</h2>'
                      "<ul>%s</ul></section>" % items)
    body = (
        '<div class="ts-page"><h1>Toà soạn</h1>'
        '<p class="ts-lead">Truyện đang chạy và đã bàn giao, trạng '
        "thái suy từ việc và file trong trung tâm.</p>"
        '<p class="ts-actions"><a class="btn" '
        'href="/toa-soan/y-tuong-moi">Ý tưởng mới</a></p>'
        "%s%s</div>" % ("".join(cards), unrec_html))
    return layout("Toà soạn", body, csrf_token=csrf_token,
                  active_nav="toa-soan",
                  toa_soan_waiting=toa_soan_waiting)


def detail_page_html(view, csrf_token, names, toa_soan_waiting=0):
    gates_html = []
    for code in ("A", "B", "C"):
        gate = view["gates"][code]
        link = ""
        if gate.get("task_id"):
            link = ('<p><a href="/center/tasks/%s">Mở việc cổng</a></p>'
                    % esc(gate["task_id"]))
        gates_html.append(
            '<div class="ts-gate"><h3>%s</h3><p>%s</p>'
            '<p class="ts-meta">%s</p>%s</div>'
            % (esc(GATE_LABELS[code]), _gate_chip(gate),
               esc(_date_text(gate.get("at"))), link))
    rows = []
    for chapter in view["chapters"] + view["over_chapters"]:
        final = chapter.get("final_file")
        if final:
            mark = "khớp" if chapter.get("sha_match") else "lệch"
            final_html = ('<span class="ts-sha">%s</span> (%s)'
                          % (esc(final["sha_short"]), mark))
        else:
            final_html = "—"
        current = chapter.get("current_file")
        current_html = esc(current["file_name"]) if current else "—"
        task_link = ('<a href="/center/tasks/%s">Việc</a>'
                     % esc(chapter["task_id"])) \
            if chapter.get("task_id") else "—"
        if chapter.get("check_task_id"):
            task_link += (' · <a href="/center/tasks/%s">Phiếu kiểm</a>'
                          % esc(chapter["check_task_id"]))
        result = chapter.get("check_result") or "—"
        if chapter.get("check_conflict"):
            result = "Xung đột"
        missing = ""
        if chapter.get("missing_conditions"):
            missing = ('<div class="ts-meta">Thiếu: %s</div>'
                       % esc("; ".join(
                           chapter["missing_conditions"])))
        rows.append(
            "<tr>"
            '<td data-label="Chương"><a href="/toa-soan/%s/chuong/%03d">'
            "%03d</a></td>"
            '<td data-label="Trạng thái">%s%s</td>'
            '<td data-label="Người viết">%s</td>'
            '<td data-label="Người kiểm">%s</td>'
            '<td data-label="Kết quả kiểm">%s</td>'
            '<td data-label="Ghi chú">%s</td>'
            '<td data-label="Hạn">%s</td>'
            '<td data-label="Việc">%s</td>'
            '<td data-label="File hiện hành">%s</td>'
            '<td data-label="Bản chốt">%s</td></tr>'
            % (esc(view["slug"]), chapter["number"],
               chapter["number"],
               _chip(chapter["status_label"],
                     "ok" if chapter["locked"] else ""), missing,
               esc(_names(names, chapter.get("writers"))),
               esc(_names(names, chapter.get("checkers"))),
               esc(result), esc(chapter.get("note") or "—"),
               esc(_date_text(chapter.get("due_at"))), task_link,
               current_html, final_html))
    continuity = view.get("continuity")
    if continuity:
        stale = ('<div class="ts-warn">Sổ liên tục chưa cập nhật tới '
                 "chương đã khóa mới nhất.</div>") \
            if continuity.get("stale") else ""
        paragraphs = "".join(
            "<p>%s</p>" % esc(line)
            for line in (continuity.get("text") or "").splitlines()
            if line.strip())
        continuity_html = (
            '<section class="ts-card"><h2>Sổ liên tục</h2>'
            '<p class="ts-meta">Cập nhật đến chương %d · %s · '
            '<a href="/center/files/%s">Tải file gốc</a></p>%s%s'
            "</section>"
            % (continuity["n"], esc(_date_text(continuity.get("updated_at"))),
               esc(continuity["file_id"]), stale, paragraphs))
    else:
        continuity_html = (
            '<section class="ts-card"><h2>Sổ liên tục</h2>'
            "<p>Chưa có sổ liên tục. Vai giữ sổ đính kèm file "
            "%s-SO-LIEN-TUC.md vào tin gắn việc mẹ.</p></section>"
            % esc(view["slug"]))
    blockers = view.get("blockers") or []
    if blockers:
        items = "".join(
            "<li>%s — đang giữ: %s — %s</li>"
            % (esc(b["issue"]), esc(_name(names, b.get("holder"))),
               esc(b["action"]))
            for b in blockers)
        blockers_html = ('<section class="ts-card">'
                         "<h2>Đang chờ quyết / Điểm tắc</h2>"
                         "<ul>%s</ul></section>" % items)
    else:
        blockers_html = ('<section class="ts-card">'
                         "<h2>Đang chờ quyết / Điểm tắc</h2>"
                         "<p>Không có điểm tắc.</p></section>")
    body = (
        '<div class="ts-page"><p><a class="ts-back" href="/toa-soan">'
        "← Danh sách truyện</a></p>"
        "<h1>%s</h1><p>%s %s</p>%s"
        '<div class="ts-gates">%s</div>'
        '<section class="ts-card"><h2>Chương</h2>'
        '<div class="ts-table-wrap"><table class="ts-table"><thead><tr>'
        '<th scope="col">Chương</th><th scope="col">Trạng thái</th>'
        '<th scope="col">Người viết</th><th scope="col">Người kiểm</th>'
        '<th scope="col">Kết quả kiểm</th><th scope="col">Ghi chú</th>'
        '<th scope="col">Hạn</th><th scope="col">Việc</th>'
        '<th scope="col">File hiện hành</th>'
        '<th scope="col">Bản chốt</th></tr></thead>'
        "<tbody>%s</tbody></table></div></section>%s%s</div>"
        % (esc(view["title"]),
           _chip(view["status_label"],
                 "ok" if view["status_label"] == "Đã bàn giao" else ""),
           _chip(view["progress_label"]),
           _warnings_html(view.get("warnings")),
           "".join(gates_html), "".join(rows),
           continuity_html, blockers_html))
    return layout(view["title"], body, csrf_token=csrf_token,
                  active_nav="toa-soan",
                  toa_soan_waiting=toa_soan_waiting)


def chapter_page_html(view, chapter, chosen, story_text, brief_text,
                      csrf_token, names, toa_soan_waiting=0,
                      read_error=None):
    if chosen is None:
        label = "Chưa có file"
        sha = "—"
    elif chapter.get("final_file") and chosen.get("file_id") == \
            chapter["final_file"]["file_id"]:
        label = "Bản chốt"
        sha = chosen.get("sha256") or "—"
    else:
        label = "Bản nháp/sửa"
        sha = chosen.get("sha256") or "—"
    versions = []
    for brief in chapter.get("versions") or []:
        if not brief:
            continue
        versions.append(
            '<a href="/toa-soan/%s/chuong/%03d?file=%s">%s</a>'
            % (esc(view["slug"]), chapter["number"],
               esc(brief["file_id"]), esc(brief["file_name"])))
    versions_html = ('<div class="ts-versions">Phiên bản: %s</div>'
                     % "".join(versions)) if versions else ""
    if read_error:
        content_html = ('<div class="ts-warn">%s</div>'
                        % esc(read_error))
        if chosen:
            content_html += ('<p><a href="/center/files/%s">'
                             "Tải file</a></p>" % esc(chosen["file_id"]))
    elif story_text is None:
        content_html = ('<div class="ts-warn">File không đọc được '
                        "dạng chữ.</div>")
        if chosen:
            content_html += ('<p><a href="/center/files/%s">'
                             "Tải file</a></p>" % esc(chosen["file_id"]))
    elif not story_text.strip():
        content_html = '<div class="ts-warn">File rỗng.</div>'
    else:
        content_html = "".join(
            "<p>%s</p>" % esc(paragraph)
            for paragraph in story_text.split("\n\n")
            if paragraph.strip())
        if not content_html:
            content_html = "".join(
                "<p>%s</p>" % esc(line)
                for line in story_text.splitlines() if line.strip())
    brief_html = ""
    if brief_text:
        brief_html = (
            '<section class="ts-brief"><h2>Brief (không thuộc nội '
            "dung truyện)</h2>%s</section>"
            % "".join("<p>%s</p>" % esc(line)
                      for line in brief_text.splitlines()
                      if line.strip()))
    task_link = ('<a href="/center/tasks/%s">Việc chương</a>'
                 % esc(chapter["task_id"])) \
        if chapter.get("task_id") else "—"
    body = (
        '<div class="ts-page"><p><a class="ts-back" '
        'href="/toa-soan/%s">← Chi tiết truyện</a></p>'
        "<h1>Chương %03d</h1>"
        '<p>%s %s</p>'
        '<p class="ts-meta">Đang đọc: %s · Mã băm: '
        '<span class="ts-sha">%s</span></p>'
        '<p class="ts-meta">Người viết: %s · Người kiểm: %s · '
        "Kết quả kiểm: %s · %s</p>%s"
        '<article class="ts-read">%s</article>%s</div>'
        % (esc(view["slug"]), chapter["number"],
           _chip(chapter["status_label"],
                 "ok" if chapter["locked"] else ""),
           _chip(view["title"]), esc(label), esc(sha),
           esc(_names(names, chapter.get("writers"))),
           esc(_names(names, chapter.get("checkers"))),
           esc(chapter.get("check_result") or "—"), task_link,
           versions_html, content_html, brief_html))
    return layout("Chương %03d" % chapter["number"], body,
                  csrf_token=csrf_token, active_nav="toa-soan",
                  toa_soan_waiting=toa_soan_waiting)


ROLE_FIELDS = (
    ("leader", "Tổng biên (trưởng nhóm)"),
    ("outline", "Giàn khung và kiểm vòng đầu"),
    ("writer", "Viết"),
    ("checker", "Kiểm độc lập"),
)


def form_page_html(accounts, csrf_token, values=None, errors=None,
                   dedupe_token="", toa_soan_waiting=0):
    from pc.center import toa_soan_reader
    values = values or {}
    errors = errors or {}

    def field_error(key):
        if errors.get(key):
            return '<p class="ts-error">%s</p>' % esc(errors[key])
        return ""

    def options(selected):
        account_ids = {account_id for account_id, _ in accounts}
        empty_mark = " selected" if selected not in account_ids else ""
        out = ['<option value=""%s>— Chọn tài khoản —</option>'
               % empty_mark]
        for account_id, label in accounts:
            mark = " selected" if account_id == selected else ""
            out.append('<option value="%s"%s>%s</option>'
                       % (esc(account_id), mark, esc(label)))
        return "".join(out)

    role_html = ""
    for key, label in ROLE_FIELDS:
        role_html += (
            '<label for="ts-%s">%s</label>'
            '<select id="ts-%s" name="%s">%s</select>%s'
            % (key, esc(label), key, key,
               options(values.get(key)), field_error(key)))
    body = (
        '<div class="ts-page"><p><a class="ts-back" href="/toa-soan">'
        "← Danh sách truyện</a></p><h1>Ý tưởng mới</h1>"
        '<p class="ts-lead">Gửi yêu cầu viết: hệ tạo việc giao tổng '
        "biên theo quy ước Toà soạn.</p>"
        '<form class="ts-form" method="post" '
        'action="/toa-soan/y-tuong-moi">'
        '<input type="hidden" name="csrf_token" value="%s">'
        '<input type="hidden" name="dedupe_token" value="%s">'
        '<label for="ts-title">Tên truyện tạm</label>'
        '<input type="text" id="ts-title" name="title" value="%s">%s'
        '<label for="ts-idea">Ý tưởng cốt lõi</label>'
        '<textarea id="ts-idea" name="idea">%s</textarea>%s'
        '<label for="ts-genre">Thể loại dự kiến</label>'
        '<input type="text" id="ts-genre" name="genre" value="%s">%s'
        '<label for="ts-chapters">Quy mô dự kiến (số chương, tối đa '
        "%d)</label>"
        '<input type="number" id="ts-chapters" name="chapters" '
        'min="1" max="%d" value="%s">%s'
        '<label for="ts-due">Hạn bàn giao mong muốn (bắt buộc)</label>'
        '<input type="date" id="ts-due" name="due" value="%s">%s'
        "%s"
        '<button type="submit">Tạo yêu cầu viết</button>'
        "</form></div>"
        % (esc(csrf_token), esc(dedupe_token),
           esc(values.get("title") or ""), field_error("title"),
           esc(values.get("idea") or ""), field_error("idea"),
           esc(values.get("genre") or ""), field_error("genre"),
           toa_soan_reader.MAX_CHAPTERS, toa_soan_reader.MAX_CHAPTERS,
           esc(values.get("chapters") or "10"), field_error("chapters"),
           esc(values.get("due") or ""), field_error("due"),
           role_html))
    return layout("Ý tưởng mới", body, csrf_token=csrf_token,
                  active_nav="toa-soan",
                  toa_soan_waiting=toa_soan_waiting)
