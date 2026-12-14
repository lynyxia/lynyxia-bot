"""Load the user-supplied hangman word list.

The file is plain text: one word per line. Blank lines and lines starting with
``#`` are ignored, duplicates are collapsed, and only alphabetic words are
accepted. Words are uppercased so guesses can be compared case-insensitively.
"""

from __future__ import annotations

from pathlib import Path

from bot.modules.hangman.config import HangmanConfig


def load_words(config: HangmanConfig) -> list[str]:
    """Read and validate the word file, returning an empty list if unusable."""
    path = Path(config.word_file)
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []

    words: dict[str, None] = {}
    for line in lines:
        word = line.strip()
        if not word or word.startswith("#"):
            continue
        if len(word) > config.max_word_length or not word.isalpha():
            continue
        words.setdefault(word.upper(), None)
    return list(words)
