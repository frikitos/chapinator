"""The Chap bot: a Discord bot that follows you into voice channels and says the phrase.

This is the driver-free way into Discord. The bot is a separate participant that you
create once in Discord's Developer Portal; it is not your account, and Chapinator never
asks for your own password or account token. It only needs Connect + Speak, joins
deafened (it cannot hear the call), and uses Discord's required end-to-end voice
encryption (DAVE) through discord.py + davey.

Limits: bots can join server voice channels, not DMs or group calls.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger("chapinator.bot")

API = "https://discord.com/api/v10"
PORTAL_URL = "https://discord.com/developers/applications"
# View Channel (1024) + Connect (1<<20) + Speak (1<<21)
INVITE_PERMISSIONS = 1024 | (1 << 20) | (1 << 21)
USER_AGENT = "DiscordBot (https://github.com/, 1.2) ISupposeChapinator"

Status = Callable[[str, str], None]   # (state, human text); state: off|connecting|online|in_call|error


@dataclass
class BotIdentity:
    app_id: str
    name: str
    public: bool


def invite_url(app_id: str) -> str:
    return (f"https://discord.com/oauth2/authorize?client_id={app_id}"
            f"&scope=bot&permissions={INVITE_PERMISSIONS}")


def looks_like_token(token: str) -> bool:
    t = token.strip()
    return len(t) >= 50 and t.count(".") == 2 and " " not in t


def check_token(token: str, timeout: float = 10.0) -> BotIdentity:
    """Ask Discord who this bot is. Raises ValueError with a friendly message on failure."""
    token = token.strip()
    if not looks_like_token(token):
        raise ValueError("That doesn't look like a bot token. In the Developer Portal open your app, "
                         "go to Bot, click 'Reset Token' and copy the long code it shows.")
    req = urllib.request.Request(f"{API}/oauth2/applications/@me",
                                 headers={"Authorization": f"Bot {token}", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise ValueError("Discord rejected that token. Click 'Reset Token' in the Developer Portal "
                             "and paste the new one.") from None
        raise ValueError(f"Discord answered with an error ({exc.code}). Try again in a minute.") from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise ValueError(f"Could not reach Discord ({exc}). Check your internet connection.") from None
    return BotIdentity(str(data.get("id", "")), str(data.get("name", "Chap bot")), bool(data.get("bot_public")))


class ChapBot:
    """Runs discord.py on its own asyncio thread. All public methods are thread-safe."""

    def __init__(self, on_status: Status) -> None:
        self._on_status = on_status
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._client = None
        self._owner_id: int | None = None
        self._follow_lock: asyncio.Lock | None = None
        self._token = ""
        self.state = "off"
        self.text = "Chap bot is off"
        self.channel_name = ""

    # ------------------------------------------------------------ lifecycle
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, token: str) -> None:
        token = token.strip()
        if self.running and token == self._token:
            return
        self.stop()
        self._token = token
        self._set("connecting", "Chap bot is connecting to Discord...")
        self._thread = threading.Thread(target=self._run, name="chap-bot", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        loop, client, thread = self._loop, self._client, self._thread
        if loop is not None and client is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(client.close(), loop).result(timeout=6)
            except Exception as exc:  # already closing / loop gone
                log.debug("Bot close: %s", exc)
        if thread is not None:
            thread.join(timeout=6)
        self._thread = self._loop = self._client = None
        self.channel_name = ""
        self._set("off", "Chap bot is off")

    def _set(self, state: str, text: str) -> None:
        self.state, self.text = state, text
        try:
            self._on_status(state, text)
        except Exception:
            pass

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._main())
        except Exception as exc:
            log.exception("Chap bot crashed")
            self._set("error", f"Chap bot stopped: {exc}")
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()

    async def _main(self) -> None:
        import discord

        intents = discord.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        client = discord.Client(intents=intents)
        self._client = client
        self._follow_lock = asyncio.Lock()

        @client.event
        async def on_ready() -> None:
            info = await client.application_info()
            owner = info.team.owner if info.team and info.team.owner else info.owner
            self._owner_id = owner.id if owner else None
            log.info("Chap bot online as %s in %d server(s)", client.user, len(client.guilds))
            if not client.guilds:
                self._set("online", "Chap bot is online but not in any server yet: click 'Invite bot'.")
            await self._follow()

        @client.event
        async def on_voice_state_update(member, before, after) -> None:
            if member.id == self._owner_id:
                await self._follow()
            elif client.user and member.id == client.user.id and after.channel is None:
                self.channel_name = ""
                await self._follow()          # kicked or disconnected: rejoin if you are still there

        @client.event
        async def on_guild_join(guild) -> None:
            await self._follow()

        try:
            await client.start(self._token, reconnect=True)
        except discord.LoginFailure:
            self._set("error", "Discord rejected the bot token. Paste a fresh one from the Developer Portal.")
        except discord.PrivilegedIntentsRequired:
            self._set("error", "Discord refused the bot's permissions. Recreate the bot and try again.")
        except Exception as exc:
            if self.state != "off":
                self._set("error", f"Chap bot disconnected: {exc}")
        finally:
            if not client.is_closed():
                await client.close()

    def _owner_channel(self):
        client = self._client
        if client is None or self._owner_id is None:
            return None
        for guild in client.guilds:
            for channel in guild.voice_channels:
                if self._owner_id in channel.voice_states:
                    return channel
        return None

    async def _follow(self) -> None:
        """Join, move to or leave the voice channel you are in."""
        import discord

        client = self._client
        if client is None or self._follow_lock is None:
            return
        async with self._follow_lock:
            target = self._owner_channel()
            current = client.voice_clients[0] if client.voice_clients else None
            if target is None:
                if current is not None:
                    await current.disconnect(force=True)
                self.channel_name = ""
                if client.guilds:
                    self._set("online", "Chap bot is online. It joins as soon as you join a voice channel "
                                        "in a server it's in.")
                return
            if current is not None and current.is_connected() and current.channel.id == target.id:
                return
            try:
                if current is not None and current.guild.id == target.guild.id and current.is_connected():
                    await current.move_to(target)
                else:
                    if current is not None:
                        await current.disconnect(force=True)
                    await target.connect(self_deaf=True, timeout=20, reconnect=True)
                self.channel_name = f"{target.guild.name} > {target.name}"
                self._set("in_call", f"Chap bot is in {self.channel_name}")
            except discord.Forbidden:
                self._set("error", f"Chap bot isn't allowed into {target.name}: give it Connect and Speak.")
            except (asyncio.TimeoutError, discord.ClientException, discord.ConnectionClosed, RuntimeError) as exc:
                self._set("error", f"Chap bot couldn't join {target.name}: {exc}")

    # ------------------------------------------------------------- playback
    def play(self, pcm_48k_stereo: bytes) -> tuple[bool, str]:
        """Play 48 kHz 16-bit stereo PCM. Never queues: refuses while already speaking."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return False, "Chap bot is not running (add its token on the Discord tab)"
        fut = asyncio.run_coroutine_threadsafe(self._play(pcm_48k_stereo), loop)
        try:
            return fut.result(timeout=2.0)
        except Exception as exc:
            return False, f"Chap bot could not play: {exc}"

    async def _play(self, pcm: bytes) -> tuple[bool, str]:
        import discord

        client = self._client
        vc = client.voice_clients[0] if client and client.voice_clients else None
        if vc is None or not vc.is_connected():
            return False, "Chap bot isn't in your voice channel yet"
        if vc.is_playing():
            return False, "already playing"
        vc.play(discord.PCMAudio(io.BytesIO(pcm)), application="audio", bitrate=96, fec=True)
        return True, f"playing through the Chap bot in {self.channel_name}"
