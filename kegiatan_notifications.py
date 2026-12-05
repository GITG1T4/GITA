"""Deliver activity evidence through the existing durable notification outbox."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent


async def send_notification(bot, notification, message):
    destination = dict(chat_id=notification['chat_id'],
                       message_thread_id=notification.get('thread_id'))
    photo = notification.get('evidence_file_path')
    if photo:
        path = Path(photo).resolve()
        if not path.is_relative_to((ROOT / 'uploads' / 'kegiatan').resolve()):
            raise ValueError('Evidence di luar direktori kegiatan')
        with path.open('rb') as image:
            await bot.send_photo(**destination, photo=image,
                                 caption=notification['message'], parse_mode=None)
    else:
        await bot.send_message(**destination, text=message, parse_mode='HTML')
