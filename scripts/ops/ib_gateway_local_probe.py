#!/usr/bin/env python3
"""Dep-free local wedge probe for the IB-Gateway container.

Why this exists (BL-20260622-GATEWAY-LOCAL-PROBE):
    The dedicated gateway VM is a MINIMAL box — it runs only the Docker
    IB-Gateway container, with no bot venv (no ``ib_insync`` / ``httpx``), no
    writable ``/data``, and no ``.env``. The account-based probe
    (``scripts/ib_connect_check.py``) therefore cannot run there: it fails to
    import ``ib_insync`` and reports ``connected:false`` — which the watchdog
    would mis-read as a real wedge (verified on-box 2026-06-22). This probe
    needs NOTHING but the ``docker`` CLI: it diagnoses the gateway from the
    container's own state + recent logs, so the reactive
    ``ict-ib-gateway-watchdog`` self-heal can run on the minimal box.

Contract:
    Invoked by ``scripts/check_ib_gateway.py``'s ``run_probe`` exactly like the
    account probe — ``python3 ib_gateway_local_probe.py --json <account>`` — and
    emits the SAME JSON shape ``classify_probe`` understands:

      * healthy   → {"results":[{"connected":true,"net_liquidation":1}]}
      * wedged    → {"results":[{"connected":true,"net_liquidation":null,
                                  "error":"<why>"}]}   (session dead; restartable)
      * down      → {"results":[{"connected":false,"net_liquidation":null,
                                  "error":"container not running"}]}
      * can't run → {"results":[],"error":"<why>"}     (no docker / unreadable)
                    classify_probe maps an empty ``results`` to NON-actionable,
                    so a broken probe ENVIRONMENT never drives a restart.

    The ``<account>`` arg is accepted + ignored (kept for drop-in parity).

Wedge signature (what a logged-out / re-login-pending Gateway looks like from
the host, distinct from a healthy one): the in-container ``socat`` relay can't
reach the IBGateway API on 127.0.0.1:4002 ("Connection refused"), and/or IBC
logs that a full re-authentication is required — with NO recent
"Login has completed". A freshly (re)started Gateway emits a brief burst of the
same socat errors but THEN logs "Login has completed", so a recent login
overrides the wedge verdict (prevents re-restarting a box that just recovered).

Historical-data wedge (IB-GATEWAY-HISTDATA-20261204): the Gateway can also be
up, logged in and answering the API handshake while its market-data farm
connection is dead, so every ``reqHistoricalData`` is accepted and never
answered. Nothing in the container logs marks that, so the log read above says
healthy. ``hist_probe`` closes the gap with the stdlib only: it opens a socket
on the published API port with its own client id, asks ``reqCurrentTime`` (proves
the API loop is alive), then one small ``reqHistoricalData``. Only an
AFFIRMATIVE silence -- the clock answered, the historical request got neither
bars, an end marker nor an error inside ``HIST_TIMEOUT_S`` -- reads as wedged.
Any connect, protocol or error-reply outcome is "no verdict" and never drives a
restart: an error reply means the gateway IS answering requests.

"Proven encoding" latch: the wire encoding was written from the IB API protocol,
so a request the Gateway silently drops would look exactly like the wedge. Until
this host has seen ONE successful historical reply (bars or an end marker) the
probe never calls silence a wedge: it reports ``hist=unproven`` and stays
healthy. The first success is written to ``runtime_logs/ib_hist_probe_proven.json``
(override ``IB_HIST_PROBE_PROVEN``). The "N consecutive" half is the watchdog's own
``--restart-after`` streak: a wedge verdict only restarts after that many
consecutive wedged checks.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

CONTAINER = "ib-gateway"
API_PORT = "4002"
LOG_WINDOW = "8m"          # how far back to scan docker logs
SOCAT_REFUSED_MIN = 2      # min socat-refused lines in the window to call it wedged

HIST_HOST = "127.0.0.1"
HIST_PORT = 4002           # host loopback -> container 4004 (deploy/ib-gateway.compose.yml)
HIST_CLIENT_ID = 9101      # own id: the trader uses 496-498, never kick it
HIST_CONNECT_TIMEOUT_S = 8.0
HIST_CLOCK_TIMEOUT_S = 8.0
HIST_TIMEOUT_S = 25.0      # silence this long on a historical request = wedge
HIST_CLIENT_VERSION = b"v100..176"
HIST_REQ_ID = 9101


def _run(cmd: List[str], timeout: int = 15) -> Tuple[int, str]:
    """Run *cmd*; return (rc, combined stdout+stderr). rc=-1 on launch failure."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return -1, ""


def _docker(args: List[str]) -> Tuple[int, str]:
    """Run ``docker <args>``, falling back to passwordless ``sudo docker``.

    On the gateway VM the watchdog runs as ``ubuntu``, which reaches docker via
    passwordless sudo (same as restart_ib_gateway.sh); some hosts add ubuntu to
    the docker group instead. Try plain first, then ``sudo -n``.
    """
    rc, out = _run(["docker", *args])
    if rc == 0:
        return rc, out
    rc2, out2 = _run(["sudo", "-n", "docker", *args])
    if rc2 == 0:
        return rc2, out2
    # Return whichever actually ran (plain, if it produced output), else sudo's.
    return (rc, out) if rc != -1 else (rc2, out2)


def _emit(obj: dict) -> None:
    print(json.dumps(obj))


def _healthy(reason: str) -> dict:
    return {"ok": True, "results": [{"connected": True, "net_liquidation": 1,
                                     "error": None, "note": reason}]}


def _wedged(reason: str) -> dict:
    return {"ok": False, "results": [{"connected": True, "net_liquidation": None,
                                      "error": reason}]}


def _down(reason: str) -> dict:
    return {"ok": False, "results": [{"connected": False, "net_liquidation": None,
                                      "error": reason}]}


def _inconclusive(reason: str) -> dict:
    # Empty results → classify_probe treats this as NON-actionable (a broken
    # probe environment, not a gateway a restart could fix).
    return {"ok": False, "results": [], "error": reason}


# --------------------------------------------------------------------------
# Historical-data probe (stdlib IB API wire protocol; no ib_insync)
# --------------------------------------------------------------------------


def _frame(fields: List[str]) -> bytes:
    body = b"".join(str(f).encode() + b"\0" for f in fields)
    return struct.pack(">I", len(body)) + body


def _read_frame(sock: socket.socket, deadline: float) -> Optional[List[str]]:
    """Next length-prefixed IB message as text fields; None on deadline/EOF."""

    def _take(n: int) -> Optional[bytes]:
        buf = b""
        while len(buf) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            sock.settimeout(left)
            try:
                chunk = sock.recv(n - len(buf))
            except (socket.timeout, OSError):
                return None
            if not chunk:
                return None
            buf += chunk
        return buf

    head = _take(4)
    if head is None:
        return None
    size = struct.unpack(">I", head)[0]
    if size > 1_000_000:
        return None
    body = _take(size)
    if body is None:
        return None
    return body.decode(errors="replace").split("\0")[:-1]


def hist_probe(host: str = HIST_HOST, port: int = HIST_PORT,
               client_id: int = HIST_CLIENT_ID,
               hist_timeout_s: float = HIST_TIMEOUT_S) -> Tuple[str, str]:
    """Return ``(state, detail)``; state is one of

    ``ok`` (bars or an end marker came back), ``answered_error`` (an error reply
    for the request: the gateway is answering), ``silent`` (clock answered, the
    historical request never did: the wedge) or ``no_verdict`` (could not
    connect / handshake / protocol surprise: says nothing about the farm).
    """
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=HIST_CONNECT_TIMEOUT_S)
        sock.sendall(b"API\0" + struct.pack(">I", len(HIST_CLIENT_VERSION))
                     + HIST_CLIENT_VERSION)
        hello = _read_frame(sock, time.monotonic() + HIST_CONNECT_TIMEOUT_S)
        if not hello or not hello[0].isdigit():
            return "no_verdict", "no server version after the handshake"
        sock.sendall(_frame(["71", "2", str(client_id), ""]))      # START_API
        sock.sendall(_frame(["49", "1"]))                           # REQ_CURRENT_TIME
        clock_by = time.monotonic() + HIST_CLOCK_TIMEOUT_S
        got_clock = False
        while not got_clock:
            msg = _read_frame(sock, clock_by)
            if msg is None:
                return "no_verdict", "reqCurrentTime unanswered (API loop not confirmed alive)"
            if msg and msg[0] == "49":
                got_clock = True
        sock.sendall(_frame([
            "20", str(HIST_REQ_ID), "0", "MES", "CONTFUT", "", "0", "", "",
            "CME", "", "USD", "", "", "1", "", "1 min", "300 S", "0",
            "TRADES", "1", "0", "",
        ]))
        by = time.monotonic() + hist_timeout_s
        while True:
            msg = _read_frame(sock, by)
            if msg is None:
                return "silent", f"no reply to reqHistoricalData in {hist_timeout_s:.0f}s while reqCurrentTime was answered"
            if not msg:
                continue
            if msg[0] in ("17", "108") and str(HIST_REQ_ID) in msg[:3]:
                return "ok", f"historical reply msg {msg[0]}"
            if msg[0] == "4" and str(HIST_REQ_ID) in msg[:4]:
                return "answered_error", "error reply to the historical request: " + " ".join(msg[2:5])[:120]
    except (OSError, ValueError, struct.error) as exc:
        return "no_verdict", f"{type(exc).__name__}: {exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _proven_path() -> Path:
    override = os.environ.get("IB_HIST_PROBE_PROVEN")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "runtime_logs" / "ib_hist_probe_proven.json"


def _is_proven() -> bool:
    try:
        return bool(json.loads(_proven_path().read_text(encoding="utf-8")).get("first_ok_ts"))
    except (OSError, ValueError, AttributeError):
        return False


def _mark_proven() -> None:
    """Record the first successful historical reply; never raises."""
    if _is_proven():
        return
    try:
        path = _proven_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "first_ok_ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }), encoding="utf-8")
    except OSError:
        pass


def _healthy_checked(reason: str) -> dict:
    """Healthy by the logs; confirm historical data answers before saying so."""
    state, detail = hist_probe()
    if state == "ok":
        _mark_proven()
    if state == "silent":
        if not _is_proven():
            return _healthy(f"{reason}; hist=unproven ({detail}; no historical reply has "
                            "ever succeeded on this host, so silence is not trusted yet)")
        return _wedged("historical-data wedge: " + detail)
    return _healthy(f"{reason}; hist={state}")


def diagnose(container: str = CONTAINER) -> dict:
    # Can we even talk to docker?
    rc, ver = _docker(["version", "--format", "{{.Server.Version}}"])
    if rc != 0:
        return _inconclusive(f"docker unavailable on host: {ver.strip()[:160] or 'no docker'}")

    # Is the container present + running?
    rc, running = _docker(["inspect", "-f", "{{.State.Running}}", container])
    if rc != 0:
        return _down(f"container {container} not found (docker inspect rc={rc})")
    if running.strip() != "true":
        return _down(f"container {container} is not running (State.Running={running.strip()})")

    # Scan recent logs for the wedge signature.
    rc, logs = _docker(["logs", "--since", LOG_WINDOW, container])
    if rc != 0 and not logs:
        # Container is up but logs unreadable — can't confirm a wedge, and a
        # restart can't fix an unreadable-logs condition → inconclusive.
        return _inconclusive(f"container up but 'docker logs' unreadable (rc={rc})")

    low = logs.lower()
    socat_refused = sum(
        1 for ln in logs.splitlines()
        if "socat" in ln and API_PORT in ln and "connection refused" in ln.lower()
    )
    reauth = ("full authentication will be required" in low
              or "autorestart file not found" in low)
    recent_login = "login has completed" in low

    if recent_login:
        # Fresh login: the data farms are still connecting, so skip the
        # historical probe for this window (no restart loop on a warm-up).
        return _healthy("recent 'Login has completed' in window")
    if socat_refused >= SOCAT_REFUSED_MIN or reauth:
        bits = []
        if socat_refused:
            bits.append(f"{socat_refused}x socat→127.0.0.1:{API_PORT} refused")
        if reauth:
            bits.append("IBC re-authentication pending")
        return _wedged("gateway session wedged (" + ", ".join(bits) + ")")
    # Up, no recent login line (login was hours ago in steady state), no wedge
    # markers → healthy.
    return _healthy_checked("container up, no wedge markers in window")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true",
                    help="emit JSON (always on; accepted for run_probe parity)")
    ap.add_argument("account", nargs="?", default=None,
                    help="ignored — kept for drop-in parity with ib_connect_check.py")
    ap.add_argument("--container", default=CONTAINER)
    ap.parse_args(argv)
    try:
        _emit(diagnose(CONTAINER))
    except Exception as exc:  # noqa: BLE001 — never raise; emit inconclusive
        _emit(_inconclusive(f"probe error: {type(exc).__name__}: {exc}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
