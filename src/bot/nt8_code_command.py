"""``/nt8code <code>`` on the Claude decision bot: relay a NinjaTrader sign-in code to the laptop (NT8-LAPTOP-SCRIPTS).

The operator, 2026-11-30 (row NT8-UNATTENDED-EXECUTION): *"we'll also need to create a function for me to give it
authenticator code either through the UI or through Telegram and pass it to the script, so the script can enter it
on the laptop even when I'm not in front of it."*

Flow: the laptop's login script sees a code prompt -> reports ``live_state=needs_code`` -> the VM alerts the operator
(``routers/nt8_bridge.py``) -> the operator sends ``/nt8code 123456`` here -> this handler writes the code to the
bridge store (``BridgeStore.put_code``: 3-minute TTL, single use) -> the login script collects it with
``GET /api/bot/nt8/code`` and types it. The SPA entry field is row NT8-2FA-CODE-RELAY.

Registered on BOTH operator bots (NT8-2FA-CODE-RELAY, 2026-12-04): the Claude decision bot and the System (trader)
bot, because the needs_code alert goes out on SYSTEM and a /nt8code sent to the bot that carried the alert was
silently dropped when only the Claude bot had the handler. Both write the same bridge store.

Rules: the auth predicate is the bot's own (``claude_decision_bot._is_authorised``, passed in, never re-derived);
the code is NEVER logged or echoed; the operator's message carrying it is deleted from the chat (best effort) so it
does not sit in history. Its own module (not ``operator_commands``) so the MI-92 trader-bot exclusion and that
module's registration contract stay untouched.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

logger = logging.getLogger(__name__)

NT8_CODE_COMMAND = ("nt8code", "Send a NinjaTrader sign-in code to the laptop")

_USAGE = "Usage: /nt8code <code>  (the code NinjaTrader is asking for; held 3 minutes, used once)"


def _put(code: str) -> dict:
    from src.units.accounts.nt8.bridge_store import CODE_TTL_S, BridgeStore

    st = BridgeStore()
    st.put_code(code, "*")
    with st._conn() as c:  # read-only peek at which hosts are asking right now
        asking = [r["host"] for r in c.execute("SELECT host FROM nt8_host_state WHERE live_state='needs_code'")]
    return {"ttl_s": CODE_TTL_S, "asking": asking}


def build_nt8code_handler(is_authorised: Callable[[Update], bool]) -> Callable[..., Any]:
    async def cmd_nt8code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not is_authorised(update):
            chat = update.effective_chat
            logger.warning("nt8_code_command: REFUSED /nt8code from unauthorised chat_id=%s",
                           getattr(chat, "id", "(none)"))
            if update.message is not None:
                await update.message.reply_text("⛔ Unauthorised.")
            return
        args = list(getattr(context, "args", None) or [])
        code = (args[0] if len(args) == 1 else "").strip()
        from src.units.accounts.nt8.bridge_store import BridgeStore

        if not BridgeStore.valid_code(code):
            # The refused text may still hold a real code with extra words around it: delete it too (best
            # effort), and never echo any of it back.
            try:
                await update.message.delete()
            except Exception:  # noqa: BLE001  # allow-silent: a bot may lack delete rights in a chat
                pass
            await update.effective_chat.send_message(_USAGE)
            return
        try:
            out = await asyncio.to_thread(_put, code)
        except Exception as exc:  # noqa: BLE001  # allow-silent: logged (without the code) and answered in chat
            logger.error("nt8_code_command: could not store the code: %s", type(exc).__name__)
            await update.message.reply_text(f"Could not store the code ({type(exc).__name__}). Try again.")
            return
        finally:
            code = ""  # drop our reference to the secret
        try:
            await update.message.delete()  # the code must not sit in chat history
            deleted = True
        except Exception:  # noqa: BLE001  # allow-silent: a bot may lack delete rights in a chat; said in the reply
            deleted = False
        asking = out["asking"]
        state = (f"laptop {', '.join(asking)} is asking now and will type it within seconds" if asking
                 else "no laptop is asking for a code right now; it is held in case one does")
        logger.info("nt8_code_command: a sign-in code was relayed (asking hosts: %d)", len(asking))
        await update.effective_chat.send_message(
            f"NT8 sign-in code held for {out['ttl_s'] // 60} minutes, single use: {state}."
            + ("" if deleted else " (Could not delete your message; delete it yourself.)"))

    return cmd_nt8code


def install_nt8code_command(application: Application, *, is_authorised: Callable[[Update], bool]) -> None:
    application.add_handler(CommandHandler(NT8_CODE_COMMAND[0], build_nt8code_handler(is_authorised)))
    logger.info("nt8_code_command: registered /%s", NT8_CODE_COMMAND[0])


__all__ = ["NT8_CODE_COMMAND", "build_nt8code_handler", "install_nt8code_command"]
