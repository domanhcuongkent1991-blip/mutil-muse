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
    # (1.5.0) Muc truyen da xoa mem: mac dinh an truyen da xoa khoi
    # danh sach chinh; dong loc "Da xoa (N)" dan toi section nay.
    deleted = data.get("deleted_stories") or []
    deleted_html = ""
    if deleted:
        items = []
        for entry in deleted:
            if entry.get("parent_missing"):
                # (08/12, F11) Link toi trang xac nhan rieng
                # thay vi form POST 1 cu bam.
                action = (
                    '<p class="ts-meta">Việc mẹ đã bị xóa hẳn — '
                    "không khôi phục được.</p>"
                    '<p><a href="/toa-soan/%s/go-khoi-danh-sach">'
                    "Gỡ khỏi danh sách</a></p>"
                    % esc(entry["slug"]))
            else:
                action = (
                    '<form method="post" action="/toa-soan/%s/'
                    'khoi-phuc">'
                    '<input type="hidden" name="csrf_token" value="%s">'
                    "<button type=\"submit\">Khôi phục</button></form>"
                    % (esc(entry["slug"]), esc(csrf_token)))
            items.append(
                '<li><a href="/toa-soan/%s">%s</a> — xóa bởi %s lúc '
                "%s — lý do: %s%s</li>"
                % (esc(entry["slug"]), esc(entry.get("title") or
                                           entry["slug"]),
                   esc(_name(names, entry.get("deleted_by"))),
                   esc(_date_text(entry.get("deleted_at"))),
                   esc(entry.get("reason") or "—"), action))
        deleted_html = (
            '<section class="ts-card" id="da-xoa"><h2>Đã xóa (%d)'
            "</h2><ul>%s</ul></section>"
            % (len(deleted), "".join(items)))
    deleted_link = ""
    if deleted:
        deleted_link = (
            '<p class="ts-actions"><a href="#da-xoa">Đã xóa (%d)</a>'
            "</p>" % len(deleted))
    body = (
        '<div class="ts-page"><h1>Toà soạn</h1>'
        '<p class="ts-lead">Truyện đang chạy và đã bàn giao, trạng '
        "thái suy từ việc và file trong trung tâm.</p>"
        '<p class="ts-actions"><a class="btn" '
        'href="/toa-soan/y-tuong-moi">Ý tưởng mới</a></p>'
        "%s%s%s%s</div>" % (deleted_link, "".join(cards),
                            deleted_html, unrec_html))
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
    # (1.5.0) Section Xoa truyen — cuoi trang chi tiet. Truyen bi
    # khoa FINAL: nut van hien nhung disabled kem ly do (khong an
    # nut); truyen thuong: nut dan toi trang xac nhan rieng.
    block_reason = view.get("delete_block_reason") or ""
    if view.get("delete_blocked"):
        reason_text = {
            "gate_c": "Không xóa được truyện này vì đã qua cổng C.",
            "final_in_ledger": ("Không xóa được truyện này vì đã có "
                                "bản FINAL trong sổ mã băm."),
            "final_attachment": ("Không xóa được truyện này vì file "
                                 "đính kèm việc mẹ đã bị khóa FINAL."),
        }.get(block_reason,
              "Không xóa được truyện này vì đang bị khóa.")
        delete_html = (
            '<section class="ts-card"><h2>Xóa truyện</h2>'
            "<p>%s</p>"
            '<p><button type="button" disabled>Xóa truyện</button>'
            "</p></section>" % esc(reason_text))
    else:
        delete_html = (
            '<section class="ts-card"><h2>Xóa truyện</h2>'
            "<p>Xóa mềm: truyện chỉ ẩn khỏi danh sách, việc, file "
            "và sổ mã băm vẫn còn nguyên và khôi phục được.</p>"
            '<p><a class="btn" href="/toa-soan/%s/xoa">Xóa truyện'
            "</a></p></section>" % esc(view["slug"]))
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
        "<tbody>%s</tbody></table></div></section>%s%s%s</div>"
        % (esc(view["title"]),
           _chip(view["status_label"],
                 "ok" if view["status_label"] == "Đã bàn giao" else ""),
           _chip(view["progress_label"]),
           _warnings_html(view.get("warnings")),
           "".join(gates_html), "".join(rows),
           continuity_html, blockers_html, delete_html))
    return layout(view["title"], body, csrf_token=csrf_token,
                  active_nav="toa-soan",
                  toa_soan_waiting=toa_soan_waiting)


def deleted_story_page_html(entry, csrf_token, names,
                            toa_soan_waiting=0):
    """Trang chi tiet cua truyen da xoa mem (1.5.0, §5.2): mo link
    truc tiep khong 404 — hien thong tin xoa + nut Khoi phuc (hoac
    Go khoi danh sach khi viec me da bi xoa han)."""
    if entry.get("parent_missing"):
        # (08/12, F11) Link toi trang xac nhan rieng thay vi
        # form POST 1 cu bam.
        action = (
            "<p>Việc mẹ đã bị xóa hẳn — không khôi phục được.</p>"
            '<p><a href="/toa-soan/%s/go-khoi-danh-sach">'
            "Gỡ khỏi danh sách</a></p>"
            % esc(entry["slug"]))
    else:
        action = (
            '<form method="post" action="/toa-soan/%s/khoi-phuc">'
            '<input type="hidden" name="csrf_token" value="%s">'
            "<button type=\"submit\">Khôi phục truyện</button></form>"
            % (esc(entry["slug"]), esc(csrf_token)))
    body = (
        '<div class="ts-page"><p><a class="ts-back" href="/toa-soan">'
        "← Danh sách truyện</a></p>"
        "<h1>%s</h1>"
        "<p>Truyện này đã xóa mềm.</p>"
        '<p class="ts-meta">Xóa bởi %s lúc %s · Lý do: %s</p>'
        "<p>Việc, file và sổ mã băm vẫn còn nguyên.</p>%s</div>"
        % (esc(entry.get("title") or entry["slug"]),
           esc(_name(names, entry.get("deleted_by"))),
           esc(_date_text(entry.get("deleted_at"))),
           esc(entry.get("reason") or "—"), action))
    return layout(entry.get("title") or "Truyện đã xóa", body,
                  csrf_token=csrf_token, active_nav="toa-soan",
                  toa_soan_waiting=toa_soan_waiting)


def story_purge_confirm_page_html(entry, csrf_token, names,
                                  toa_soan_waiting=0):
    """Trang xac nhan go muc mo coi khoi danh sach (08/12, F11):
    nhu trang xac nhan xoa truyen — khong go 1 cu bam."""
    body = (
        '<div class="ts-page"><p><a class="ts-back" href="/toa-soan">'
        "← Danh sách truyện</a></p>"
        "<h1>Gỡ “%s” khỏi danh sách đã xóa?</h1>"
        '<p class="ts-meta">Xóa bởi %s lúc %s · Lý do: %s</p>'
        "<p>Việc mẹ đã bị xóa hẳn nên truyện này không khôi phục "
        "được. Gỡ khỏi danh sách sẽ xóa dấu “đã xóa” và mở lại mã "
        "truyện này cho truyện mới; không hoàn tác được.</p>"
        '<form class="ts-form" method="post" action="/toa-soan/%s/'
        'go-khoi-danh-sach">'
        '<input type="hidden" name="csrf_token" value="%s">'
        '<label><input type="checkbox" name="confirm" value="yes"> '
        "Tôi hiểu gỡ khỏi danh sách sẽ mở lại mã truyện này cho "
        "truyện mới và không hoàn tác được.</label>"
        '<button type="submit">Gỡ khỏi danh sách</button>'
        "</form></div>"
        % (esc(entry.get("title") or entry["slug"]),
           esc(_name(names, entry.get("deleted_by"))),
           esc(_date_text(entry.get("deleted_at"))),
           esc(entry.get("reason") or "—"),
           esc(entry["slug"]), esc(csrf_token)))
    return layout(
        "Gỡ khỏi danh sách — %s" % (entry.get("title")
                                    or entry["slug"]),
        body, csrf_token=csrf_token, active_nav="toa-soan",
        toa_soan_waiting=toa_soan_waiting)


def story_delete_confirm_page_html(view, stats, csrf_token, names,
                                   toa_soan_waiting=0):
    """Trang xac nhan xoa mem truyen (1.5.0, §5.3 — giu trang
    xac nhan rieng theo quyet (3)): ten truyen, so chuong, so
    viec con dang song, so file dinh kem, trang thai cong A/B/C
    + ly do bat buoc + checkbox hieu ro."""
    gates_text = "; ".join(
        "%s: %s" % (code, view["gates"][code].get("label") or "")
        for code in ("A", "B", "C"))
    # (08/12, F10) Neu so dem co cong viec dat ten sai / cong
    # sai nguoi nhan thi ghi ro de chu nhan thay so dem la du.
    unrec_note = ""
    if stats.get("unrecognized_tasks"):
        unrec_note = (
            '<p class="ts-meta">Trong đó có %d việc đặt tên sai / '
            "cổng sai người nhận (vẫn thuộc truyện này).</p>"
            % stats["unrecognized_tasks"])
    body = (
        '<div class="ts-page"><p><a class="ts-back" href="/toa-soan/%s">'
        "← Chi tiết truyện</a></p>"
        "<h1>Xóa truyện “%s”?</h1>"
        '<p class="ts-meta">Số chương: %d · Việc con đang sống: %d · '
        "File đính kèm: %d</p>"
        '<p class="ts-meta">Cổng: %s</p>%s'
        "<p>Truyện chỉ ẩn khỏi danh sách. Việc, file và sổ mã băm "
        "vẫn còn nguyên và khôi phục được.</p>"
        '<form class="ts-form" method="post" action="/toa-soan/%s/xoa">'
        '<input type="hidden" name="csrf_token" value="%s">'
        '<label for="ts-reason">Lý do xóa (bắt buộc)</label>'
        '<textarea id="ts-reason" name="reason" maxlength="5000">'
        "</textarea>"
        '<label><input type="checkbox" name="confirm" value="yes"> '
        "Tôi hiểu truyện chỉ ẩn khỏi danh sách, việc/file/sổ vẫn "
        "còn và khôi phục được.</label>"
        '<button type="submit">Xóa truyện</button>'
        "</form></div>"
        % (esc(view["slug"]), esc(view["title"]),
           stats.get("chapters") or 0, stats.get("live_tasks") or 0,
           stats.get("files") or 0, esc(gates_text), unrec_note,
           esc(view["slug"]), esc(csrf_token)))
    return layout("Xóa truyện — %s" % view["title"], body,
                  csrf_token=csrf_token, active_nav="toa-soan",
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
