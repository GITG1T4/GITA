import unittest
from unittest.mock import AsyncMock, patch, mock_open
from pathlib import Path
import kegiatan_notifications as n


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_photo_sent_to_same_topic(self):
        bot = AsyncMock()
        notification = dict(chat_id='-1003936924358', thread_id=193, message='Hadir',
                            evidence_file_path=str(n.ROOT / 'uploads/kegiatan/20261020/test.jpg'))
        with patch.object(Path, 'open', mock_open(read_data=b'jpeg')):
            await n.send_notification(bot, notification, 'Hadir')
        bot.send_photo.assert_awaited_once()
        self.assertEqual(bot.send_photo.call_args.kwargs['message_thread_id'], 193)
        bot.send_message.assert_not_awaited()

    async def test_absent_without_photo_sends_text(self):
        bot = AsyncMock()
        await n.send_notification(bot, dict(chat_id='1'), 'Tidak hadir')
        bot.send_message.assert_awaited_once()
        bot.send_photo.assert_not_awaited()

    async def test_outside_evidence_directory_denied(self):
        bot = AsyncMock()
        with self.assertRaises(ValueError):
            await n.send_notification(bot, dict(chat_id='1', evidence_file_path=str(n.ROOT/'bot.py')), 'test')
        bot.send_photo.assert_not_awaited()
