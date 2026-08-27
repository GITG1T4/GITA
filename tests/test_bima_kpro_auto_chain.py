import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot


class BimaKproAutoChainTests(unittest.IsolatedAsyncioTestCase):
    def test_cycle_id_uses_local_minute(self):
        value = datetime(2026, 8, 27, 10, 35, 59, tzinfo=bot.LOCAL_TIMEZONE)
        self.assertEqual(bot.build_bima_kpro_sync_cycle_id(value), "20260827-1035")

    async def test_successful_bima_immediately_triggers_kpro_same_cycle(self):
        context = SimpleNamespace(job=object(), bot=AsyncMock())
        with (
            patch.object(bot, "build_wfm_target_chat_ids", return_value=("1",)),
            patch.object(bot, "build_bima_kpro_sync_cycle_id", return_value="20260827-1035"),
            patch.object(bot, "run_wfm_download_exclusive", AsyncMock(return_value=(Path("wfm.xlsx"), "ok"))),
            patch.object(bot, "append_wfm_gsheet_status_to_caption", AsyncMock(return_value=("ok", None))),
            patch.object(bot, "record_bima_auto_cycle", AsyncMock()) as record_cycle,
            patch.object(bot, "send_kpro_auto_update", AsyncMock()) as send_kpro,
            patch.object(bot, "log_bot_usage", AsyncMock()),
        ):
            await bot._send_wfm_auto_download_unlocked(context)

        self.assertEqual(record_cycle.await_args_list[-1].kwargs["status"], "SUCCESS")
        self.assertEqual(send_kpro.await_args.kwargs["sync_cycle_id"], "20260827-1035")
        self.assertEqual(send_kpro.await_args.kwargs["upstream_bima_status"], "SUCCESS")

    async def test_failed_bima_still_triggers_kpro(self):
        context = SimpleNamespace(job=object(), bot=AsyncMock())
        with (
            patch.object(bot, "build_wfm_target_chat_ids", return_value=("1",)),
            patch.object(bot, "build_bima_kpro_sync_cycle_id", return_value="20260827-1105"),
            patch.object(bot, "run_wfm_download_exclusive", AsyncMock(side_effect=RuntimeError("session expired"))),
            patch.object(bot, "record_bima_auto_cycle", AsyncMock()) as record_cycle,
            patch.object(bot, "send_kpro_auto_update", AsyncMock()) as send_kpro,
            patch.object(bot, "log_bot_usage", AsyncMock()),
        ):
            await bot._send_wfm_auto_download_unlocked(context)

        self.assertEqual(record_cycle.await_args_list[-1].kwargs["status"], "ERROR")
        self.assertEqual(send_kpro.await_args.kwargs["sync_cycle_id"], "20260827-1105")
        self.assertEqual(send_kpro.await_args.kwargs["upstream_bima_status"], "ERROR")


if __name__ == "__main__":
    unittest.main()
