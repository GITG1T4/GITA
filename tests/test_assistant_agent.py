import unittest
from unittest import mock

from gita.assistant import agent
from gita.assistant.agent import AssistantTool


def lookup_profile(nama_atau_nik: str) -> str:
    return f"Profil {nama_atau_nik}: STO PLK"


PROFILE_TOOL = AssistantTool("cari_teknisi", "Profil teknisi", {"nama_atau_nik": "Nama atau NIK"}, lookup_profile)


class ToolConversationTest(unittest.TestCase):
    def test_runs_requested_tool_then_returns_final_answer(self):
        replies = [
            {"content": "", "tool_calls": [{"function": {"name": "cari_teknisi", "arguments": {"nama_atau_nik": "BUDI"}}}]},
            {"content": "Budi bertugas di STO PLK."},
        ]
        with mock.patch.object(agent, "ollama_chat", side_effect=replies) as chat:
            answer = agent.run_tool_conversation("qwen3.5:4b", [{"role": "user", "content": "Budi di STO mana?"}], [PROFILE_TOOL])
        self.assertEqual(answer, "Budi bertugas di STO PLK.")
        tool_message = chat.call_args_list[1].args[1][-1]
        self.assertEqual(tool_message, {"role": "tool", "tool_name": "cari_teknisi", "content": "Profil BUDI: STO PLK"})

    def test_rejects_missing_or_oversized_arguments(self):
        self.assertIn("wajib diisi", agent.execute_tool(PROFILE_TOOL, {}))
        self.assertIn("wajib diisi", agent.execute_tool(PROFILE_TOOL, {"nama_atau_nik": "x" * 500}))

    def test_unknown_tool_and_string_arguments(self):
        self.assertIn("tidak dikenal", agent.execute_tool(None, {}))
        self.assertEqual(agent.execute_tool(PROFILE_TOOL, '{"nama_atau_nik": "123"}'), "Profil 123: STO PLK")

    def test_tool_failure_returns_generic_message(self):
        broken_tool = AssistantTool("rusak", "Selalu gagal", {}, mock.Mock(side_effect=RuntimeError("db down")))
        self.assertEqual(agent.execute_tool(broken_tool, {}), "Data tidak dapat dibaca saat ini.")

    def test_stops_after_round_limit_with_plain_answer(self):
        looping_reply = {"content": "", "tool_calls": [{"function": {"name": "cari_teknisi", "arguments": {"nama_atau_nik": "A"}}}]}
        replies = [looping_reply] * agent.MAX_TOOL_ROUNDS + [{"content": "Jawaban akhir"}]
        with mock.patch.object(agent, "ollama_chat", side_effect=replies) as chat:
            answer = agent.run_tool_conversation("qwen3.5:4b", [{"role": "user", "content": "?"}], [PROFILE_TOOL])
        self.assertEqual(answer, "Jawaban akhir")
        self.assertNotIn("tools", chat.call_args_list[-1].kwargs)


if __name__ == "__main__":
    unittest.main()
