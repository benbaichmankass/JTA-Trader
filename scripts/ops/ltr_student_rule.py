#!/usr/bin/env python3
"""LTR-LOCAL-STUDENT S0: the rule student (docs/plans/ltr-desk-local-student-SPEC-2026-11-15.md section 3). Pure function of ONE packet.

Rule (fixed before any replay, spec section 1): refuse (no_recommendation) unless the packet's priced_options read_state is
'measured'; consider only options with state 'measured'; take the option with the best mean_r; close wins a near-tie
(|close.mean - hold.mean| <= 0.02 R) when it improves the worst case by >= 1 R (the operator's tail tie-break).
Writes nothing by itself; the replay and any future timer call decide(). Shadow only, never applied.
"""
from __future__ import annotations

TIE_R = 0.02
TAIL_GAIN_R = 1.0


def decide(packet: dict) -> dict:
    po = packet.get("priced_options") or {}
    if po.get("read_state") != "measured":
        return {"action": "no_recommendation", "why": f"priced_options read_state={po.get('read_state')}"}
    opts = [o for o in po.get("options", []) if o.get("state") == "measured" and o.get("mean_r") is not None]
    hold = next((o for o in opts if o.get("action") == "hold"), None)
    if hold is None:
        return {"action": "no_recommendation", "why": "no measured hold option"}
    best = max(opts, key=lambda o: o["mean_r"])
    close = next((o for o in opts if o.get("action") == "close"), None)
    if (close is not None and best is not close and abs(close["mean_r"] - hold["mean_r"]) <= TIE_R
            and close.get("worst_r") is not None and hold.get("worst_r") is not None
            and close["worst_r"] - hold["worst_r"] >= TAIL_GAIN_R):
        best = close
    return {"action": best["action"], "spec": best.get("spec"), "mean_r": best["mean_r"], "hold_mean_r": hold["mean_r"],
            "why": "best measured mean_r" if best is not close else "close wins the tail tie-break"}
