"""Tests for the hangman module."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from bot.core.event_router import CommandContext, EventRouter
from bot.core.permissions import PermissionService
from bot.modules.base import ModuleContext
from bot.modules.hangman import HangmanModule
from bot.modules.hangman.config import HangmanConfig
from bot.modules.hangman.module import USAGE_GUESS
from bot.modules.hangman.words import load_words
from bot.services import Services
from bot.services.live_status import LiveStatusService


def make_module(
    settings,
    *,
    permissions=None,
    live_status=None,
    config: dict | None = None,
) -> HangmanModule:
    context = ModuleContext(
        settings=settings,
        config=config or {},
        router=EventRouter(),
        services=Services(permissions=permissions, live_status=live_status),
        log=logging.getLogger("test.hangman"),
    )
    return HangmanModule(context)


def make_ctx(
    command: str,
    args: list[str] | None = None,
    *,
    author_id: str = "42",
    author_name: str = "chatter",
    author_login: str = "chatter",
) -> tuple[CommandContext, list[str]]:
    replies: list[str] = []

    async def reply(text: str) -> None:
        replies.append(text)

    ctx = CommandContext(
        command=command,
        args=args or [],
        author_id=author_id,
        author_name=author_name,
        author_login=author_login,
        channel_id="7",
        channel_name="channel",
        content="!" + command,
        reply=reply,
    )
    return ctx, replies


def word_file(tmp_path: Path, content: str) -> str:
    path = tmp_path / "hangman.txt"
    path.write_text(content, encoding="utf-8")
    return str(path)


def module_with_words(settings, tmp_path: Path, words: str, **kwargs) -> HangmanModule:
    config = {"word_file": word_file(tmp_path, words), **kwargs.pop("config", {})}
    return make_module(settings, config=config, **kwargs)


async def start(settings, tmp_path: Path, words: str = "kappa", **kwargs):
    module = module_with_words(settings, tmp_path, words, **kwargs)
    await module.setup()
    ctx, replies = make_ctx("hangman")
    await module.on_hangman(ctx)
    return module, replies


async def guess(module: HangmanModule, letter: str, **kwargs):
    ctx, replies = make_ctx("guess", [letter], **kwargs)
    await module.on_guess(ctx)
    return replies


def test_load_words_filters_comments_duplicates_and_invalid(settings, tmp_path) -> None:
    path = word_file(
        tmp_path,
        "\n# a comment\n  kappa  \nKAPPA\nnot-a-word\ntwo words\ncafé\n",
    )
    words = load_words(HangmanConfig(word_file=path))
    assert words == ["KAPPA", "CAFÉ"]


def test_load_words_missing_file_is_empty(tmp_path) -> None:
    assert load_words(HangmanConfig(word_file=str(tmp_path / "missing.txt"))) == []


async def test_start_shows_masked_board(settings, tmp_path) -> None:
    module, replies = await start(settings, tmp_path)
    assert len(replies) == 1
    assert "@chatter has started a game of Hangman!" in replies[0]
    assert "The word is: _ _ _ _ _ | Wrong: none (0/6)" in replies[0]
    assert module._sessions["7"].word == "KAPPA"
    await module.stop()


async def test_second_start_is_rejected(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)
    ctx, replies = make_ctx("hangman")
    await module.on_hangman(ctx)
    assert "already running" in replies[0]
    await module.stop()


async def test_correct_guesses_reveal_and_name_winner(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)
    assert "K _ _ _ _" in (await guess(module, "k"))[0]
    assert "K A _ _ A" in (await guess(module, "a"))[0]
    final = (await guess(module, "p"))[0]
    assert "solved it" in final
    assert "KAPPA" in final
    assert "@chatter" in final
    assert "7" not in module._sessions
    await module.stop()


async def test_six_wrong_guesses_reveal_word(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)
    for letter in "bcdef":
        assert "wrong" in (await guess(module, letter))[0]
    final = (await guess(module, "g"))[0]
    assert "Out of guesses! The word was KAPPA." == final
    assert "7" not in module._sessions
    await module.stop()


async def test_duplicate_guess_does_not_cost_a_strike(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)
    await guess(module, "b")
    reply = (await guess(module, "b"))[0]
    assert "already guessed B" in reply
    assert "Wrong: B (1/6)" in reply
    assert len(module._sessions["7"].wrong) == 1
    await module.stop()


async def test_invalid_guess_and_guess_without_game(settings, tmp_path) -> None:
    module = module_with_words(settings, tmp_path, "kappa")
    assert (await guess(module, "a-b"))[0] == USAGE_GUESS
    assert (await guess(module, "1"))[0] == USAGE_GUESS
    assert "No hangman game" in (await guess(module, "e"))[0]


async def test_status_and_cancel(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)
    status_ctx, status = make_ctx("hangman", ["status"])
    await module.on_hangman(status_ctx)
    assert "Hangman:" in status[0]
    assert "Started by @chatter" in status[0]

    other, blocked = make_ctx(
        "hangman", ["cancel"], author_id="99", author_name="viewer", author_login="viewer"
    )
    await module.on_hangman(other)
    assert blocked[0] == "Only the person who started this game can cancel it."
    assert "7" in module._sessions

    cancel_ctx, cancelled = make_ctx("hangman", ["cancel"])
    await module.on_hangman(cancel_ctx)
    assert cancelled[0] == "Hangman cancelled. The word was KAPPA."
    assert "7" not in module._sessions
    await module.stop()


async def test_admin_can_cancel_another_users_game(settings, tmp_path) -> None:
    module = module_with_words(
        settings, tmp_path, "kappa", permissions=PermissionService(["99"])
    )
    await module.setup()
    ctx, _ = make_ctx("hangman")
    await module.on_hangman(ctx)
    admin, replies = make_ctx(
        "hangman", ["cancel"], author_id="99", author_name="admin", author_login="admin"
    )
    await module.on_hangman(admin)
    assert "cancelled" in replies[0]
    await module.stop()


async def test_timeout_reveals_word(settings, tmp_path) -> None:
    module, _ = await start(
        settings, tmp_path, config={"inactivity_seconds": 0.05}
    )
    await asyncio.sleep(0.03)
    await guess(module, "b")  # resets the timer
    await asyncio.sleep(0.03)
    assert "7" in module._sessions
    await asyncio.sleep(0.1)
    assert "7" not in module._sessions
    await module.stop()


async def test_stop_cancels_timer(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)
    timer = module._sessions["7"].timer
    await module.stop()
    await asyncio.sleep(0)  # let the cancellation settle
    assert timer is not None and timer.cancelled()
    assert module._sessions == {}


async def test_setup_registers_both_commands(settings, tmp_path) -> None:
    module = module_with_words(settings, tmp_path, "kappa")
    await module.setup()
    ctx, replies = make_ctx("hangman")
    await module.context.router.dispatch_command(ctx)
    assert "_ _ _ _ _" in replies[0]
    guess_ctx, guess_replies = make_ctx("guess", ["k"])
    await module.context.router.dispatch_command(guess_ctx)
    assert "K _ _ _ _" in guess_replies[0]
    await module.stop()


async def test_recent_words_are_not_repeated(settings, tmp_path) -> None:
    module, first = await start(
        settings, tmp_path, "kappa\nplanet", config={"recent_words": 1}
    )
    first_word = module._sessions["7"].word
    cancel_ctx, _ = make_ctx("hangman", ["cancel"])
    await module.on_hangman(cancel_ctx)
    second_ctx, _ = make_ctx("hangman")
    await module.on_hangman(second_ctx)
    assert module._sessions["7"].word != first_word
    assert first
    await module.stop()


async def test_guess_is_silent_while_live_without_a_game(settings, tmp_path) -> None:
    live = LiveStatusService()
    live.set_live("7", True)
    module = module_with_words(settings, tmp_path, "kappa", live_status=live)
    await module.setup()

    assert await guess(module, "e") == []
    assert await guess(module, "ab") == []
    await module.stop()


async def test_guess_replies_while_live_only_with_an_active_game(
    settings, tmp_path
) -> None:
    live = LiveStatusService()
    live.set_live("7", True)
    module, _ = await start(settings, tmp_path, live_status=live)

    assert await guess(module, "a-b") == []  # malformed guesses stay quiet too
    replies = await guess(module, "k")
    assert len(replies) == 1
    assert "K _ _ _ _" in replies[0]
    await module.stop()


async def test_guess_after_game_ends_goes_silent_again(settings, tmp_path) -> None:
    live = LiveStatusService()
    live.set_live("7", True)
    module, _ = await start(settings, tmp_path, live_status=live)
    cancel_ctx, _ = make_ctx("hangman", ["cancel"])
    await module.on_hangman(cancel_ctx)

    assert await guess(module, "e") == []
    await module.stop()


async def test_whole_word_guess_wins_case_insensitively(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)

    replies = await guess(module, "kappa")

    assert "guessed the whole word" in replies[0]
    assert "It was KAPPA." in replies[0]
    assert "@chatter" in replies[0]
    assert "7" not in module._sessions
    await module.stop()


async def test_wrong_whole_word_costs_one_strike(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)

    replies = await guess(module, "planet")

    assert "guessed PLANET - wrong!" in replies[0]
    assert "Wrong: PLANET (1/6)" in replies[0]
    assert module._sessions["7"].wrong == ["PLANET"]
    assert module._sessions["7"].guessed == set()
    await module.stop()


async def test_whole_word_guess_replies_while_live(settings, tmp_path) -> None:
    live = LiveStatusService()
    live.set_live("7", True)
    module, _ = await start(settings, tmp_path, live_status=live)

    replies = await guess(module, "KAPPA")

    assert len(replies) == 1
    assert "guessed the whole word" in replies[0]
    await module.stop()


async def test_overlong_guess_is_rejected(settings, tmp_path) -> None:
    module = module_with_words(settings, tmp_path, "kappa")

    assert (await guess(module, "a" * 65))[0] == USAGE_GUESS


async def test_board_truncates_long_wrong_guess(settings, tmp_path) -> None:
    module, _ = await start(settings, tmp_path)

    replies = await guess(module, "ABCDEFGHIJKLMNO")

    assert "ABCDEFGHI..." in replies[0]
    await module.stop()
