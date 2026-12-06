import json
import logging
from dataclasses import dataclass
from typing import Any
from typing import Callable

from gita.assistant.ollama_client import ollama_chat


MAX_TOOL_ROUNDS = 3
MAX_TOOL_RESULT_CHARS = 6000
MAX_ARGUMENT_CHARS = 120

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AssistantTool:
    name: str
    description: str
    parameters: dict[str, str]
    run: Callable[..., str]

    def schema(self) -> dict[str, Any]:
        properties = {name: {"type": "string", "description": text} for name, text in self.parameters.items()}
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {"type": "object", "properties": properties, "required": list(self.parameters)},
            },
        }


def read_tool_arguments(raw_arguments: Any) -> dict[str, Any]:
    if isinstance(raw_arguments, str):
        try:
            raw_arguments = json.loads(raw_arguments or "{}")
        except json.JSONDecodeError:
            return {}
    return raw_arguments if isinstance(raw_arguments, dict) else {}


def execute_tool(tool: AssistantTool | None, raw_arguments: Any) -> str:
    if tool is None:
        return "Tool tidak dikenal. Jawab dengan data yang sudah ada."
    arguments = read_tool_arguments(raw_arguments)
    clean_arguments: dict[str, str] = {}
    for name in tool.parameters:
        value = str(arguments.get(name, "")).strip()
        if not value or len(value) > MAX_ARGUMENT_CHARS:
            return f"Argumen '{name}' wajib diisi dan maksimal {MAX_ARGUMENT_CHARS} karakter."
        clean_arguments[name] = value
    try:
        result = tool.run(**clean_arguments)
    except Exception:
        logger.exception("Tool AI %s gagal", tool.name)
        return "Data tidak dapat dibaca saat ini."
    return (result or "Tidak ada data.")[:MAX_TOOL_RESULT_CHARS]


def run_tool_conversation(model: str, messages: list[dict[str, Any]], tools: list[AssistantTool]) -> str:
    registry = {tool.name: tool for tool in tools}
    schemas = [tool.schema() for tool in tools]
    for _ in range(MAX_TOOL_ROUNDS):
        message = ollama_chat(model, messages, tools=schemas)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return str(message.get("content", "")).strip()
        messages.append({"role": "assistant", "content": message.get("content", ""), "tool_calls": tool_calls})
        for call in tool_calls:
            function = call.get("function") or {}
            name = str(function.get("name", ""))
            messages.append({"role": "tool", "tool_name": name, "content": execute_tool(registry.get(name), function.get("arguments"))})
    final_message = ollama_chat(model, messages)
    return str(final_message.get("content", "")).strip()
