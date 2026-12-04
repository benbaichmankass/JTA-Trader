#!/usr/bin/env python3
"""ROADMAP_MACRO M1 — economic-calendar spine PRODUCER (captures → PIT snapshots).

The off-VM runner that turns committed Bigdata.com country-tearsheet **captures**
into the point-in-time economic-event log the macro engine reads — the M1
"clean joined dataset" gate's calendar/consensus/surprise half
(``MB-20260723-M28-VALUATION-PRODUCER-UNWIRED`` for the value sibling).

    comms/macro/econ_calendar_captures/<COUNTRY>-<observed_at>.md   (raw tearsheets)
        → parse_tearsheet + to_event_rows  (scripts/macro/econ_calendar_data.py)
        → FULL REGEN comms/macro/econ_calendar_snapshots.jsonl   (append-only PIT log)
        → comms/macro/econ_calendar_upcoming.json                (latest forward calendar)
        → [--emit-config] config/economic_calendar.yaml          (news-layer events; GATED)

**Why captures + a pure producer (not a direct-fetch script like the FRED feed):**
the calendar data comes through the **Bigdata.com MCP** (``bigdata_country_tearsheet``),
which is bound to a Claude session — a GitHub-hosted runner can't call it, unlike
the keyless-HTTP feeds (FRED/CFTC/Bybit/Open-Meteo). So the fetch is a thin
Claude-session step (this session + a scheduled producer session) that saves the
raw tearsheet markdown to a capture file; the parse → PIT-map → land is this pure,
committed, CI-reproducible, fully-tested script. The capture files are the
committed audit trail (the honest point-in-time source) and the deterministic
input the ``econ-calendar-produce`` workflow re-lands from.

**Compute invariant (ROADMAP_MACRO §1c):** heavy work is off the live VM (a
Claude session / hosted runner). The live tick only ever *reads* the pre-computed
``econ_calendar_snapshots.jsonl`` — it never fetches, never parses on the money box.

**Point-in-time discipline (§6):** each capture is stamped with its fetch instant
``observed_at``; every row carries it, so a revision is a NEW line. Full regen is
idempotent — re-running over the same captures reproduces the same log byte-for-
byte; a new capture adds its rows. ``surprise`` keys on the pre-release consensus
(never revised) — see ``econ_calendar_data``.

**config/economic_calendar.yaml is a LIVE-PATH config** (read by the news-influence
layer, ``src/news/news_events.py``). Since 2026-10-26 the scheduled workflow passes
``--emit-config`` (operator: *"Those should be routinely maintained and updated data
feeds, not one off uploads"* — reversing the earlier operator-gated rule). Safeguards:
only the ``events:`` list is rewritten; a run with no forward events keeps the last good
set instead of blanking it; unchanged output is byte-identical (idempotent, no PR).

No order path, no DB write, no live-VM touch.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from econ_calendar_data import (  # noqa: E402
    KIND_TO_NEWS_CLASS,
    SHADOW_CLASS_MIN_IMPACT,
    parse_tearsheet,
    shadow_class_for_kind,
    to_event_rows,
)
from econ_calendar_fmp import normalize_fmp  # noqa: E402
from econ_calendar_fxstreet import normalize_fxstreet  # noqa: E402

REPO_ROOT = Path(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
DEFAULT_CAPTURES_DIR = REPO_ROOT / "comms" / "macro" / "econ_calendar_captures"
DEFAULT_SNAPSHOTS = REPO_ROOT / "comms" / "macro" / "econ_calendar_snapshots.jsonl"
DEFAULT_UPCOMING = REPO_ROOT / "comms" / "macro" / "econ_calendar_upcoming.json"
DEFAULT_CONFIG = REPO_ROOT / "config" / "economic_calendar.yaml"

# A capture filename encodes country + observed_at:  US-2026-07-29T063800Z.md
_CAPTURE_RE = re.compile(r"^(?P<country>[A-Za-z]{2,4})-(?P<ts>\d{8}T\d{6}Z)\.md$")
# An in-file header (authoritative when present):  <!-- country: US  observed_at: 2026-07-29T06:38:00Z -->
_HEADER_RE = re.compile(
    r"<!--\s*country:\s*(?P<country>[A-Za-z]{2,4})\s+observed_at:\s*(?P<obs>[0-9T:\-Z]+)\s*-->",
    re.IGNORECASE,
)


def _obs_from_compact(ts: str) -> str:
    """``20260729T063800Z`` → ``2026-07-29T06:38:00Z`` (ISO the PIT log keys on)."""
    return f"{ts[0:4]}-{ts[4:6]}-{ts[6:8]}T{ts[9:11]}:{ts[11:13]}:{ts[13:15]}Z"


def _capture_meta(path: Path, text: str) -> tuple[Optional[str], Optional[str]]:
    """Resolve ``(country, observed_at)`` for a capture — the in-file header wins,
    else the filename convention. ``(None, None)`` when neither is present."""
    m = _HEADER_RE.search(text)
    if m:
        return m.group("country").upper(), m.group("obs")
    fm = _CAPTURE_RE.match(path.name)
    if fm:
        return fm.group("country").upper(), _obs_from_compact(fm.group("ts"))
    return None, None


def _rows_from_md(path: Path, text: str, skipped: list[dict]) -> list[dict]:
    """A Bigdata.com tearsheet ``.md`` capture → PIT rows."""
    country, observed_at = _capture_meta(path, text)
    if not country or not observed_at:
        skipped.append({"file": path.name, "reason": "no_country_or_observed_at"})
        return []
    return to_event_rows(parse_tearsheet(text, country=country), observed_at=observed_at)


def _rows_from_json_capture(path: Path, text: str, skipped: list[dict], normalize) -> list[dict]:
    """A JSON capture (``{observed_at, countries, rows:[...]}``) → PIT rows via the
    given ``normalize`` fn (FMP or FXStreet). One capture can span several
    countries — each normalized separately so every event carries its own
    country/entity."""
    try:
        doc = json.loads(text)
    except ValueError as exc:
        skipped.append({"file": path.name, "reason": f"bad_json:{exc}"})
        return []
    observed_at = doc.get("observed_at")
    raw_rows = doc.get("rows") or []
    countries = [c.upper() for c in (doc.get("countries") or ["US"])]
    if not observed_at or not isinstance(raw_rows, list):
        skipped.append({"file": path.name, "reason": "no_observed_at_or_rows"})
        return []
    out: list[dict] = []
    for ctry in countries:
        parsed = normalize(raw_rows, countries={ctry}, country=ctry)
        out.extend(to_event_rows(parsed, observed_at=observed_at))
    return out


def rows_from_captures(captures_dir: Path) -> tuple[list[dict], list[dict]]:
    """Parse every capture → ``(pit_rows, skipped)`` — both source formats:
    ``*.md`` (Bigdata.com tearsheet) and ``*.fmp.json`` (FMP economic calendar).

    ``pit_rows`` are the ``macro_events``-schema PIT rows across all captures,
    sorted deterministically (``observed_at``, ``event_id``, ``status``).
    ``skipped`` records any capture we couldn't stamp/parse so the run summary is
    honest rather than silently dropping data."""
    pit_rows: list[dict] = []
    skipped: list[dict] = []
    for path in sorted(captures_dir.glob("*")):
        if path.suffix.lower() not in {".md", ".json"} or path.name.startswith("."):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            skipped.append({"file": path.name, "reason": f"read_error:{exc}"})
            continue
        if path.name.endswith(".fxstreet.json"):
            pit_rows.extend(_rows_from_json_capture(path, text, skipped, normalize_fxstreet))
        elif path.name.endswith(".fmp.json"):
            pit_rows.extend(_rows_from_json_capture(path, text, skipped, normalize_fmp))
        elif path.suffix.lower() == ".md":
            pit_rows.extend(_rows_from_md(path, text, skipped))
    pit_rows.sort(key=lambda r: (str(r.get("observed_at")), str(r.get("event_id")), str(r.get("status"))))
    return pit_rows, skipped


def _latest_upcoming(pit_rows: list[dict]) -> list[dict]:
    """The newest-observed forward (``scheduled``) release per (country, event_id, event_name) —
    the current forward calendar, for the observe-only ``upcoming.json`` and the news config."""
    latest: dict[tuple, dict] = {}
    for r in pit_rows:
        if r.get("status") != "scheduled":
            continue
        # One entry per RELEASE, not per event_id: a decision day carries several releases under one event_id
        # (2026-12-09: rate decision 19:00Z, statement 19:00Z, projections 19:00Z, press conference 19:30Z) and keying on the
        # id alone kept only the last-observed one, so the config lost the 19:00Z decision (CALENDAR-FOMC-RELEASE-SPLIT).
        # A rescheduled release keeps its name, so the newest observation still replaces the old time.
        key = (r.get("country"), r.get("event_id"), r.get("event_name"))
        prev = latest.get(key)
        if prev is None or str(r.get("observed_at", "")) >= str(prev.get("observed_at", "")):
            latest[key] = r
    out = [r for r in latest.values() if not _superseded(r, latest.values())]
    out.sort(key=lambda r: (str(r.get("scheduled_at")), str(r.get("event_id"))))
    return out


RESCHEDULE_WINDOW_DAYS = 4


def _superseded(r: dict, rows) -> bool:
    """A scheduled row whose release was later re-observed at another time within RESCHEDULE_WINDOW_DAYS.

    The event_id embeds the date (``evt-core-pce-mom-2026-11-27-us``), so a moved release arrives as a NEW id and the old one
    used to survive forever: the October PCE was observed for 11-27 on 11-09, moved to 11-25 (observed 11-25), and the 11-27
    phantom stayed in upcoming.json and the news config (row ECON-CAL-CONSENSUS-AND-STALE-ROWS). Same (country, kind), a
    newer observation, a scheduled time within 4 days: the older row is the stale one. Weekly releases are 7 days apart and
    monthly ones ~30, so the window cannot merge two genuine releases."""
    from datetime import datetime as _dt
    try:
        t = _dt.fromisoformat(str(r.get("scheduled_at")).replace("Z", "+00:00"))
    except ValueError:
        return False
    for o in rows:
        if o is r or o.get("country") != r.get("country") or o.get("kind") != r.get("kind") or not r.get("kind"):
            continue
        if str(o.get("observed_at", "")) <= str(r.get("observed_at", "")):
            continue
        try:
            dt = abs((_dt.fromisoformat(str(o.get("scheduled_at")).replace("Z", "+00:00")) - t).total_seconds())
        except ValueError:
            continue
        if 0 < dt <= RESCHEDULE_WINDOW_DAYS * 86400:
            return True
    return False


#: Measured 2026-11-28 on comms/macro/econ_calendar_upcoming.json (generated 04:11Z, 106 events 0..14 d ahead, source bigdata:fxstreet):
#: 0 of 53 events 7-14 d ahead carried a consensus, 17 of 53 within 7 d did. The feed posts a consensus about a week before the release,
#: so a null beyond this horizon is "not yet published", not "we could not look". ESTIMATED (one snapshot); change here, not in readers.
CONSENSUS_HORIZON_DAYS = 7


def consensus_state(row: dict, reference_iso: Optional[str]) -> str:
    """Why an upcoming row's ``expected.consensus`` is what it is (row ECON-CAL-CONSENSUS-AND-STALE-ROWS, item a): a bare null renders the
    same whether the source has not published yet or the capture missed it. ``published`` | ``not_yet_published`` (null, release more than
    CONSENSUS_HORIZON_DAYS after the reference snapshot) | ``missing_within_horizon`` (null although the release is inside the horizon: the
    gap worth chasing) | ``could_not_look`` (no usable scheduled_at or reference, so the horizon cannot be judged)."""
    if (row.get("expected") or {}).get("consensus") is not None:
        return "published"
    try:
        t = _dt.datetime.fromisoformat(str(row.get("scheduled_at")).replace("Z", "+00:00"))
        ref = _dt.datetime.fromisoformat(str(reference_iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "could_not_look"
    return "not_yet_published" if (t - ref).total_seconds() > CONSENSUS_HORIZON_DAYS * 86400 else "missing_within_horizon"


CORRECTIONS_PATH = Path(__file__).resolve().parents[2] / "config" / "econ_calendar_corrections.yaml"


def load_corrections(path: Path = CORRECTIONS_PATH) -> dict[tuple[str, str], str]:
    """``{(news class, vendor day): right day}`` from config/econ_calendar_corrections.yaml. A missing or unreadable file is no
    corrections (the producer keeps the vendor's dates, as before); a malformed entry is skipped."""
    try:
        import yaml
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, ImportError):
        return {}
    except Exception:  # noqa: BLE001  # allow-silent: an unparseable corrections file leaves the vendor dates untouched
        return {}
    out: dict[tuple[str, str], str] = {}
    for c in (doc.get("corrections") or []) if isinstance(doc, dict) else []:
        try:
            out[(str(c["class"]), str(c["from"])[:10])] = str(c["to"])[:10]
        except (KeyError, TypeError):
            continue
    return out


def build_news_config_events(
    upcoming: list[dict], *, as_of: str, horizon_days: int = 45, min_impact: float = 0.5,
    corrections: Optional[dict] = None,
) -> list[dict]:
    """Forward events for ``config/economic_calendar.yaml`` — the ``{class, time,
    impact}`` rows the news-influence layer reads (``src/news/news_events.py``).

    Only events that (a) map to a known news class (:data:`KIND_TO_NEWS_CLASS`, or an
    observe-only shadow class - :func:`shadow_class_for_kind`),
    (b) are within ``horizon_days`` ahead of ``as_of``, and (c) clear
    ``min_impact`` are emitted — kept pruned to the upcoming window per the config's
    own guidance. Deterministic, sorted by time. This is the GATED live-path output
    (emitted only under ``--emit-config``)."""
    try:
        cutoff = _dt.date.fromisoformat(as_of[:10]) + _dt.timedelta(days=horizon_days)
        floor = _dt.date.fromisoformat(as_of[:10])
    except ValueError:
        return []
    seen: set[tuple] = set()
    out: list[dict] = []
    shadow_at: dict[tuple, dict] = {}
    corr = load_corrections() if corrections is None else corrections
    for r in upcoming:
        cls = KIND_TO_NEWS_CLASS.get(str(r.get("kind")))
        shadow = False
        if not cls:
            # Observe-only class (weight 0 on the trade path - see econ_calendar_data).
            cls = shadow_class_for_kind(r.get("kind"))
            shadow = cls is not None
        if not cls:
            continue
        score = r.get("impact_score")
        floor_ = SHADOW_CLASS_MIN_IMPACT.get(cls, min_impact) if shadow else min_impact
        if score is None or score < floor_:
            continue
        ts = r.get("scheduled_at")
        day = str(r.get("scheduled_for", ""))[:10]
        fixed = (corr.get((cls, day)) if corr else None)
        if fixed and isinstance(ts, str) and ts[:10] == day:
            ts, day = fixed + ts[10:], fixed        # vendor placeholder date -> the issuer's own date (time of day kept)
        try:
            d = _dt.date.fromisoformat(day)
        except ValueError:
            continue
        if d < floor or d > cutoff:
            continue
        key = (cls, ts)
        if key in seen:
            # Weighted classes keep first-seen (byte-identical to before); a shadow class keeps
            # the highest impact among kinds released together (ppi_mom + ppi_yoy).
            if shadow and round(float(score), 2) > shadow_at[key]["impact"]:
                shadow_at[key]["impact"] = round(float(score), 2)
            continue
        seen.add(key)
        ev = {"class": cls, "time": ts, "impact": round(float(score), 2)}
        if shadow:
            shadow_at[key] = ev
        out.append(ev)
    out.sort(key=lambda e: str(e["time"]))
    return out


_GENERATED_MARK = "# Auto-populated from the Bigdata.com economic-calendar producer"


def _existing_future_events(base: str, as_of: str) -> list[str]:
    """Event lines already in the config dated on/after ``as_of`` (the last-good set)."""
    return [ln for ln in base.splitlines()
            if re.match(r"^\s*-\s*\{class:", ln) and (re.search(r'time:\s*"(\d{4}-\d{2}-\d{2})', ln) or [None, ""])[1] >= as_of[:10]]


def _emit_config_yaml(events: list[dict], *, out_path: Path, base_path: Path, as_of: str = "") -> int:
    """Rewrite ``config/economic_calendar.yaml`` preserving everything above the
    ``events:`` key (the header docs + ``defaults`` + ``symbol_event_classes``)
    and replacing only the ``events:`` list. Returns the event count written.

    A run that produces NO forward events never blanks the file: when the config
    still carries future events they are kept (the last good set), and a run that
    would change nothing rewrites byte-identical content (idempotent → no PR)."""
    base = base_path.read_text(encoding="utf-8") if base_path.exists() else ""
    if not events and as_of and _existing_future_events(base, as_of):
        return len(_existing_future_events(base, as_of))
    # Keep every line up to (but excluding) the top-level `events:` declaration,
    # minus any generated-block comment lines immediately above it (they are re-emitted).
    head_lines: list[str] = []
    for ln in base.splitlines():
        if re.match(r"^events:\s*(\[\s*\]|)\s*$", ln):
            break
        head_lines.append(ln)
    while head_lines and (head_lines[-1].strip() == "" or head_lines[-1].startswith(
            (_GENERATED_MARK, "# (scripts/macro/econ_calendar_produce.py --emit-config)",
             "# high/medium-impact events mapped"))):
        head_lines.pop()
    head = "\n".join(head_lines).rstrip() + "\n\n"
    if events:
        lines = [_GENERATED_MARK,
                 "# (scripts/macro/econ_calendar_produce.py --emit-config). Forward",
                 "# high/medium-impact events mapped to the news-layer classes above.",
                 "events:"]
        for e in events:
            lines.append(f'  - {{class: {e["class"]}, time: "{e["time"]}", impact: {e["impact"]}}}')
        body = "\n".join(lines) + "\n"
    else:
        body = "events: []\n"
    out_path.write_text(head + body, encoding="utf-8")
    return len(events)


def _config_head(text: str) -> str:
    """Everything above the generated ``events:`` block, normalised the way
    :func:`_emit_config_yaml` normalises it (so base and head compare like for like)."""
    head_lines: list[str] = []
    for ln in text.splitlines():
        if re.match(r"^events:\s*(\[\s*\]|)\s*$", ln):
            break
        head_lines.append(ln)
    while head_lines and (head_lines[-1].strip() == "" or head_lines[-1].startswith(
            (_GENERATED_MARK, "# (scripts/macro/econ_calendar_produce.py --emit-config)",
             "# high/medium-impact events mapped"))):
        head_lines.pop()
    return "\n".join(head_lines).rstrip() + "\n"


def _git(args: list[str]) -> str:
    return subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True,
                          text=True, check=True).stdout


def verify_config(*, base: str, config_rel: str = "config/economic_calendar.yaml",
                  as_of: Optional[str] = None) -> tuple[bool, str]:
    """E58-style reproducibility check for the landing guard.

    True only if (1) everything in the config except the ``events:`` list is
    byte-identical to ``base``'s (merge-base), and (2) re-running this producer over
    the COMMITTED captures at HEAD, with the base config as its starting point,
    reproduces the committed file byte-for-byte. Writes nothing in the repo."""
    import tempfile
    try:
        mb = _git(["merge-base", base, "HEAD"]).strip() or base
        base_text = _git(["show", f"{mb}:{config_rel}"])
    except (subprocess.SubprocessError, OSError) as exc:
        return False, f"could not read {config_rel} at merge-base with {base} ({exc})"
    cfg = REPO_ROOT / config_rel
    if not cfg.is_file():
        return False, f"{config_rel} is absent at HEAD"
    head_text = cfg.read_text(encoding="utf-8")
    if _config_head(head_text) != _config_head(base_text):
        return False, "the file differs from base outside its `events:` list (header/defaults/symbol_event_classes)"
    pit_rows, _ = rows_from_captures(DEFAULT_CAPTURES_DIR)
    upcoming = _latest_upcoming(pit_rows)
    cands: list[str] = []
    if as_of:
        cands.append(as_of[:10])
    else:
        obs = sorted(str(r.get("observed_at")) for r in pit_rows if r.get("observed_at"))
        if obs:
            cands.append(obs[-1][:10])
        try:
            d = _dt.datetime.fromisoformat(_git(["log", "-1", "--format=%cI", "HEAD"]).strip()).astimezone(
                _dt.timezone.utc).date()
            cands += [d.isoformat(), (d - _dt.timedelta(days=1)).isoformat()]
        except (subprocess.SubprocessError, OSError, ValueError):
            pass  # no usable HEAD commit date: the capture-date candidate stands alone
    for ref in dict.fromkeys(cands):
        with tempfile.TemporaryDirectory() as td:
            bp, op = Path(td) / "base.yaml", Path(td) / "out.yaml"
            bp.write_text(base_text, encoding="utf-8")
            op.write_text(base_text, encoding="utf-8")  # the keep-last-good path writes nothing
            _emit_config_yaml(build_news_config_events(upcoming, as_of=ref), out_path=op, base_path=bp, as_of=ref)
            if op.read_text(encoding="utf-8") == head_text:
                return True, f"{config_rel} reproduced byte-for-byte from the committed captures (as_of={ref})"
    return False, f"{config_rel} is NOT reproduced by the producer from the committed captures (as_of tried: {cands})"


def produce(
    *,
    captures_dir: Path = DEFAULT_CAPTURES_DIR,
    snapshots_path: Path = DEFAULT_SNAPSHOTS,
    upcoming_path: Optional[Path] = DEFAULT_UPCOMING,
    emit_config: Optional[Path] = None,
    as_of: Optional[str] = None,
    dry_run: bool = False,
) -> dict:
    """Full-regen the PIT snapshot log from all captures. Returns a summary dict.

    Never raises on a data problem — a bad capture is skipped + reported, not
    fatal (fail-permissive like the rest of the macro spine)."""
    captures_dir = Path(captures_dir)
    if not captures_dir.exists():
        return {"error": "no_captures_dir", "captures_dir": str(captures_dir), "rows": 0}

    pit_rows, skipped = rows_from_captures(captures_dir)
    upcoming = _latest_upcoming(pit_rows)
    resolved_n = sum(1 for r in pit_rows if r.get("status") == "resolved")
    with_surprise = sum(
        1 for r in pit_rows
        if r.get("status") == "resolved" and (r.get("realized_outcome") or {}).get("surprise") is not None
    )
    obs = sorted({r.get("observed_at") for r in pit_rows if r.get("observed_at")})
    countries = sorted({r.get("country") for r in pit_rows if r.get("country")})

    written = 0
    config_events = 0
    if not dry_run:
        snapshots_path = Path(snapshots_path)
        snapshots_path.parent.mkdir(parents=True, exist_ok=True)
        with snapshots_path.open("w", encoding="utf-8") as fh:
            for r in pit_rows:
                fh.write(json.dumps(r, default=str) + "\n")
                written += 1
        if upcoming_path is not None:
            up = Path(upcoming_path)
            up.parent.mkdir(parents=True, exist_ok=True)
            ref_obs = obs[-1] if obs else None
            up_events = [{**r, "consensus_state": consensus_state(r, ref_obs)} for r in upcoming]   # a copy: config emit below reads `upcoming` unchanged
            states = {}
            for r in up_events:
                states[r["consensus_state"]] = states.get(r["consensus_state"], 0) + 1
            up.write_text(json.dumps(
                {"generated_from_observed_at": ref_obs,
                 "countries": countries, "count": len(upcoming), "consensus_states": states,
                 "consensus_horizon_days": CONSENSUS_HORIZON_DAYS, "events": up_events},
                indent=2, default=str), encoding="utf-8")
        if emit_config is not None:
            ref = as_of or _dt.datetime.now(_dt.timezone.utc).date().isoformat()
            ev = build_news_config_events(upcoming, as_of=ref)
            config_events = _emit_config_yaml(ev, out_path=Path(emit_config), base_path=DEFAULT_CONFIG, as_of=ref)

    return {
        "captures": len([p for p in captures_dir.glob("*")
                         if p.name.endswith((".fxstreet.json", ".fmp.json")) or p.suffix.lower() == ".md"]),
        "skipped": skipped,
        "rows": len(pit_rows),
        "written": written,
        "scheduled": len(pit_rows) - resolved_n,
        "resolved": resolved_n,
        "resolved_with_surprise": with_surprise,
        "upcoming": len(upcoming),
        "countries": countries,
        "observed_at_span": [obs[0], obs[-1]] if obs else [None, None],
        "config_events": config_events,
        "snapshots_path": str(snapshots_path),
        "dry_run": dry_run,
    }


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="ROADMAP_MACRO M1 economic-calendar spine producer")
    ap.add_argument("--captures-dir", default=str(DEFAULT_CAPTURES_DIR))
    ap.add_argument("--snapshots", default=str(DEFAULT_SNAPSHOTS))
    ap.add_argument("--upcoming", default=str(DEFAULT_UPCOMING))
    ap.add_argument("--emit-config", default=None,
                    help="ALSO rewrite this economic_calendar.yaml (live-path; the scheduled workflow passes it since 2026-10-26)")
    ap.add_argument("--as-of", default=None, help="reference date for the config forward window (default: today, UTC)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", default=None)
    ap.add_argument("--verify", action="store_true",
                    help="write nothing; exit 0 only if the committed config/economic_calendar.yaml is "
                         "reproduced byte-for-byte from the committed captures and differs from --base "
                         "only in its events list (the landing guard's E58-style vouch)")
    ap.add_argument("--base", default="origin/main", help="--verify: the PR base ref")
    args = ap.parse_args(argv)

    if args.verify:
        ok, msg = verify_config(base=args.base, as_of=args.as_of)
        print(("VERIFIED: " if ok else "REFUSED: ") + msg)
        return 0 if ok else 1

    summary = produce(
        captures_dir=Path(args.captures_dir),
        snapshots_path=Path(args.snapshots),
        upcoming_path=Path(args.upcoming),
        emit_config=Path(args.emit_config) if args.emit_config else None,
        as_of=args.as_of,
        dry_run=args.dry_run,
    )

    print("ROADMAP_MACRO M1 economic-calendar spine producer")
    print("=" * 50)
    if summary.get("error"):
        print(f"ERROR: {summary['error']}")
        return 1
    print(f"captures    : {summary['captures']}  countries={summary['countries']}")
    print(f"rows        : {summary['rows']}  (written={summary['written']}{'  [dry-run]' if summary['dry_run'] else ''})")
    print(f"  scheduled : {summary['scheduled']}")
    print(f"  resolved  : {summary['resolved']}  (with surprise={summary['resolved_with_surprise']})")
    print(f"upcoming    : {summary['upcoming']}")
    print(f"observed_at : {summary['observed_at_span'][0]} … {summary['observed_at_span'][1]}")
    if args.emit_config:
        print(f"config      : {summary['config_events']} event(s) → {args.emit_config}")
    if summary["skipped"]:
        print(f"skipped     : {summary['skipped']}")

    if args.json:
        p = Path(args.json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
