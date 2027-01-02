from datetime import datetime
from html import escape
import re
from typing import Any

import requests

from gita.assistant.agent import AssistantTool
from gita.assistant.agent import keep_tool_trace
from gita.assistant.agent import run_tool_conversation
from gita.assistant.domain import describe_domain
from gita.assistant.ollama_client import is_transcription_enabled
from gita.assistant.ollama_client import ollama_chat
from gita.config import AI_PROVIDER
from gita.config import AI_TOOL_CALLING_ENABLED
from gita.config import OLLAMA_BASE_URL
from gita.config import OLLAMA_FALLBACK_MODEL
from gita.config import OLLAMA_MODEL
from gita.config import OLLAMA_TIMEOUT_SECONDS
from gita.config import OPENAI_API_BASE_URL
from gita.config import OPENAI_API_KEY
from gita.config import OPENAI_MODEL
from gita.config import OPENAI_TIMEOUT_SECONDS
from gita.config import REPORT_SEPARATOR
from gita.shared.text import normalize_text
from gita.shared.text import report_section
from gita.shared.text import report_title
from gita.shared.timezone import LOCAL_TIMEZONE


LAST_AI_ERROR = ""


AI_PREVIOUS_RESPONSE_IDS: dict[str, str] = {}


AI_MESSAGE_HISTORY: dict[str, list[dict[str, Any]]] = {}


MAX_REMEMBERED_QUESTIONS = 6


def is_real_ai_enabled() -> bool:
    return bool(get_live_ai_provider())


def get_live_ai_provider() -> str:
    provider = AI_PROVIDER
    if provider == "local":
        return ""
    if provider == "ollama":
        return "ollama" if OLLAMA_MODEL else ""
    if provider == "openai":
        return "openai" if OPENAI_API_KEY else ""
    if OLLAMA_MODEL:
        return "ollama"
    if OPENAI_API_KEY:
        return "openai"
    return ""


def get_live_ai_model() -> str:
    provider = get_live_ai_provider()
    if provider == "ollama":
        return OLLAMA_MODEL or "-"
    if provider == "openai":
        return OPENAI_MODEL or "-"
    return "-"


def get_live_ai_base_url() -> str:
    provider = get_live_ai_provider()
    if provider == "ollama":
        return OLLAMA_BASE_URL
    if provider == "openai":
        return OPENAI_API_BASE_URL
    return "-"


def get_live_ai_provider_label() -> str:
    provider = get_live_ai_provider()
    if provider == "ollama":
        return "Ollama"
    if provider == "openai":
        return "OpenAI"
    return "AI Lokal"


def set_last_ai_error(message: str = "") -> None:
    global LAST_AI_ERROR
    LAST_AI_ERROR = normalize_text(message).strip()


def get_last_ai_error() -> str:
    return LAST_AI_ERROR


def build_ai_diagnostic_message() -> str:
    provider = get_live_ai_provider()
    active_status = "YA" if provider else "TIDAK"
    key_preview = "-"
    if OPENAI_API_KEY:
        key_preview = f"{OPENAI_API_KEY[:7]}...{OPENAI_API_KEY[-4:]}" if len(OPENAI_API_KEY) >= 12 else "***"
    last_error = escape(get_last_ai_error() or "- belum ada error yang terekam")
    lines = [
        f"🔌 AI live aktif: {active_status}",
        f"⚙️ Konfigurasi provider: {escape(AI_PROVIDER)}",
        f"🧭 Provider aktif: {escape(get_live_ai_provider_label())}",
        f"🤖 Model aktif: {escape(get_live_ai_model())}",
        f"🌐 Base URL: {escape(get_live_ai_base_url())}",
        f"🧾 Error terakhir: {last_error}",
    ]
    if OPENAI_API_KEY:
        lines.append(f"🔑 OpenAI key terdeteksi: {escape(key_preview)}")
    if OLLAMA_MODEL:
        lines.append(f"🦙 Urutan model Ollama: {escape(' → '.join(ollama_models_in_order()))}")
        lines.append(f"🧰 Tool-calling data internal: {'AKTIF' if AI_TOOL_CALLING_ENABLED else 'NONAKTIF'}")
        lines.append(f"🎙️ Pesan suara (speaches): {'AKTIF' if is_transcription_enabled() else 'NONAKTIF'}")
    body = "\n".join(lines)
    hint = (
        "Kalau AI live masih gagal, penyebab paling sering adalah Ollama belum jalan, model Ollama belum di-pull, "
        "API key OpenAI tidak valid, atau quota OpenAI habis."
    )
    return (
        f"{report_title('🧪 DIAGNOSA AI LIVE')}\n\n"
        f"{report_section('STATUS', body)}\n\n"
        f"{report_section('CATATAN', hint)}"
    )


def sanitize_ai_question(question: str) -> str:
    cleaned = normalize_text(question)
    cleaned = re.sub(r"(?i)^/ai\s*", "", cleaned).strip()
    return cleaned


def format_live_ai_message(text: str, titled: bool = True) -> str:
    bulleted = re.sub(r"(?m)^[ \t]*[\*\-][ \t]+", "• ", text)
    safe = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(bulleted))
    if not titled:
        return safe
    provider_label = get_live_ai_provider_label()
    return f"{report_title(f'🤖 AI LIVE - {provider_label.upper()}')}\n\n{safe}"


def clear_ai_conversation(conversation_key: str | None) -> None:
    if not conversation_key:
        return
    AI_PREVIOUS_RESPONSE_IDS.pop(conversation_key, None)
    AI_MESSAGE_HISTORY.pop(conversation_key, None)


def build_ai_conversation_key(
    chat_id: int | str | None,
    user_id: int | str | None = None,
    thread_id: int | str | None = None,
) -> str:
    return f"chat:{chat_id or 'unknown'}:user:{user_id or 'unknown'}:thread:{thread_id or 0}"


def extract_openai_text(payload: dict[str, Any]) -> str:
    output_text = str(payload.get("output_text", "")).strip()
    if output_text:
        return output_text

    chunks: list[str] = []
    for item in payload.get("output", []):
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            content_type = str(content.get("type", "")).lower()
            if content_type in {"output_text", "text"}:
                text = str(content.get("text", "")).strip()
                if text:
                    chunks.append(text)
    return "\n".join(chunks).strip()


def get_ai_system_instructions() -> str:
    return (
        "Anda adalah AI operasional untuk sistem Absen Lensa. "
        "Gunakan Bahasa Indonesia yang natural, singkat, jelas, dan terasa seperti asisten yang benar-benar bisa diajak ngobrol. "
        "Gunakan hanya fakta dari bagian KONTEKS LOKAL untuk menjawab pertanyaan yang terkait absensi, teknisi, order, Google Drive, rekap, username, atau data internal. "
        "Jika konteks lokal tidak cukup untuk menjawab dengan pasti, katakan keterbatasannya secara jujur dan beri saran pertanyaan lanjutan yang lebih spesifik. "
        "Jangan mengarang jumlah, nama, tanggal, username, status, link Drive, atau data teknisi. "
        "Untuk sapaan ringan atau pertanyaan umum, tetap jawab hangat dan to the point."
    )


def build_live_ai_context_prompt(question: str, context_text: str) -> str:
    return (
        f"Waktu lokal: {datetime.now(LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M:%S')} WIB\n\n"
        f"KONTEKS LOKAL:\n{context_text}\n\n"
        f"PERTANYAAN USER:\n{question}"
    )


def ollama_models_in_order() -> list[str]:
    return [model for model in dict.fromkeys([OLLAMA_MODEL, OLLAMA_FALLBACK_MODEL]) if model]


def describe_ai_error(exc: Exception) -> str:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"HTTP {exc.response.status_code} - {exc.response.text[:500]}"
    return str(exc)


def ask_ollama_with_fallback(build_answer: Any) -> str:
    last_error: Exception = ValueError("Model Ollama belum diatur.")
    for model in ollama_models_in_order():
        try:
            text = build_answer(model)
            if text:
                set_last_ai_error("")
                return text
            last_error = ValueError(f"{model} tidak mengembalikan teks jawaban.")
        except Exception as exc:
            last_error = exc
        set_last_ai_error(describe_ai_error(last_error))
    raise last_error


def build_ollama_messages(system_prompt: str, question: str, conversation_key: str | None) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    messages.extend(AI_MESSAGE_HISTORY.get(conversation_key or "", []))
    messages.append({"role": "user", "content": question})
    return messages


def remember_ai_exchange(conversation_key: str | None, question: str, answer: str, trace: list[dict[str, Any]] | None = None) -> None:
    if not conversation_key:
        return
    history = [*AI_MESSAGE_HISTORY.get(conversation_key, []), {"role": "user", "content": question}, *(trace or []), {"role": "assistant", "content": answer}]
    starts = [position for position, message in enumerate(history) if message["role"] == "user"][-MAX_REMEMBERED_QUESTIONS:]
    AI_MESSAGE_HISTORY[conversation_key] = history[starts[0]:]


def call_ollama_live_ai(question: str, context_text: str, conversation_key: str | None = None) -> str:
    system_prompt = "\n\n".join([get_ai_system_instructions(), describe_domain(), f"KONTEKS LOKAL TERBARU:\n{context_text}"])
    answer = ask_ollama_with_fallback(
        lambda model: str(ollama_chat(model, build_ollama_messages(system_prompt, question, conversation_key)).get("content", "")).strip()
    )
    remember_ai_exchange(conversation_key, question, answer)
    return answer


def get_ai_agent_instructions() -> str:
    return (
        f"{get_ai_system_instructions()} "
        "Untuk data internal (order, saldo, PS, absensi, keterlambatan, teknisi, NIK, grup, STO, evident, dokumen Drive) selalu panggil tool yang sesuai "
        "dan jawab hanya dari hasil tool atau PENGETAHUAN TETAP. Boleh memanggil beberapa tool bila pertanyaan membutuhkan. "
        "Jika hasil tool kosong atau tidak cocok, katakan apa adanya. "
        f"Waktu lokal sekarang: {datetime.now(LOCAL_TIMEZONE).strftime('%d/%m/%Y %H:%M')} WIB.\n\n"
        f"{describe_domain()}"
    )


def call_ollama_agent(question: str, tools: list[AssistantTool], conversation_key: str | None = None) -> str:
    opening = build_ollama_messages(get_ai_agent_instructions(), question, conversation_key)
    messages: list[dict[str, Any]] = []

    def answer_with(model: str) -> str:
        messages[:] = opening
        return run_tool_conversation(model, messages, tools)

    answer = ask_ollama_with_fallback(answer_with)
    remember_ai_exchange(conversation_key, question, answer, keep_tool_trace(messages[len(opening):]))
    return answer


def call_openai_live_ai(question: str, context_text: str, conversation_key: str | None = None) -> str:
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    instructions = get_ai_system_instructions()
    prompt = build_live_ai_context_prompt(question, context_text)

    payload: dict[str, Any] = {
        "model": OPENAI_MODEL,
        "instructions": instructions,
        "input": prompt,
    }
    previous_response_id = AI_PREVIOUS_RESPONSE_IDS.get(conversation_key or "")
    if previous_response_id:
        payload["previous_response_id"] = previous_response_id

    try:
        response = requests.post(
            f"{OPENAI_API_BASE_URL}/responses",
            headers=headers,
            json=payload,
            timeout=OPENAI_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        response_payload = response.json()
        text = extract_openai_text(response_payload)
        if not text:
            raise ValueError("AI live tidak mengembalikan teks jawaban.")

        response_id = str(response_payload.get("id", "")).strip()
        if conversation_key and response_id:
            AI_PREVIOUS_RESPONSE_IDS[conversation_key] = response_id
        set_last_ai_error("")
        return text
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else "?"
        response_text = ""
        if exc.response is not None:
            try:
                response_text = exc.response.text[:500]
            except Exception:
                response_text = ""
        detail = f"HTTP {status_code}"
        if response_text:
            detail = f"{detail} - {response_text}"
        set_last_ai_error(detail)
        raise
    except requests.RequestException as exc:
        set_last_ai_error(str(exc))
        raise
    except Exception as exc:
        set_last_ai_error(str(exc))
        raise


def build_ai_help_message() -> str:
    contoh = "\n".join(
        [
            "- /ai siapa yang belum absen hari ini",
            "- /ai tampilkan rekap absen hari ini",
            "- /ai siapa yang paling sering telat",
            "- /ai cari NIK 25030220",
            "- /ai data NUGROHO ATMOJO",
            "- /ai evident NUGROHO ATMOJO",
            "- /ai anggota B2C",
            "- /ai sto PLK, PYM",
            "- /ai berapa saldo order hari ini",
            "- /ai order mendesak di PLK",
            "- /ai drive SOP LENSA",
            "- /ai ringkas dokumen drive SOP LENSA",
            "- /aireset untuk reset sesi obrolan AI",
            "- /aidiag untuk cek status AI live",
        ]
    )
    provider = get_live_ai_provider()
    if provider == "ollama":
        mode_label = f"AI Live (Ollama - {OLLAMA_MODEL})"
    elif provider == "openai":
        mode_label = f"AI Live (OpenAI - {OPENAI_MODEL})"
    else:
        mode_label = "AI Lokal (rule-based)"
    return (
        f"{report_title('🤖 AI ABSEN LENSA')}\n\n"
        f"{REPORT_SEPARATOR}\n"
        f"Mode aktif: {escape(mode_label)}\n"
        "Saya bisa bantu jawab dari database PostgreSQL (teknisi, absensi, rekap, OPS, log), Google Drive, dan fallback Sheet bila diperlukan.\n\n"
        "Contoh pertanyaan:\n"
        f"{contoh}"
    )
