"""In-memory, per-channel stream status.

Stream state is polled from Helix and hydrated on startup and after EventSub
reconnects instead of using cost-bearing stream EventSub subscriptions. A
channel with no known state is treated as offline so a failed lookup never
locks users out of the bot.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any

log = logging.getLogger(__name__)


class LiveStatusService:
    def __init__(self) -> None:
        self._live: dict[str, bool] = {}
        self._hydrate_lock = asyncio.Lock()

    def is_live(self, channel_id: str) -> bool:
        return bool(self._live.get(channel_id, False))

    def set_live(self, channel_id: str, live: bool) -> None:
        value = bool(live)
        changed = self._live.get(channel_id) != value
        self._live[channel_id] = value
        if changed:
            log.info(
                "Channel %s is now %s",
                channel_id,
                "live" if value else "offline",
            )

    async def hydrate(self, http: Any, channel_ids: Sequence[str]) -> None:
        """Fetch current stream state once; fail open on any error."""
        if not channel_ids:
            return
        async with self._hydrate_lock:
            try:
                live_ids: set[str] = set()
                async for stream in http.get_streams(user_ids=list(channel_ids)):
                    user = getattr(stream, "user", None)
                    streamer_id = str(getattr(user, "id", "") or "")
                    if streamer_id:
                        live_ids.add(streamer_id)
                first_hydration = not self._live
                changed: list[tuple[str, bool]] = []
                for channel_id in channel_ids:
                    live = channel_id in live_ids
                    previous = self._live.get(channel_id)
                    if previous is not None and previous != live:
                        changed.append((channel_id, live))
                    self._live[channel_id] = live
                if first_hydration:
                    log.info(
                        "Hydrated live status for %s channel(s): %s live",
                        len(channel_ids),
                        len(live_ids),
                    )
                else:
                    for channel_id, live in changed:
                        log.info(
                            "Channel %s is now %s",
                            channel_id,
                            "live" if live else "offline",
                        )
                    log.debug(
                        "Hydrated live status for %s channel(s): %s live",
                        len(channel_ids),
                        len(live_ids),
                    )
            except Exception:
                log.exception(
                    "Could not hydrate stream status; treating channels as offline"
                )
