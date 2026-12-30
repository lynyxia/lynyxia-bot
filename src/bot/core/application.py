"""Application composition root.

Wires configuration, services, the event router, the module manager and the
Twitch client together and owns their lifecycle.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

from bot.config import Settings
from bot.core.chat_send_queue import ChatSendQueue
from bot.core.event_router import EventRouter
from bot.core.module_manager import ModuleManager
from bot.core.permissions import PermissionService
from bot.database.repositories.channel_state import ChannelStateRepository
from bot.database.repositories.live_pass import LivePassRepository
from bot.services import Services
from bot.services.database import DatabaseService
from bot.services.live_gate import LiveGate
from bot.services.live_status import LiveStatusService
from bot.services.output_gate import ChannelOutputGate
from bot.services.twitch import TwitchService
from bot.utils.logging import configure_logging

log = logging.getLogger(__name__)

BotFactory = Callable[[], Any]


class Application:
    def __init__(
        self,
        settings: Settings,
        *,
        bot: Any | None = None,
        database: Any | None = None,
    ) -> None:
        configure_logging(settings.logging.level)
        self.settings = settings
        self.database = database if database is not None else DatabaseService(settings.database)
        self.chat_queue = ChatSendQueue(
            min_interval_seconds=settings.chat.min_interval_seconds,
            queue_maxsize=settings.chat.queue_maxsize,
            max_retries=settings.chat.max_retries,
            backoff_base_seconds=settings.chat.backoff_base_seconds,
            banned_phrases=settings.chat.banned_phrases,
            banned_phrase_replacement=settings.chat.banned_phrase_replacement,
        )
        self.twitch = TwitchService()
        self.permissions = PermissionService(settings.admin_user_ids)
        self.llm = self._create_llm_provider()
        self.output_gate = ChannelOutputGate(ChannelStateRepository(self.database))

        self.live_status = LiveStatusService()
        self.live_gate = LiveGate(
            LivePassRepository(self.database),
            self.permissions,
            enabled=settings.live.enabled,
            exempt_commands=settings.live.exempt_commands,
            status=self.live_status,
        )
        # The router consults the gate before dispatching any command. Messages
        # are dispatched to the "message" event separately and are always logged.
        self.router = EventRouter(command_gate=self.live_gate.is_allowed)

        self.services = Services(
            database=self.database,
            twitch=self.twitch,
            llm=self.llm,
            permissions=self.permissions,
            output_gate=self.output_gate,
            live_gate=self.live_gate,
            live_status=self.live_status,
        )
        self.modules = ModuleManager(settings, self.router, self.services)

        self._bot = bot
        self._bot_task: asyncio.Task[None] | None = None

    def _create_llm_provider(self) -> Any:
        if not self.settings.llm.endpoints:
            log.warning("No LLM endpoints configured; AI chat will be unavailable")
            return None
        from bot.services.llm_openai import OpenAILLMProvider

        return OpenAILLMProvider(self.settings.llm)

    def _create_bot(self) -> Any:
        # Imported lazily so unit tests don't need a TwitchIO event loop.
        from bot.core.bot import BotAdapter, BotClient
        from bot.database.repositories.channel_authorization import (
            ChannelAuthorizationRepository,
        )
        from bot.database.repositories.oauth_token import OAuthTokenRepository

        twitch = self.settings.twitch
        adapter = BotAdapter(
            host=twitch.oauth_bind_host,
            port=twitch.oauth_port,
            redirect_path="oauth/callback",
            oauth_path="oauth",
        )
        return BotClient(
            router=self.router,
            client_id=twitch.client_id,
            client_secret=twitch.client_secret.get_secret_value(),
            bot_id=twitch.bot_id,
            bot_login=twitch.bot_username,
            channel_ids=twitch.channel_id,
            channel_logins=twitch.channel,
            redirect_uri=twitch.oauth_redirect_uri,
            scopes=twitch.oauth_scopes,
            channel_scopes=twitch.channel_scopes,
            token_store=OAuthTokenRepository(self.database),
            channel_token_store=ChannelAuthorizationRepository(self.database),
            chat_sender=self.chat_queue,
            output_gate=self.output_gate,
            live_status=self.live_status,
            live_poll_interval_seconds=self.settings.live.poll_interval_seconds,
            adapter=adapter,
            prefix="!",
        )

    async def start(self) -> None:
        await self.database.connect()
        await self.modules.load()
        await self.modules.start_all()
        await self.chat_queue.start()

        if self._bot is None:
            self._bot = self._create_bot()
        elif hasattr(self._bot, "router"):
            self._bot.router = self.router

        self.twitch.bind(self._bot, self.chat_queue, self.output_gate)
        self._bot_task = asyncio.create_task(self._run_bot())
        log.info("Application started")

    async def _run_bot(self) -> None:
        start = getattr(self._bot, "start", None)
        if start is None:
            return
        try:
            # TwitchIO mints an app token from the client secret. The user
            # token is loaded from PostgreSQL via BotClient.load_tokens(),
            # and the adapter serves the one-time OAuth callback.
            result: Awaitable[None] | None = start(
                with_adapter=True,
                load_tokens=True,
                save_tokens=True,
            )
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Twitch client stopped unexpectedly")

    @property
    def bot_task(self) -> asyncio.Task[None] | None:
        return self._bot_task

    async def stop(self) -> None:
        close = getattr(self._bot, "close", None)
        if close is not None:
            result = close()
            if inspect.isawaitable(result):
                await result

        if self._bot_task is not None:
            self._bot_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._bot_task
            self._bot_task = None

        await self.modules.stop_all()
        await self.chat_queue.stop()
        await self.database.dispose()
        log.info("Application stopped")

    async def __aenter__(self) -> Application:
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.stop()
