"""Cloud/VM notification helpers — extracted from telegram_query_bot.py (PR-4).

Pure system-inspection helpers (systemd, /proc, disk) and the pending-pings
inbox drainer. No trade logic. Async only for _drain_pending_pings.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time

from src.utils.paths import repo_root as _repo_root
from src.utils.paths import runtime_logs_dir as _runtime_logs_dir

logger = logging.getLogger(__name__)

REPO_ROOT = _repo_root()

# ── Pending pings inbox ────────────────────────────────────────────────────
# Any process on the VM drops a JSON file here to ping the operator without
# re-implementing the Telegram client.
# Schema: {"priority": "normal|high|urgent|low", "body": "...", "parse_mode": "HTML"?}
#
# MUST resolve through the canonical `runtime_logs_dir()` (DATA_DIR-aware),
# NOT repo-root-relative: on the live VM DATA_DIR=/data/bot-data, so the
# canonical inbox is /data/bot-data/runtime_logs/pending_pings. Every
# producer (execution_diagnostics, liveness_watchdog, coordinator,
# send_ping) writes there; a repo-relative drainer reads a different,
# empty directory and silently never delivers. (Fixed 2026-05-25 — trade
# pings + send-ping smoke landed in the canonical dir while this drainer
# watched the repo dir.)

PENDING_PINGS_DIR = str(_runtime_logs_dir() / "pending_pings")
# Claude/operational-update inbox (send_ping.py target=claude). Folded into the
# trader bot's drain (2026-06-22) — the separate @claude_ict_comms_bot bridge
# (ict-claude-bridge.service) sat inactive on the Ampere VM (its
# TELEGRAM_CLAUDE_BOT_TOKEN never carried over the cutover), so claude pings
# were silently never delivered. Same file schema as PENDING_PINGS_DIR
# ({priority, body}), so the trader bot drains it with its own working token →
# @bict_trading_bot, where the operator already watches trade alerts.
PENDING_CLAUDE_PINGS_DIR = str(_runtime_logs_dir() / "pending_claude_pings")
PING_DRAIN_INTERVAL_S = 5

# BL-20260726-CLAUDE-PING-INBOX-SPLIT-BRAIN. When DATA_DIR is set (the live VM,
# /data/bot-data) the canonical inboxes above live under $DATA_DIR/runtime_logs.
# A ping *writer* that runs without DATA_DIR in its env (a mis-provisioned
# service, a bare off-cron script invocation) resolves runtime_logs_dir() to the
# REPO-relative <repo>/runtime_logs and drops its ping in the repo-relative twin
# of these dirs, where the canonical drainer never looks — silently stranding it
# (352 such files found in the 2026-07-26 full-system audit). After draining the
# canonical inbox the drainer now ALSO sweeps that repo-relative twin: a FRESH
# file is DELIVERED (a mis-routed live ping is never lost) and a STALE one is
# DISCARDED (the pre-migration backlog is cleaned, not replayed as days-old spam).
LEGACY_PING_STALE_AFTER_S = 2 * 60 * 60  # 2h — older than this = stranded straggler

# ── Claude-inbox failover grace (2026-09-01) ───────────────────────────────
# BL-20260901-CLAUDE-PING-TWO-DRAINERS-ONE-QUEUE.
#
# ⚠️ `pending_claude_pings` HAS TWO LIVE DRAINERS, NOT ONE. The comments in
# `scripts/install_systemd_units.sh` and `src/web/api/routers/diag.py` both said
# the bridge is "the SOLE consumer"; that stopped being true on 2026-06-22, when
# the fold-in below added a second one to this file. Field beats comment — both
# comments are corrected in the same change that added this block.
#
#   * `ict-claude-bridge.service`  — claude_bridge._drain_pending_claude_pings
#   * `ict-telegram-bot.service`   — the `_drain_claude_pings` job in
#                                    telegram_query_bot, which calls into here
#
# Both tick every 5s on the SAME directory, and each does read → send → unlink,
# so the file is still on disk for the whole duration of the Telegram POST.
# A tick of the other drainer landing inside that window reads the same file and
# delivers it a second time.
#
# MEASURED, live journals, 2026-09-01 (ict-bot-arm):
#   22:10:17.0  send-ping enqueues 436339508894-normal.json
#   22:10:19.93 bridge tick starts  ── reads the file
#   22:10:21    trader-bot tick     ── reads the SAME file, delivers via the
#                                      trader bot (its cached route is
#                                      `token_state=fallback`, logged 21:37:41Z)
#   22:10:23.21 bridge POST returns ── delivers via the dedicated bot, unlinks
# One enqueue, two deliveries — which is exactly what the operator saw.
# Every other bridge tick that day completed in ~1ms; this one took 3.28s.
#
# ⚠️ THE DUPLICATE IS THE VISIBLE HALF, AND IT IS THE LESS SERIOUS ONE. When the
# POST is fast the race still runs — it is just won outright, and WHICH of the
# two conversations the ping lands in is then decided by scheduler phase. An
# operator cannot learn where to look for a channel that is picked at random.
#
# THE FIX IS AN OWNER PLUS A DECLARED FAILOVER, NOT A DELETED DRAINER. The
# 2026-06-22 fold-in exists because the bridge was dead on the Ampere VM and
# these pings were silently NEVER DELIVERED for weeks; deleting this drainer
# would re-open exactly that outage. So the bridge OWNS the inbox and drains
# immediately, and this drainer only takes a file the bridge has demonstrably
# not taken — one older than the grace below. If the bridge is healthy that is
# never any file; if the bridge is down every file, ≤ grace seconds late.
#
# ⚠️ AN UNREADABLE MTIME DELIVERS, IT DOES NOT SKIP. The gate's failure
# direction is chosen against LOSS, not against duplication: a file whose age
# cannot be read would otherwise be skipped on every tick forever. A duplicate
# ping is annoying; a silently dropped one is what `src/runtime/notify.py`
# already records this system paying for (2026-06-23).
CLAUDE_PING_FAILOVER_GRACE_S_DEFAULT = 60.0


def claude_ping_failover_grace_s() -> float:
    """Seconds a file must sit in the canonical Claude inbox before THIS
    drainer (the failover) will deliver it.

    Read at call time so an env flip needs no redeploy. ``<= 0`` disables the
    gate and restores the pre-2026-09-01 both-drain-immediately behaviour
    byte-for-byte — the sanctioned rollback. An UNPARSEABLE value falls back to
    the default rather than to ``0``: a typo must not silently re-arm the
    double delivery (the `CANDLE_CACHE_TTL_FRACTION` discipline).
    """
    raw = (os.environ.get("CLAUDE_PING_FAILOVER_GRACE_S") or "").strip()
    if not raw:
        return CLAUDE_PING_FAILOVER_GRACE_S_DEFAULT
    try:
        return float(raw)
    except ValueError:
        logger.warning(
            "CLAUDE_PING_FAILOVER_GRACE_S=%r is not a number — using the "
            "default %.0fs", raw, CLAUDE_PING_FAILOVER_GRACE_S_DEFAULT,
        )
        return CLAUDE_PING_FAILOVER_GRACE_S_DEFAULT

_PRIORITY_ICONS = {
    "urgent": "🚨 URGENT",
    "high":   "🔔",
    "normal": "ℹ️",
    "low":    "·",
}


def _legacy_repo_ping_dir(pings_dir: str) -> str | None:
    """The repo-relative twin of a canonical (DATA_DIR) inbox — or ``None`` when
    the two are the same directory (DATA_DIR unset → nothing extra to sweep)."""
    legacy = os.path.join(REPO_ROOT, "runtime_logs", os.path.basename(pings_dir.rstrip("/")))
    try:
        if os.path.realpath(legacy) == os.path.realpath(pings_dir):
            return None
    except OSError:
        return None
    return legacy


async def _drain_one_ping_dir(context, chat_id: str, pings_dir: str,
                              discard_older_than_s: float | None = None,
                              bot=None,
                              deliver_only_older_than_s: float | None = None,
                              ) -> None:
    """Drain one inbox: send each ping, delete on success. Failures (Telegram
    4xx, malformed JSON) move the file aside with a ``.broken`` suffix so the
    drainer never loops on the same bad file.

    ``bot`` overrides which Telegram bot SENDS. It defaults to ``context.bot``
    (the trader bot) so every existing caller is byte-for-byte unchanged; the
    Claude inbox passes its own bot so operational pings land in a separate
    conversation instead of among trade alerts. The CHAT ID is deliberately
    NOT overridden here — in a DM ``chat.id`` IS the operator's user id and is
    identical for every bot, so the separation comes from the TOKEN
    (src/bot/telegram_routes.py records the operator correction that
    established this).

    ``discard_older_than_s`` is set only for the legacy repo-relative twin
    (BL-20260726): a file older than this is a stranded straggler — unlink it
    WITHOUT delivering (days-old status pings are noise), rather than replay it.

    ``deliver_only_older_than_s`` is the FAILOVER GRACE and is the OPPOSITE
    predicate — do not collapse the two. ``discard_older_than_s`` says *this is
    too old to deliver*; this one says *this is not yet old enough to be MINE*.
    It is set only for the canonical Claude inbox, whose OWNER is
    ``ict-claude-bridge.service``; a younger file is left untouched for the
    bridge to take. The two are never both set on the same directory: the
    canonical Claude inbox is contended and never discards, the legacy twin
    discards and is uncontended (the bridge does not sweep it, so gating it
    would add delay and buy nothing). See ``claude_ping_failover_grace_s``
    above, and BL-20260901-CLAUDE-PING-TWO-DRAINERS-ONE-QUEUE.
    """
    try:
        os.makedirs(pings_dir, exist_ok=True)
        names = sorted(
            n for n in os.listdir(pings_dir)
            if n.endswith(".json") and not n.endswith(".tmp")
        )
    except OSError:
        return

    if not names:
        return

    if not chat_id:
        logger.warning("ping inbox has %d file(s) but TELEGRAM_CHAT_ID is unset", len(names))
        return

    now = time.time()
    # TELEGRAM-BATCH-DIGEST: on the trader's OWN inbox only (never the contended Claude inbox, never the legacy twin) a batch of trade
    # pings inside the coalescing window is sent as ONE digest; urgent / non-trade pings are never held (src/runtime/ping_batch.py).
    if deliver_only_older_than_s is None and discard_older_than_s is None:
        names = await _coalesce_trade_pings(context, chat_id, pings_dir, names, bot, now)
    for name in names:
        path = os.path.join(pings_dir, name)

        # FAILOVER GRACE — leave a young file to its owner (the bridge).
        # ⚠️ SKIP, never unlink: this drainer declining a file is not a verdict
        # about the file, and the next tick must still find it.
        if deliver_only_older_than_s is not None and deliver_only_older_than_s > 0:
            try:
                age = now - os.path.getmtime(path)
            except OSError:
                # We could not read the age. Deliver — see the module note: the
                # fail direction is chosen against LOSS, not against duplication.
                age = None
            if age is not None and age < deliver_only_older_than_s:
                continue
            logger.warning(
                "ping inbox: FAILOVER delivering %s from %s — it sat %s past the "
                "%.0fs grace, so ict-claude-bridge did not drain it. The bridge "
                "may be down; this ping lands in the trader conversation "
                "(BL-20260901-CLAUDE-PING-TWO-DRAINERS-ONE-QUEUE).",
                name, pings_dir,
                "an unreadable age" if age is None else "%.0fs" % age,
                deliver_only_older_than_s,
            )

        # Legacy-twin cleanup: discard a stranded straggler without delivery.
        if discard_older_than_s is not None:
            try:
                age = now - os.path.getmtime(path)
            except OSError:
                age = 0.0
            if age > discard_older_than_s:
                try:
                    os.unlink(path)
                    logger.warning(
                        "ping inbox: discarded stale stranded ping %s (%.0fh old) "
                        "from the legacy inbox %s (BL-20260726)", name, age / 3600.0, pings_dir,
                    )
                except OSError:
                    pass
                continue

        try:
            with open(path, encoding="utf-8") as fh:
                payload = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("ping inbox: malformed file %s — %s", name, exc)
            try:
                os.rename(path, path + ".broken")
            except OSError:
                pass
            continue

        priority = str(payload.get("priority", "normal")).lower()
        body = str(payload.get("body", "")).strip()
        if not body:
            try:
                os.unlink(path)
            except OSError:
                pass
            continue

        if discard_older_than_s is not None:
            logger.warning(
                "ping inbox: delivering a MIS-ROUTED ping %s found in the legacy "
                "inbox %s — a writer resolved runtime_logs without DATA_DIR "
                "(BL-20260726)", name, pings_dir,
            )

        # Self-titled HTML pings (trade lifecycle events) carry their own
        # header and a parse_mode; plain pings get the priority icon prefix.
        parse_mode = payload.get("parse_mode") or None
        if parse_mode:
            text = body
        else:
            prefix = _PRIORITY_ICONS.get(priority, _PRIORITY_ICONS["normal"])
            text = f"{prefix} {body}"

        # TELEGRAM-CHANNELS (2026-10-11): a producer may stamp the CHANNEL its
        # ping belongs to (src/runtime/telegram_channels.py owns the table) —
        # trade lifecycle pings carry ``channel: trades``. When that channel's
        # route is its own bot, deliver there; on ANY failure fall through to
        # this drainer's own bot (SYSTEM), so the move can never lose a ping.
        if await _deliver_via_channel(payload, text, parse_mode, name):
            try:
                os.unlink(path)
            except OSError:
                pass
            continue

        # DRAINER-POLICY (2026-12-04, operator: "I just don't want to keep getting alerts about valid expected behavior ...
        # especially for paper testing accounts"): a ping with no channel is delivered on THIS bot below, which used to bypass
        # config/telegram_policy.yaml and the alert ledger entirely (the "No account could size this signal" push, once a
        # minute, was invisible to both; MEASURED: zero ledger rows). It now gets the same two decisions as
        # notify.send_telegram_direct, and a row in the ledger either way.
        # Only the trader's OWN inbox: the Claude/bridge inbox and the legacy twin carry the manager's and the bridge's pings.
        own_inbox = deliver_only_older_than_s is None and discard_older_than_s is None
        gated = _policy_gate(payload, body, text, name) if own_inbox else text
        if gated is None:
            try:
                os.unlink(path)
            except OSError:
                pass
            continue
        text = gated

        # TELEGRAM-CHANNELS (2026-10-11): split an oversized body into <=4096
        # parts delivered in order (resume after a partial failure); a repeated
        # non-length 4xx -> .broken + ONE red flag on SYSTEM. Before this a
        # too-long ping failed here every 5 s forever ("Message is too long").
        from src.runtime import telegram_split

        sender = bot or context.bot

        async def _send(part: str) -> bool:
            await sender.send_message(chat_id=chat_id, text=part, parse_mode=parse_mode,
                                      disable_web_page_preview=True)
            return True

        outcome = await telegram_split.process_ping_async(
            path, payload, text, parse_mode, _send, where=f"ping inbox {pings_dir}")
        if outcome != "sent":
            continue

        _ledger_sent(payload, body)
        try:
            os.unlink(path)
        except OSError:
            pass


def _ping_kind(payload: dict, name: str) -> str | None:
    """The ping's own ``kind`` label, else None (an unlabelled ping is ``unclassified`` in the ledger)."""
    return str(payload.get("kind") or "") or None


def _policy_gate(payload: dict, body: str, text: str, name: str) -> str | None:
    """``None`` = RECORD, NOT PUSH (config/telegram_policy.yaml: ``ledger_only`` shape rules, then the paper-only-alert route;
    the ledger row is written here); else the text to send (a paper-only alert still firing after the manager's window is
    sent ONCE, flagged, as notify does). The paper route is STATEFUL, so it is asked exactly once. Fails open: any error
    returns the text unchanged (send)."""
    try:
        from src.runtime import telegram_policy as _tp

        kind = _ping_kind(payload, name)
        prio = str(payload.get("priority") or "") or None
        lo = _tp.ledger_only_reason(kind, text, "system")
        if lo:
            _tp.record_suppressed(kind or "unclassified", body, reason=lo, channel="system", priority=prio)
            return None
        route = _tp.paper_alert_route(kind, text, "system")
        if route == _tp.PAPER_ALERT_MANAGER:
            _tp.record_suppressed(kind or "unclassified", body, reason="paper_alert_to_manager", channel="system", priority="high")
            return None
        if route == _tp.PAPER_ALERT_ESCALATE:
            mins = float(((_tp.load_policy().get("paper_alerts") or {}).get("escalate_after_minutes")) or 120)
            return _tp.escalation_text(text, mins)
    except Exception as exc:  # noqa: BLE001  # allow-silent: a broken policy over-sends, never silences (same contract as notify)
        logger.warning("ping inbox: policy check failed for %s (%s) - sending", name, exc)
    return text


def _ledger_sent(payload: dict, body: str) -> None:
    """One ledger row for a ping this bot delivered (best-effort; never changes what was sent)."""
    try:
        from src.runtime import alerts_ledger

        alerts_ledger.append(str(payload.get("kind") or "unclassified"), "system", body,
                             priority=str(payload.get("priority") or "") or None, delivered="telegram_ok")
    except Exception as exc:  # noqa: BLE001  # allow-silent: the ledger is a best-effort side-write; the ping is already delivered
        logger.warning("ping inbox: delivered-ping ledger row not written: %s", exc)


def _ledger_batched(members: list, key: str, channel: str) -> None:
    """Ledger every ORIGINAL ping of a delivered digest as ``batched`` (best-effort), so each change stays visible and countable."""
    try:
        from src.runtime import alerts_ledger

        for m in members:
            p = m.get("payload") or {}
            alerts_ledger.append(str(p.get("kind") or "unclassified"), channel, str(p.get("body") or ""), priority=p.get("priority"),
                                 delivered="batched", extra={"batched_into": key, "digest_line": str(p.get("digest") or "")[:200]})
    except Exception as exc:  # noqa: BLE001  # allow-silent: the ledger is a best-effort side-write; the digest is already sent
        logger.warning("ping inbox: batched ledger rows not written (digest sent): %s", exc)


async def _coalesce_trade_pings(context, chat_id: str, pings_dir: str, names: list, bot, now: float) -> list:
    """Hold / batch the batchable trade pings of this tick; return the names the normal per-file loop still delivers.

    A batch is delivered through the same two routes a single ping uses (the TRADES channel bot, else this drainer's own bot); its member files
    are deleted ONLY after a confirmed send, so a failed digest loses nothing and is retried on the next tick. Never raises."""
    try:
        from src.runtime import ping_batch

        entries = []
        for name in names:
            path = os.path.join(pings_dir, name)
            try:
                with open(path, encoding="utf-8") as fh:
                    payload = json.load(fh)
                entries.append({"name": name, "payload": payload, "mtime": os.path.getmtime(path)})
            except (OSError, json.JSONDecodeError):
                entries.append({"name": name, "payload": None, "mtime": None})   # unreadable: the normal loop handles it (.broken)
        plan = ping_batch.plan(entries, now)
        by_name = {e["name"]: e for e in entries}
        for b in plan["batches"]:
            digest = b["payload"]
            parse_mode = digest.get("parse_mode") or None
            sent = await _deliver_via_channel(digest, digest["body"], parse_mode, b["key"])
            if not sent:
                from src.runtime import telegram_split

                sender = bot or context.bot
                try:
                    for part in telegram_split.split_message(digest["body"], parse_mode):
                        await sender.send_message(chat_id=chat_id, text=part, parse_mode=parse_mode, disable_web_page_preview=True)
                    sent = True
                except Exception as exc:  # noqa: BLE001  # allow-silent: the files stay and the digest is retried next tick
                    logger.warning("ping inbox: digest %s not sent (%s: %s) - %d ping file(s) kept for the next tick",
                                   b["key"], type(exc).__name__, str(exc)[:100], len(b["names"]))
            if not sent:
                continue
            members = [by_name[n] for n in b["names"]]
            for n in b["names"]:
                try:
                    os.unlink(os.path.join(pings_dir, n))
                except OSError:
                    pass
            _ledger_batched(members, b["key"], "trades")
        return list(plan["send_now"])
    except Exception as exc:  # noqa: BLE001  # allow-silent: a coalescer fault must never hold or lose a ping: fall back to the old behaviour
        logger.warning("ping inbox: coalescer failed (%s: %s) - delivering every ping as before", type(exc).__name__, str(exc)[:100])
        return list(names)


async def _deliver_via_channel(payload: dict, text: str, parse_mode, name: str) -> bool:
    """Deliver a ping stamped with a non-SYSTEM ``channel`` via that channel's
    own bot. Returns True only on a CONFIRMED send; False means "not mine to
    deliver here / failed" and the caller delivers it on its own bot instead.
    Never raises."""
    channel = str(payload.get("channel") or "").strip().lower()
    if channel not in ("trades", "manager"):
        return False
    try:
        import asyncio

        from src.runtime import telegram_channels as _tc
        from src.runtime.notify import send_telegram_direct

        kind = str(payload.get("kind") or "")
        if kind and not _tc.enabled(kind):
            logger.info("ping inbox: %s (kind %s) muted in settings — dropped", name, kind)
            return True  # deliberately not sent; the file is consumed
        route = _tc.channel_route(channel)
        if not (route.deliverable and route.isolated):
            return False  # the channel IS this bot today — deliver normally
        from src.runtime.telegram_split import split_message

        # Oversized bodies are split (TELEGRAM-CHANNELS 2026-10-11). Partial
        # delivery here falls through to the SYSTEM bot, which may repeat the
        # parts already sent — a duplicate, never a loss.
        for part in split_message(text, parse_mode):
            if not await asyncio.to_thread(
                    send_telegram_direct, part, parse_mode=parse_mode, mirror_to_fcm=False,
                    bot_token=route.token, chat_id=route.chat_id,
                    # TELEGRAM-BATCH-DIGEST side finding: these sends were ledgered kind 'unclassified'; the ping's own labels now ride along
                    kind=kind or None, channel=channel, priority=str(payload.get("priority") or "") or None):
                return False
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("ping inbox: %s channel send failed for %s (%s) — delivering "
                       "on the SYSTEM bot instead", channel, name, type(exc).__name__)
        return False


async def _drain_pending_pings(context, chat_id: str | None = None,
                                pings_dir: str | None = None,
                                bot=None,
                                deliver_only_older_than_s: float | None = None,
                                ) -> None:
    """JobQueue task — drain the canonical inbox, then (defense in depth) sweep
    the legacy repo-relative twin so a ping written by a process missing DATA_DIR
    is delivered rather than stranded, and the pre-migration backlog is discarded
    (BL-20260726-CLAUDE-PING-INBOX-SPLIT-BRAIN)."""
    pings_dir = pings_dir or PENDING_PINGS_DIR
    chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID") or ""
    await _drain_one_ping_dir(
        context, chat_id, pings_dir, bot=bot,
        deliver_only_older_than_s=deliver_only_older_than_s,
    )
    # ⚠️ The legacy twin is deliberately NOT grace-gated. It is UNCONTENDED —
    # the bridge resolves only the canonical (DATA_DIR) inbox and never looks
    # there — so a grace would delay a mis-routed ping to buy nothing.
    legacy = _legacy_repo_ping_dir(pings_dir)
    if legacy is not None:
        await _drain_one_ping_dir(
            context, chat_id, legacy,
            discard_older_than_s=LEGACY_PING_STALE_AFTER_S,
            bot=bot,
        )


# ── Shell / systemd helpers ────────────────────────────────────────────────

def run_shell_command(cmd: list) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    return ((result.stdout or "") + (result.stderr or "")).strip()


def get_service_status(service_name: str) -> str:
    try:
        return run_shell_command(["systemctl", "is-active", service_name]) or "unknown"
    except Exception as e:
        return f"error: {e}"


def _known_systemd_units(repo_root: str | None = None) -> set:
    """Return the set of systemd unit stems present in the repo's deploy/."""
    deploy_dir = os.path.join(repo_root or REPO_ROOT, "deploy")
    try:
        return {
            name[: -len(".service")]
            for name in os.listdir(deploy_dir)
            if name.endswith(".service")
        }
    except FileNotFoundError:
        return set()


def toggle_service(service_name: str, action: str,
                   repo_root: str | None = None) -> str:
    known = _known_systemd_units(repo_root)
    if known and service_name not in known:
        return (
            f"❌ Refusing to {action} `{service_name}`: no matching unit "
            f"file in deploy/. Known units: `{', '.join(sorted(known))}`. "
            "If this service should exist, add the unit file in a PR; "
            "otherwise fix the caller."
        )
    try:
        result = subprocess.run(
            ["sudo", "systemctl", action, service_name],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode == 0:
            new_status = get_service_status(service_name)
            return f"✅ `{service_name}` {action}ed. Status: `{new_status}`"
        err = (result.stderr or result.stdout or "unknown error").strip()
        return f"❌ Failed to {action} `{service_name}`:\n{err}"
    except Exception as e:
        return f"❌ Exception toggling `{service_name}`: {e}"


# ── System resource readers ────────────────────────────────────────────────

def _read_loadavg() -> str:
    try:
        with open("/proc/loadavg", encoding="utf-8") as fh:
            parts = fh.read().split()
        return " ".join(parts[:3]) if len(parts) >= 3 else "unknown"
    except OSError:
        return "unknown"


def _read_uptime_human() -> str:
    try:
        with open("/proc/uptime", encoding="utf-8") as fh:
            secs = float(fh.read().split()[0])
    except (OSError, ValueError):
        return "unknown"
    d, secs = divmod(int(secs), 86400)
    h, secs = divmod(secs, 3600)
    m, _ = divmod(secs, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def _read_meminfo_mb() -> tuple[int, int]:
    """Return (total_mb, available_mb). (0, 0) on read error."""
    total = avail = 0
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) // 1024
                elif line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) // 1024
                if total and avail:
                    break
    except (OSError, ValueError, IndexError):
        return 0, 0
    return total, avail


def _disk_usage_repo(repo_root: str | None = None) -> tuple[int, int]:
    """Return (free_gb, total_gb) for the partition holding the repo."""
    try:
        total, _, free = shutil.disk_usage(repo_root or REPO_ROOT)
        return free // (1024 ** 3), total // (1024 ** 3)
    except OSError:
        return 0, 0
