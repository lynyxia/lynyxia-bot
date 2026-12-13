"""Tests for the admin-only echo module."""

from __future__ import annotations

import logging

from bot.core.event_router import CommandContext, EventRouter
from bot.core.permissions import PermissionService
from bot.modules.echo.module import USAGE, EchoModule
from bot.services import Services


def make_module(settings, *, permissions=None) -> EchoModule:
    context = type(
        "Context",
        (),
        {
            "settings": settings,
            "config": {},
            "router": EventRouter(),
            "services": Services(permissions=permissions),
            "log": logging.getLogger("test.echo"),
        },
    )()
    return EchoModule(context)


def make_ctx(
    content: str, *, author_id: str = "42"
) -> tuple[CommandContext, list[str], list[str]]:
    plain: list[str] = []
    threaded: list[str] = []

    async def reply(text: str) -> None:
        plain.append(text)

    async def reply_threaded(text: str) -> None:
        threaded.append(text)

    parts = content[1:].split()
    ctx = CommandContext(
        command=parts[0].lower() if parts else "",
        args=parts[1:],
        author_id=author_id,
        author_name="admin" if author_id == "42" else "viewer",
        author_login="admin" if author_id == "42" else "viewer",
        channel_id="7",
        channel_name="channel",
        content=content,
        reply=reply,
        reply_threaded=reply_threaded,
    )
    return ctx, plain, threaded


async def test_admin_echo_sends_plain_message(settings) -> None:
    module = make_module(settings, permissions=PermissionService(["42"]))
    ctx, plain, threaded = make_ctx("!echo !vanish")

    await module.setup()
    await module.on_echo(ctx)

    assert plain == ["!vanish"]
    assert threaded == []
    await module.stop()


async def test_admin_echo_joins_multiple_words(settings) -> None:
    module = make_module(settings, permissions=PermissionService(["42"]))
    ctx, plain, _threaded = make_ctx("!echo hello world")

    await module.setup()
    await module.on_echo(ctx)

    assert plain == ["hello world"]


async def test_non_admin_is_ignored_silently(settings) -> None:
    module = make_module(settings, permissions=PermissionService(["42"]))
    ctx, plain, threaded = make_ctx("!echo !vanish", author_id="99")

    await module.setup()
    await module.on_echo(ctx)

    assert plain == []
    assert threaded == []


async def test_missing_permission_service_fails_closed(settings) -> None:
    module = make_module(settings, permissions=None)
    ctx, plain, _threaded = make_ctx("!echo !vanish")

    await module.setup()
    await module.on_echo(ctx)

    assert plain == []


async def test_bare_echo_shows_usage(settings) -> None:
    module = make_module(settings, permissions=PermissionService(["42"]))
    ctx, plain, _threaded = make_ctx("!echo")

    await module.setup()
    await module.on_echo(ctx)

    assert plain == [USAGE]


async def test_setup_registers_command_and_stop_unregisters_it(settings) -> None:
    module = make_module(settings, permissions=PermissionService(["42"]))
    await module.setup()

    first, plain, _ = make_ctx("!echo hi")
    await module.context.router.dispatch_command(first)
    assert plain == ["hi"]

    await module.stop()
    second, after_stop, _ = make_ctx("!echo bye")
    await module.context.router.dispatch_command(second)
    assert after_stop == []
