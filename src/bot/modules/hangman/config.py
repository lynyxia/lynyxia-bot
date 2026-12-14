"""Configuration for the hangman module."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class HangmanConfig(BaseModel):
    # Relative paths resolve from the working directory (/app in Docker).
    word_file: str = "bot_data/hangman.txt"
    # Wrong guesses allowed before the word is revealed.
    max_wrong: int = Field(default=6, ge=1, le=26)
    # Reset after every guess; expiring reveals the word.
    inactivity_seconds: float = Field(default=120.0, gt=0, le=3600)
    # Lines longer than this are ignored so a bad file cannot flood chat.
    max_word_length: int = Field(default=64, ge=1, le=128)
    # How many recent words to avoid repeating, per channel.
    recent_words: int = Field(default=10, ge=0, le=100)

    @field_validator("word_file", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value
