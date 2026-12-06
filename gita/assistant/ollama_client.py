import time
from pathlib import Path
from typing import Any

import requests

from gita.config import OLLAMA_BASE_URL
from gita.config import OLLAMA_TIMEOUT_SECONDS
from gita.config import SPEACHES_BASE_URL
from gita.config import SPEACHES_STT_MODEL


RETRYABLE_STATUS_CODES = {500, 502, 503, 504}
RETRY_DELAY_SECONDS = 3
TRANSCRIBE_TIMEOUT_SECONDS = 120
TRANSCRIBE_HOTWORDS = "ONT, ODP, OLT, STO, IndiHome, Indibiz, Tactical, KPRO, BIMA, WFM, Palangka Raya, Muara Teweh"


def ollama_chat(
    model: str,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    response_format: str | dict[str, Any] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 800,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": temperature, "num_predict": max_tokens},
    }
    if tools:
        payload["tools"] = tools
    if response_format:
        payload["format"] = response_format
    for attempt in range(2):
        try:
            response = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=OLLAMA_TIMEOUT_SECONDS)
        except requests.ConnectionError:
            if attempt == 0:
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            raise
        if response.status_code in RETRYABLE_STATUS_CODES and attempt == 0:
            time.sleep(RETRY_DELAY_SECONDS)
            continue
        response.raise_for_status()
        return response.json().get("message") or {}
    return {}


def is_transcription_enabled() -> bool:
    return bool(SPEACHES_BASE_URL)


def transcribe_audio(audio_path: Path) -> str:
    with audio_path.open("rb") as audio_file:
        response = requests.post(
            f"{SPEACHES_BASE_URL}/v1/audio/transcriptions",
            files={"file": (audio_path.name, audio_file)},
            data={"model": SPEACHES_STT_MODEL, "language": "id", "prompt": TRANSCRIBE_HOTWORDS},
            timeout=TRANSCRIBE_TIMEOUT_SECONDS,
        )
    response.raise_for_status()
    return str(response.json().get("text", "")).strip()
