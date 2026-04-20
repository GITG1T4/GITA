from __future__ import annotations

import io
import os
import secrets
from datetime import datetime, timedelta
from typing import Any

from dotenv import load_dotenv
from flask import Flask, abort, render_template, request, session
from markupsafe import Markup

import bot

load_dotenv()

app = Flask(__name__)
web_secret_key = os.getenv("WEB_SECRET_KEY")
if not web_secret_key:
    web_secret_key = secrets.token_hex(32)
app.config["SECRET_KEY"] = web_secret_key
app.config["TEMPLATES_AUTO_RELOAD"] = True

AI_EXAMPLES = [
    "/ai siapa yang belum absen hari ini",
    "/ai tampilkan rekap absen hari ini",
    "/ai siapa yang paling sering telat",
    "/ai data NUGROHO ATMOJO",
    "/ai drive SOP LENSA",
    "/ai ringkas dokumen drive SOP LENSA",
]
WEB_AI_UPLOAD_CONTEXTS: dict[str, list[dict[str, str]]] = {}


def parse_selected_date(raw_value: str | None) -> datetime | None:
    if not raw_value:
        return None
    try:
        parsed = datetime.strptime(raw_value, "%Y-%m-%d")
    except ValueError:
        return None
    return parsed.replace(tzinfo=bot.LOCAL_TIMEZONE)


def build_page_context(selected_date: datetime | None = None) -> dict[str, Any]:
    target_date = selected_date or bot.get_target_absen_date()
    return {
        "now_label": datetime.now(bot.LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S"),
        "target_date": target_date,
        "target_label": target_date.strftime("%d/%m/%Y"),
        "selected_date_value": target_date.strftime("%Y-%m-%d"),
        "app_title": "Web Control Center Absen Lensa",
        "real_ai_enabled": bot.is_real_ai_enabled(),
        "real_ai_model": bot.get_live_ai_model(),
        "real_ai_provider": bot.get_live_ai_provider_label(),
        "real_ai_base_url": bot.get_live_ai_base_url(),
    }


def build_group_overview(stats: dict[str, Any]) -> list[dict[str, Any]]:
    overview: dict[str, dict[str, Any]] = {
        group_name: {"name": group_name, "total": 0, "present": 0, "absent": 0, "percent": 0.0}
        for group_name in bot.REPORT_GROUP_ORDER
    }

    for nama in stats["semua_teknisi"]:
        profile = bot.get_teknisi_profile(nama)
        group_name = bot.map_real_job_to_report_group(profile.get("real_job", ""))
        if not group_name:
            continue
        bucket = overview[group_name]
        bucket["total"] += 1
        if nama in stats["hadir_set"]:
            bucket["present"] += 1
        else:
            bucket["absent"] += 1

    rows: list[dict[str, Any]] = []
    for group_name in bot.REPORT_GROUP_ORDER:
        bucket = overview[group_name]
        total = bucket["total"]
        bucket["percent"] = round((bucket["present"] / total) * 100, 1) if total else 0.0
        rows.append(bucket)
    return rows


def build_attendance_trend(target_date: datetime | None = None, days: int = 14) -> list[dict[str, Any]]:
    end_date = (target_date or bot.get_target_absen_date()).date()
    start_date = end_date - timedelta(days=days - 1)
    headers = bot.sheet_call("row_values", 1)
    all_rows = bot.sheet_call("get_all_values")
    nama_column = bot.get_nama_teknisi_column_index(headers)
    tanggal_column = bot.get_tanggal_absen_column_index(headers)
    timestamp_column = bot.get_timestamp_column_index(headers)
    total_teknisi = len(bot.get_teknisi_options())

    attendance_by_day: dict[str, dict[str, datetime | None]] = {}
    if None not in {nama_column, tanggal_column, timestamp_column}:
        for row in all_rows[1:]:
            nama = row[nama_column - 1].strip() if len(row) >= nama_column else ""
            tanggal = row[tanggal_column - 1].strip() if len(row) >= tanggal_column else ""
            timestamp_value = row[timestamp_column - 1].strip() if len(row) >= timestamp_column else ""
            if not nama or not tanggal:
                continue
            parsed_timestamp = bot.parse_sheet_timestamp(timestamp_value)
            if parsed_timestamp is None:
                continue
            current = attendance_by_day.setdefault(tanggal, {})
            previous = current.get(nama)
            if previous is None or parsed_timestamp < previous:
                current[nama] = parsed_timestamp

    series: list[dict[str, Any]] = []
    for offset in range(days):
        current_date = start_date + timedelta(days=offset)
        tanggal_label = current_date.strftime("%d/%m/%Y")
        entries = attendance_by_day.get(tanggal_label, {})
        hadir = len(entries)
        telat = sum(1 for timestamp in entries.values() if timestamp and bot.is_late_submission(timestamp))
        tepat = max(hadir - telat, 0)
        belum = max(total_teknisi - hadir, 0)
        percent = round((hadir / total_teknisi) * 100, 1) if total_teknisi else 0.0
        series.append(
            {
                "date": tanggal_label,
                "short_label": current_date.strftime("%d/%m"),
                "hadir": hadir,
                "belum": belum,
                "telat": telat,
                "tepat": tepat,
                "percent": percent,
                "total": total_teknisi,
            }
        )
    return series


def build_attendance_heatmap(target_date: datetime | None = None, days: int = 35) -> list[dict[str, Any]]:
    trend = build_attendance_trend(target_date, days)
    heatmap: list[dict[str, Any]] = []
    for item in trend:
        percent = item["percent"]
        if percent >= 90:
            level = 4
        elif percent >= 75:
            level = 3
        elif percent >= 50:
            level = 2
        elif percent > 0:
            level = 1
        else:
            level = 0
        heatmap.append(
            {
                "date": item["date"],
                "short_label": item["short_label"],
                "hadir": item["hadir"],
                "total": item["total"],
                "percent": percent,
                "level": level,
            }
        )
    return heatmap


def build_ops_overview(target_date: datetime | None = None) -> dict[str, Any]:
    selected_date = (target_date or bot.get_target_absen_date()).strftime("%d/%m/%Y")
    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    headers, all_rows = bot.get_sbb_headers_and_rows()
    tanggal_column = bot.find_form_column_index(headers, "tanggal", "date")
    timestamp_column = bot.find_form_column_index(headers, "timestamp", "waktu", "datetime")
    request_id_column = bot.find_form_column_index(headers, "request id", "id request", "id")
    nama_column = bot.find_form_column_index(headers, "nama teknisi", "nama")
    keperluan_column = bot.find_form_column_index(headers, "keperluan", "purpose")
    nominal_column = bot.find_form_column_index(headers, "nominal", "amount")
    approved_column = bot.find_form_column_index(headers, "nominal approved", "approved nominal", "nominal acc")
    metode_column = bot.find_form_column_index(headers, "metode")
    status_column = bot.find_form_column_index(headers, "status")
    plat_column = bot.find_form_column_index(headers, "plat", "plate", "nopol")
    approved_by_column = bot.find_form_column_index(headers, "approved by", "approval by")

    filtered_rows: list[dict[str, Any]] = []
    for row in all_rows[1:]:
        tanggal = row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else ""
        if tanggal != selected_date:
            continue
        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        filtered_rows.append(
            {
                "request_id": row[request_id_column - 1].strip() if request_id_column and len(row) >= request_id_column else "",
                "timestamp": timestamp_value,
                "parsed_timestamp": bot.parse_sheet_timestamp(timestamp_value) or fallback_timestamp,
                "nama_teknisi": row[nama_column - 1].strip() if nama_column and len(row) >= nama_column else "",
                "keperluan": row[keperluan_column - 1].strip() if keperluan_column and len(row) >= keperluan_column else "",
                "nominal": bot.parse_positive_integer(row[nominal_column - 1]) if nominal_column and len(row) >= nominal_column else 0,
                "approved": bot.parse_positive_integer(row[approved_column - 1]) if approved_column and len(row) >= approved_column else 0,
                "metode": row[metode_column - 1].strip() if metode_column and len(row) >= metode_column else "",
                "status": row[status_column - 1].strip().upper() if status_column and len(row) >= status_column else "PENDING",
                "plat": row[plat_column - 1].strip() if plat_column and len(row) >= plat_column else "",
                "approved_by": row[approved_by_column - 1].strip() if approved_by_column and len(row) >= approved_by_column else "",
            }
        )

    filtered_rows.sort(key=lambda item: item["parsed_timestamp"], reverse=True)

    status_counts = {"PENDING": 0, "APPROVED": 0, "COMPLETED": 0, "REJECTED": 0}
    method_counts: dict[str, int] = {}
    purpose_counts: dict[str, int] = {}
    total_nominal = 0
    total_approved = 0
    for item in filtered_rows:
        status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
        total_nominal += item["nominal"] or 0
        total_approved += item["approved"] or 0
        metode = item["metode"] or "LAINNYA"
        method_counts[metode] = method_counts.get(metode, 0) + 1
        for purpose in [segment.strip().upper() for segment in str(item["keperluan"]).split(",") if segment.strip()]:
            purpose_counts[purpose] = purpose_counts.get(purpose, 0) + 1

    top_methods = sorted(method_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
    top_purposes = sorted(purpose_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:5]
    return {
        "date": selected_date,
        "total_requests": len(filtered_rows),
        "total_nominal": bot.format_rupiah(total_nominal),
        "total_approved": bot.format_rupiah(total_approved),
        "status_counts": status_counts,
        "status_chart": [
            {"label": label.title(), "value": value}
            for label, value in status_counts.items()
        ],
        "top_methods": top_methods,
        "top_purposes": top_purposes,
        "latest_requests": filtered_rows[:6],
    }


def build_teknisi_rows(target_date: datetime | None = None) -> list[dict[str, Any]]:
    stats = bot.build_absen_stats(target_date)
    target_label = stats["tanggal_absen"]
    rows: list[dict[str, Any]] = []

    for nama in stats["semua_teknisi"]:
        profile = bot.get_teknisi_profile(nama)
        latest = bot.get_latest_absen_for_teknisi(nama)
        is_present_today = nama in stats["hadir_set"]
        latest_for_today = latest if latest.get("tanggal_absen") == target_label else {}
        group_name = bot.map_real_job_to_report_group(profile.get("real_job", "")) or "-"
        rows.append(
            {
                "nama": nama,
                "nik": profile.get("nik", ""),
                "real_job": profile.get("real_job", ""),
                "group_name": group_name,
                "sto": profile.get("sto", ""),
                "username": profile.get("telegram_username", ""),
                "chat_id": profile.get("telegram_chat_id", ""),
                "is_present_today": is_present_today,
                "status_today": "SUDAH ABSEN" if is_present_today else "BELUM ABSEN",
                "latest_timestamp": latest_for_today.get("timestamp", latest.get("timestamp", "")),
                "latest_keterangan": latest_for_today.get("keterangan", latest.get("keterangan", "")),
                "latest_status_absen": latest_for_today.get("status_absen", latest.get("status_absen", "")),
                "latest_stream": latest_for_today.get("stream", latest.get("stream", "")),
            }
        )

    rows.sort(key=lambda item: (item["status_today"] != "BELUM ABSEN", item["nama"]))
    return rows


def build_recent_attendance(nama: str, limit: int = 7) -> list[dict[str, str]]:
    headers = bot.sheet_call("row_values", 1)
    all_rows = bot.sheet_call("get_all_values")
    nama_column = bot.get_nama_teknisi_column_index(headers)
    timestamp_column = bot.get_timestamp_column_index(headers)
    tanggal_column = bot.get_tanggal_absen_column_index(headers)
    keterangan_column = bot.find_form_column_index(headers, "keterangan", "status")
    status_absen_column = bot.find_form_column_index(headers, "status absen")
    stream_column = bot.find_form_column_index(headers, "stream")
    evident_column = bot.get_evident_column_index(headers)
    freetext_column = bot.find_form_column_index(headers, "freetext")
    if nama_column is None:
        return []

    entries: list[tuple[datetime | None, dict[str, str]]] = []
    fallback_timestamp = datetime.min.replace(tzinfo=bot.LOCAL_TIMEZONE)
    for row in all_rows[1:]:
        row_name = row[nama_column - 1].strip() if len(row) >= nama_column else ""
        if row_name != nama:
            continue
        timestamp_value = row[timestamp_column - 1].strip() if timestamp_column and len(row) >= timestamp_column else ""
        entry = {
            "timestamp": timestamp_value,
            "tanggal_absen": row[tanggal_column - 1].strip() if tanggal_column and len(row) >= tanggal_column else "",
            "keterangan": row[keterangan_column - 1].strip() if keterangan_column and len(row) >= keterangan_column else "",
            "status_absen": row[status_absen_column - 1].strip() if status_absen_column and len(row) >= status_absen_column else "",
            "stream": row[stream_column - 1].strip() if stream_column and len(row) >= stream_column else "",
            "evident": row[evident_column - 1].strip() if evident_column and len(row) >= evident_column else "",
            "freetext": row[freetext_column - 1].strip() if freetext_column and len(row) >= freetext_column else "",
        }
        entries.append((bot.parse_sheet_timestamp(timestamp_value), entry))

    entries.sort(key=lambda item: item[0] or fallback_timestamp, reverse=True)
    return [entry for _, entry in entries[:limit]]


def append_ai_chat_message(role: str, content: str) -> list[dict[str, str]]:
    history = session.get("ai_chat_history", [])
    history.append({"role": role, "content": content})
    history = history[-20:]
    session["ai_chat_history"] = history
    return history


def get_web_upload_context(conversation_key: str) -> str:
    docs = WEB_AI_UPLOAD_CONTEXTS.get(conversation_key, [])
    if not docs:
        return ""

    blocks: list[str] = []
    for index, item in enumerate(docs, start=1):
        name = item.get("name", f"Dokumen {index}")
        text = item.get("text", "").strip()
        if not text:
            continue
        blocks.append(f"Dokumen upload {index}: {name}\n{text}")
    return "\n\n".join(blocks).strip()


def extract_uploaded_file_text(uploaded_file: Any, max_chars: int = 12000) -> str:
    filename = str(getattr(uploaded_file, "filename", "") or "").strip()
    if not filename:
        return ""

    raw_bytes = uploaded_file.read()
    uploaded_file.stream.seek(0)
    extension = os.path.splitext(filename)[1].lower()

    if extension in {".txt", ".md", ".csv", ".json", ".log"}:
        return raw_bytes.decode("utf-8", errors="ignore")[:max_chars].strip()

    if extension == ".pdf" and getattr(bot, "PdfReader", None) is not None:
        try:
            reader = bot.PdfReader(io.BytesIO(raw_bytes))
            chunks: list[str] = []
            for page in reader.pages[:10]:
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    chunks.append(page_text)
                if sum(len(chunk) for chunk in chunks) >= max_chars:
                    break
            return "\n".join(chunks)[:max_chars].strip()
        except Exception:
            return ""

    return ""


@app.route("/")
def dashboard() -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    stats = bot.build_absen_stats(page["target_date"])
    top_late = bot.build_late_ranking(bot.sheet_call("row_values", 1))[:10]
    trend = build_attendance_trend(page["target_date"], 14)
    heatmap = build_attendance_heatmap(page["target_date"], 35)
    ops_overview = build_ops_overview(page["target_date"])
    return render_template(
        "dashboard.html",
        **page,
        stats=stats,
        top_late=top_late,
        group_overview=build_group_overview(stats),
        attendance_trend=trend,
        attendance_heatmap=heatmap,
        ops_overview=ops_overview,
    )


@app.route("/teknisi")
def teknisi_list() -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    rows = build_teknisi_rows(page["target_date"])
    query = request.args.get("q", "").strip().lower()
    status_filter = request.args.get("status", "all").strip().lower()
    group_filter = request.args.get("group", "all").strip().upper()
    sto_filter = request.args.get("sto", "all").strip().upper()

    filtered = rows
    if query:
        filtered = [
            row
            for row in filtered
            if query in row["nama"].lower()
            or query in row["nik"].lower()
            or query in row["real_job"].lower()
            or query in row["sto"].lower()
            or query in row["username"].lower()
        ]
    if status_filter in {"sudah absen", "belum absen"}:
        filtered = [row for row in filtered if row["status_today"].lower() == status_filter]
    if group_filter != "ALL":
        filtered = [row for row in filtered if row["group_name"].upper() == group_filter]
    if sto_filter != "ALL":
        filtered = [row for row in filtered if row["sto"].upper() == sto_filter]

    groups = sorted({row["group_name"] for row in rows if row["group_name"] and row["group_name"] != "-"})
    stos = sorted({row["sto"] for row in rows if row["sto"]})
    return render_template(
        "teknisi_list.html",
        **page,
        rows=filtered,
        groups=groups,
        stos=stos,
        query=query,
        status_filter=status_filter,
        group_filter=group_filter,
        sto_filter=sto_filter,
        total_rows=len(filtered),
    )


@app.route("/teknisi/<path:nama>")
def teknisi_detail(nama: str) -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    known_names = set(bot.get_teknisi_options())
    if nama not in known_names:
        abort(404)

    profile = bot.get_teknisi_profile(nama)
    latest = bot.get_latest_absen_for_teknisi(nama)
    recent_entries = build_recent_attendance(nama)
    stats = bot.build_absen_stats(page["target_date"])
    current_status = "SUDAH ABSEN" if nama in stats["hadir_set"] else "BELUM ABSEN"
    return render_template(
        "teknisi_detail.html",
        **page,
        nama=nama,
        profile=profile,
        latest=latest,
        recent_entries=recent_entries,
        current_status=current_status,
    )


@app.route("/ops")
def ops_page() -> str:
    selected_date = parse_selected_date(request.args.get("date"))
    page = build_page_context(selected_date)
    ops_overview = build_ops_overview(page["target_date"])
    return render_template(
        "ops.html",
        **page,
        ops_overview=ops_overview,
    )


@app.route("/ai", methods=["GET", "POST"])
def ai_page() -> str:
    page = build_page_context(parse_selected_date(request.values.get("date")))
    query = request.values.get("q", "").strip()
    reset_requested = request.values.get("reset", "").strip() == "1"
    result_html: Markup | None = None
    error_message = ""
    conversation_key = session.get("ai_conversation_key")
    if not conversation_key:
        conversation_key = f"web:{secrets.token_hex(12)}"
        session["ai_conversation_key"] = conversation_key

    if reset_requested:
        bot.clear_ai_conversation(conversation_key)
        session["ai_chat_history"] = []
        WEB_AI_UPLOAD_CONTEXTS.pop(conversation_key, None)
        query = ""
        result_html = Markup(
            f"{bot.report_title('♻️ SESI AI WEB DIRESET')}\n\n{bot.REPORT_SEPARATOR}\nSekarang kamu bisa mulai obrolan baru."
        )

    uploaded_file = request.files.get("attachment")
    if uploaded_file and str(getattr(uploaded_file, "filename", "") or "").strip():
        extracted_text = extract_uploaded_file_text(uploaded_file)
        if extracted_text:
            docs = WEB_AI_UPLOAD_CONTEXTS.setdefault(conversation_key, [])
            docs.append(
                {
                    "name": uploaded_file.filename,
                    "text": extracted_text,
                }
            )
            docs[:] = docs[-3:]
            append_ai_chat_message("assistant", f"Dokumen upload masuk ke konteks AI: {uploaded_file.filename}")
        else:
            error_message = "File belum bisa dibaca. Gunakan TXT, MD, CSV, JSON, LOG, atau PDF yang teksnya bisa diekstrak."

    if query and not reset_requested:
        try:
            append_ai_chat_message("user", query)
            ai_result = bot.build_ai_response(
                query,
                conversation_key=conversation_key,
                extra_context=get_web_upload_context(conversation_key),
            )
            append_ai_chat_message("assistant", bot.strip_html_report(ai_result))
            result_html = Markup(ai_result)
        except Exception as exc:
            error_message = str(exc)
    return render_template(
        "ai.html",
        **page,
        query=query,
        result_html=result_html,
        error_message=error_message,
        examples=AI_EXAMPLES,
        chat_history=session.get("ai_chat_history", []),
        uploaded_docs=WEB_AI_UPLOAD_CONTEXTS.get(conversation_key, []),
    )


@app.route("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "time": datetime.now(bot.LOCAL_TIMEZONE).isoformat()}


if __name__ == "__main__":
    app.run(
        host=os.getenv("WEB_HOST", "0.0.0.0"),
        port=int(os.getenv("WEB_PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
    )
