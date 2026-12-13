"""Admin-only echo: ``!echo <message>`` makes the bot say a line in chat.

The echoed text is sent as a normal, non-threaded chat message through
``ctx.reply``, so the shared send queue, blocklist, rate limiting and the
per-channel output gate all apply exactly as they do to other bot output.
Bot admins (``BOT_ADMIN_USER_IDS``) are the only users allowed to use it;
everyone else is ignored silently.
"""

from __future__ import annotations

from bot.core.event_router import CommandContext
from bot.modules.base import Module

USAGE = "Usage: !echo <message>"


class EchoModule(Module):
    name = "echo"

    async def setup(self) -> None:
        self.subscribe(self.context.router.on_command("echo", self.on_echo))

    async def on_echo(self, ctx: CommandContext) -> None:
        permissions = self.context.services.permissions
        if permissions is None or not permissions.is_admin_context(ctx):
            # Stay quiet for unauthorized users; don't advertise the command.
            self.log.info(
                "Ignoring !echo from unauthorized user %s in channel %s",
                ctx.author_login or ctx.author_name or ctx.author_id,
                ctx.channel_id,
            )
            return

        text = " ".join(ctx.args)
        if not text:
            await ctx.reply(USAGE)
            return

        # Plain reply (not a threaded one) so the text is a normal line in
        # chat. Everything else about the send stays on the shared path.
        await ctx.reply(text)
