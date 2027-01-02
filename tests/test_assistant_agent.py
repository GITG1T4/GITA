import unittest
from unittest import mock

from gita.assistant import agent, provider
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

    def test_number_without_tool_is_sent_back_to_fetch_data(self):
        replies = [
            {"content": "Ada 38 PS hari ini."},
            {"content": "", "tool_calls": [{"function": {"name": "cari_teknisi", "arguments": {"nama_atau_nik": "BUDI"}}}]},
            {"content": "Ada 11 PS hari ini."},
        ]
        with mock.patch.object(agent, "ollama_chat", side_effect=replies) as chat:
            answer = agent.run_tool_conversation("m", [{"role": "user", "content": "berapa PS hari ini"}], [PROFILE_TOOL])
        self.assertEqual(answer, "Ada 11 PS hari ini.")
        self.assertNotIn("38", str(chat.call_args_list[-1].args[1]))

    def test_number_that_stays_unsourced_is_marked(self):
        with mock.patch.object(agent, "ollama_chat", return_value={"content": "Ada 38 PS hari ini."}) as chat:
            answer = agent.run_tool_conversation("m", [{"role": "user", "content": "berapa PS hari ini"}], [PROFILE_TOOL])
        self.assertEqual(answer, agent.UNVERIFIED_NOTICE + "Ada 38 PS hari ini.")
        self.assertEqual(chat.call_count, 2)

    def test_harmless_numbers_do_not_trigger_a_reminder(self):
        for text in ("SA Palangkaraya membawahi **5 STO**:\n1. PLK\n2. **PYM**", "Sekarang 02/01/2027 15:04 WIB", "NIK 123 itu siapa?"):
            self.assertFalse(agent.has_unsourced_number(text, "cek 123"), text)
        for text in ("PLK 42", "- **PLK:** 8 orang", "| PLK | 12 |", "totalnya 5"):
            self.assertTrue(agent.has_unsourced_number(text, "cek 123"), text)

    def test_history_shows_tool_use_without_old_results(self):
        replies = [
            {"content": "", "tool_calls": [{"function": {"name": "cari_teknisi", "arguments": {"nama_atau_nik": "BUDI"}}}]},
            {"content": "Budi di PLK."},
        ]
        self.addCleanup(provider.clear_ai_conversation, "uji")
        for _ in range(provider.MAX_REMEMBERED_QUESTIONS + 2):
            with mock.patch.object(agent, "ollama_chat", side_effect=replies), mock.patch.object(provider, "OLLAMA_MODEL", "m"):
                provider.call_ollama_agent("Budi di mana?", [PROFILE_TOOL], "uji")
        history = provider.AI_MESSAGE_HISTORY["uji"]
        self.assertEqual([message["role"] for message in history], ["user", "assistant", "tool", "assistant"] * provider.MAX_REMEMBERED_QUESTIONS)
        self.assertEqual(history[2]["content"], agent.EXPIRED_RESULT)
        self.assertNotIn("Profil BUDI", str(history))


if __name__ == "__main__":
    unittest.main()
