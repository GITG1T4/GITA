import os,unittest
from unittest.mock import Mock,AsyncMock,patch
import bot

class InjectPrimaryTests(unittest.IsolatedAsyncioTestCase):
 async def test_manual_web_uses_inject_without_download_or_telegram(self):
  store=Mock();store.is_write_enabled.return_value=True
  store.claim_integration_job.return_value={'id':999,'payload':{}}
  context=Mock()
  with patch.dict(os.environ,BIMA_HYBRID_ENABLED='true',BIMA_PRIMARY_SOURCE='INJECT'),patch.object(bot,'postgres_store',store),patch.object(bot,'BIMA_LOGIN_SESSIONS',{}),patch('bima_hybrid_store.run_sync',return_value={'enabled':True,'generation':1}) as run,patch.object(bot,'run_wfm_download_exclusive',new_callable=AsyncMock) as download:
   await bot.process_manual_wfm_sync_jobs(context)
   run.assert_called_once_with(store,force=True);download.assert_not_called();store.complete_integration_job.assert_called_once();store.fail_integration_job.assert_not_called()
  context.bot.send_message.assert_not_called()
 async def test_keepalive_never_opens_browser_in_inject_mode(self):
  with patch.dict(os.environ,BIMA_HYBRID_ENABLED='true',BIMA_PRIMARY_SOURCE='INJECT'),patch.object(bot,'run_wfm_session_keepalive_exclusive',new_callable=AsyncMock) as keepalive:
   await bot.keep_wfm_session_alive(Mock());keepalive.assert_not_called()
 async def test_paused_download_still_runs_kpro(self):
  import bima_update_pause as pause
  api=Mock();api.BIMA_KPRO_AUTO_CHAIN_ENABLED=True;api.KPRO_AUTO_UPDATE_ENABLED=True;api.send_kpro_without_bima_export=AsyncMock()
  with patch.object(pause,'PAUSE_FILE') as file:
   file.exists.return_value=True
   self.assertTrue(await pause.skip_automatic_bima(Mock(),api));api.send_kpro_without_bima_export.assert_awaited_once()



class ManualExportPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_download_reaches_shared_worker_in_inject_mode(self):
        update = Mock()
        update.message.reply_text = AsyncMock()
        context = Mock(args=[])
        with (
            patch.dict(os.environ, BIMA_HYBRID_ENABLED="true", BIMA_PRIMARY_SOURCE="INJECT"),
            patch.object(bot, "is_owner_user", return_value=True),
            patch.object(bot, "_download_wfm_for_owner", new_callable=AsyncMock) as worker,
            patch("bima_update_pause.download_paused", return_value=False),
        ):
            await bot.download_wfm_command(update, context)
        worker.assert_awaited_once_with(update, context, "", "", "", export_only=False)

    async def test_scoped_download_is_export_only(self):
        update = Mock()
        update.message.reply_text = AsyncMock()
        context = Mock(args=["2026-11-21"])
        with (
            patch.dict(os.environ, BIMA_HYBRID_ENABLED="true", BIMA_PRIMARY_SOURCE="INJECT"),
            patch.object(bot, "parse_wfm_command_args", return_value=("2026-11-21", "", "")),
            patch.object(bot, "is_owner_user", return_value=True),
            patch.object(bot, "_download_wfm_for_owner", new_callable=AsyncMock) as worker,
            patch("bima_update_pause.download_paused", return_value=False),
        ):
            await bot.download_wfm_command(update, context)
        worker.assert_awaited_once_with(update, context, "2026-11-21", "", "", export_only=True)

    async def test_paused_manual_download_stops_before_worker(self):
        update = Mock()
        update.message.reply_text = AsyncMock()
        with (
            patch.object(bot, "is_owner_user", return_value=True),
            patch.object(bot, "_download_wfm_for_owner", new_callable=AsyncMock) as worker,
            patch("bima_update_pause.download_paused", return_value=True),
        ):
            await bot.download_wfm_command(update, Mock())
        worker.assert_not_awaited()
        self.assertIn("/bimadownload on", update.message.reply_text.await_args.args[0])


if __name__ == '__main__':
    unittest.main()
