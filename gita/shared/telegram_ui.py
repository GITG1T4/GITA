from telegram import ReplyKeyboardMarkup

from gita.shared.text import normalize_text


def chunk_buttons(options: list[str], size: int = 2) -> list[list[str]]:
    return [options[index:index + size] for index in range(0, len(options), size)]


def make_keyboard(options: list[str]) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        chunk_buttons(options),
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder="Pilih salah satu",
    )


def make_dynamic_keyboard(options: list[str], placeholder: str = "Pilih salah satu") -> ReplyKeyboardMarkup:
    cleaned = [normalize_text(option) for option in options if normalize_text(option)]
    return ReplyKeyboardMarkup(
        chunk_buttons(list(dict.fromkeys(cleaned))),
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder=placeholder,
    )
