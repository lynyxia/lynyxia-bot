"""Hangman in chat: ``!hangman`` starts, ``!guess <letter|word>`` plays it.

One round runs per channel at a time. Words come from a user-supplied text file
that is re-read on every ``!hangman``, so adding words needs no bot restart.
Everyone may guess; the last correct letter or a correct whole word wins.
All output uses ``ctx.reply`` and therefore the shared send queue, blocklist and
per-channel output gate. While the stream is live, starting a round is subject
to the normal live gate, but ``!guess`` is exempt so viewers can still play.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from bot.core.event_router import CommandContext
from bot.modules.base import Module, ModuleContext
from bot.modules.hangman.config import HangmanConfig
from bot.modules.hangman.words import load_words

NO_WORDS = "No hangman words found. Add words to bot_data/hangman.txt."
NO_GAME = "No hangman game is running. Type !hangman to start one."
ALREADY = "A hangman game is already running here. Use !hangman status to see it."
USAGE_HANGMAN = "Usage: !hangman [start|status|cancel]"
USAGE_GUESS = "Usage: !guess <letter> or !guess <word>"
ONLY_STARTER = "Only the person who started this game can cancel it."

Responder = Callable[[str], Awaitable[None]]


@dataclass
class HangmanSession:
    word: str
    guessed: set[str] = field(default_factory=set)
    wrong: list[str] = field(default_factory=list)
    starter: str = ""
    started_at: float = field(default_factory=time.monotonic)
    responder: Responder | None = None
    timer: asyncio.Task[None] | None = None


def mention(name: str) -> str:
    """Turn a display name into a clickable Twitch @mention."""
    if not name or name.startswith("@"):
        return name
    return f"@{name}"


class HangmanModule(Module):
    name = "hangman"

    def __init__(self, context: ModuleContext) -> None:
        super().__init__(context)
        self.config = HangmanConfig.model_validate(context.config)
        self._sessions: dict[str, HangmanSession] = {}
        self._recent: dict[str, deque[str]] = {}
        self._lock = asyncio.Lock()

    async def setup(self) -> None:
        router = self.context.router
        self.subscribe(router.on_command("hangman", self.on_hangman))
        self.subscribe(router.on_command("guess", self.on_guess))

    async def stop(self) -> None:
        for session in list(self._sessions.values()):
            self._cancel_timer(session)
        self._sessions.clear()
        self._recent.clear()
        await super().stop()

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    async def on_hangman(self, ctx: CommandContext) -> None:
        if not ctx.channel_id:
            return
        sub = ctx.args[0].strip().lower() if ctx.args else "start"
        if sub == "status":
            await self._status(ctx)
            return
        if sub == "cancel":
            await self._cancel(ctx)
            return
        if sub != "start":
            await ctx.reply(USAGE_HANGMAN)
            return

        # Reload on every start: editing the mounted file needs no restart.
        words = await asyncio.to_thread(load_words, self.config)
        if not words:
            await ctx.reply(NO_WORDS)
            return

        name = ctx.author_login or ctx.author_name or ctx.author_id
        reply: str
        async with self._lock:
            if ctx.channel_id in self._sessions:
                reply = ALREADY
            else:
                recent = self._recent.setdefault(
                    ctx.channel_id, deque(maxlen=self.config.recent_words)
                )
                candidates = [word for word in words if word not in recent]
                word = random.choice(candidates or words)
                recent.append(word)
                session = HangmanSession(
                    word=word, starter=name, responder=ctx.reply
                )
                self._sessions[ctx.channel_id] = session
                self._schedule_timer(ctx.channel_id, session)
                reply = (
                    f"{mention(name)} has started a game of Hangman! "
                    f"Guess a letter with !guess <letter>. "
                    f"The word is: {self._board(session)} "
                )
        await ctx.reply(reply)

    async def on_guess(self, ctx: CommandContext) -> None:
        if not ctx.channel_id:
            return
        status = self.context.services.live_status
        live = status is not None and status.is_live(ctx.channel_id)
        guess = ctx.args[0].strip().upper() if ctx.args else ""
        is_letter = len(guess) == 1 and guess.isalpha()
        is_word = 1 < len(guess) <= self.config.max_word_length and guess.isalpha()
        if not (is_letter or is_word):
            # Even while playing, malformed guesses should not spam a live chat.
            if not live:
                await ctx.reply(USAGE_GUESS)
            return

        name = ctx.author_login or ctx.author_name or ctx.author_id
        reply: str | None = None
        async with self._lock:
            session = self._sessions.get(ctx.channel_id)
            if session is None:
                # While live, idle !guess calls stay silent: only an active
                # game should make the bot speak.
                if not live:
                    reply = NO_GAME
            elif is_word:
                # A whole word wins outright; a wrong one costs one strike.
                if guess == session.word:
                    self._sessions.pop(ctx.channel_id, None)
                    self._cancel_timer(session)
                    reply = (
                        f"{mention(name)} guessed the whole word! "
                        f"It was {session.word}."
                    )
                else:
                    session.wrong.append(guess)
                    if len(session.wrong) >= self.config.max_wrong:
                        self._sessions.pop(ctx.channel_id, None)
                        self._cancel_timer(session)
                        reply = f"Out of guesses! The word was {session.word}."
                    else:
                        self._schedule_timer(ctx.channel_id, session)
                        reply = (
                            f"{mention(name)} guessed {guess} - wrong! "
                            f"{self._board(session)}"
                        )
            elif guess in session.guessed:
                self._schedule_timer(ctx.channel_id, session)
                reply = (
                    f"{mention(name)} already guessed {guess}. "
                    f"{self._board(session)}"
                )
            else:
                session.guessed.add(guess)
                if guess not in session.word:
                    session.wrong.append(guess)
                if all(char in session.guessed for char in session.word):
                    self._sessions.pop(ctx.channel_id, None)
                    self._cancel_timer(session)
                    reply = (
                        f"{mention(name)} solved it! "
                        f"The word was {session.word}."
                    )
                elif len(session.wrong) >= self.config.max_wrong:
                    self._sessions.pop(ctx.channel_id, None)
                    self._cancel_timer(session)
                    reply = f"Out of guesses! The word was {session.word}."
                else:
                    self._schedule_timer(ctx.channel_id, session)
                    outcome = "correct" if guess in session.word else "wrong"
                    reply = (
                        f"{mention(name)} guessed {guess} - {outcome}! "
                        f"{self._board(session)}"
                    )
        if reply is not None:
            await ctx.reply(reply)

    async def _status(self, ctx: CommandContext) -> None:
        if not ctx.channel_id:
            return
        session = self._sessions.get(ctx.channel_id)
        if session is None:
            await ctx.reply(NO_GAME)
            return
        await ctx.reply(
            f"Hangman: {self._board(session)} "
            f"| Started by {mention(session.starter)}"
        )

    async def _cancel(self, ctx: CommandContext) -> None:
        if not ctx.channel_id:
            return
        reply: str
        async with self._lock:
            session = self._sessions.get(ctx.channel_id)
            if session is None:
                reply = NO_GAME
            else:
                name = ctx.author_login or ctx.author_name or ctx.author_id
                permissions = self.context.services.permissions
                allowed = name.casefold() == session.starter.casefold() or (
                    permissions is not None and permissions.can_manage_channel(ctx)
                )
                if allowed:
                    self._sessions.pop(ctx.channel_id, None)
                    self._cancel_timer(session)
                    reply = f"Hangman cancelled. The word was {session.word}."
                else:
                    reply = ONLY_STARTER
        await ctx.reply(reply)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _board(self, session: HangmanSession) -> str:
        masked = " ".join(
            char if char in session.guessed else "_" for char in session.word
        )
        # Whole-word guesses can be long; keep the board within chat limits.
        wrong = ", ".join(
            entry if len(entry) <= 12 else entry[:9] + "..."
            for entry in session.wrong
        ) or "none"
        return (
            f"{masked} | Wrong: {wrong} "
            f"({len(session.wrong)}/{self.config.max_wrong})"
        )

    def _schedule_timer(self, channel_id: str, session: HangmanSession) -> None:
        self._cancel_timer(session)
        session.timer = asyncio.create_task(
            self._expire(channel_id, session),
            name=f"hangman-timeout:{channel_id}",
        )

    @staticmethod
    def _cancel_timer(session: HangmanSession) -> None:
        timer = session.timer
        if timer is not None and not timer.done():
            timer.cancel()
        session.timer = None

    async def _expire(self, channel_id: str, session: HangmanSession) -> None:
        try:
            await asyncio.sleep(self.config.inactivity_seconds)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if self._sessions.get(channel_id) is not session:
                return
            self._sessions.pop(channel_id, None)
            session.timer = None
        responder = session.responder
        if responder is None:
            return
        try:
            await responder(
                f"Hangman timed out. The word was {session.word}."
            )
        except Exception:
            self.log.warning(
                "Failed to post hangman timeout in channel %s", channel_id
            )
