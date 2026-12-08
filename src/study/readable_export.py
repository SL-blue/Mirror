"""The participant's readable copy of their data (decision 0025). Person B.

One self-contained HTML file, written to data/exports/ (MIRROR_EXPORT_DIR) before a withdrawal deletes the
participant's file; the researcher sends it to them privately. Nothing is redacted: it is their own data.

- The interaction half comes from B's own tables in the participant's file: conversations (with how Mirror chose to
  reply), settings and their changes, ratings, check-ins.
- The understanding half comes from `export_readable(participant_id)` on the understanding side, when it exists
  (requested from A). Until then the copy lists the active beliefs the contract returns, and says plainly that
  retracted beliefs, their history and the noted facts are missing.
"""

from __future__ import annotations

import html
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src import clock, db, settings
from src.contract import UnderstandingAPI
from src.interaction import store
from src.study.consent import DELETION_DATE

DEFAULT_EXPORT_DIR = Path("data") / "exports"

MODE_WORDS = {   # how Mirror chose to reply, in plain words
    "listen": "listened", "reflect": "reflected back", "ask": "asked a question",
    "offer_hypothesis": "offered an idea about you", "suggest_action": "suggested something to try",
    "practical_help": "helped with something practical", "repair": "corrected itself",
    "check_in": "checked in", "safety": "pointed to support services"}

BEFORE_YOU_READ = (   # decision 0025: shown first, before anything Mirror believed
    "Before you read: the part called \"What Mirror believed about you\" is a list of guesses Mirror made from "
    "your conversations. Many of them it was unsure about, and most it never said to you. Some may be wrong, and "
    "some may be uncomfortable to read. They are not facts about you, and nobody has judged you by them. If you'd "
    "like to go through this with one of the research team, just ask.")

MISSING_UNDERSTANDING = (
    "This copy lists what Mirror believed about you when you stopped. It doesn't yet include ideas Mirror had "
    "dropped, how each belief changed over time, or the facts Mirror noted. Ask the research team if you'd like "
    "those too.")


def export_dir(override: str | Path | None = None) -> Path:
    return Path(override or settings.get("MIRROR_EXPORT_DIR") or DEFAULT_EXPORT_DIR)


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _local(at: str | datetime | None, zone: ZoneInfo) -> str:
    if at is None:
        return ""
    t = db.from_db_time(at) if isinstance(at, str) else at
    return t.astimezone(zone).strftime("%a %d %b %Y, %H:%M")


def _generic(value: Any) -> str:
    """Render the understanding side's plain data (dicts, lists, scalars) without knowing its shape."""
    if isinstance(value, dict):
        rows = "".join(f"<dt>{_e(str(k).replace('_', ' '))}</dt><dd>{_generic(v)}</dd>" for k, v in value.items())
        return f"<dl>{rows}</dl>"
    if isinstance(value, (list, tuple)):
        return "<p class=muted>(none)</p>" if not value else "<ul>" + "".join(
            f"<li>{_generic(v)}</li>" for v in value) + "</ul>"
    return _e(value)


def _conversations(conn: sqlite3.Connection, zone: ZoneInfo) -> str:
    rows = conn.execute("SELECT t.conversation_id, t.turn_index, t.user_text, t.assistant_text, t.response_mode, "
                        "t.initiated_by, t.at FROM conversation_turn t ORDER BY t.at, t.turn_index").fetchall()
    if not rows:
        return "<p class=muted>No conversations.</p>"
    by_conv: dict[str, list] = defaultdict(list)
    for r in rows:
        by_conv[r["conversation_id"]].append(r)
    parts = []
    for cid, turns in by_conv.items():
        started = "Mirror checked in" if turns[0]["initiated_by"] == "mirror" else "You started"
        items = []
        for t in turns:
            if t["user_text"] is not None:
                items.append(f"<li class=you><b>You</b> <time>{_local(t['at'], zone)}</time><p>{_e(t['user_text'])}</p></li>")
            mode = MODE_WORDS.get(t["response_mode"], t["response_mode"])
            items.append(f"<li class=mirror><b>Mirror</b> <span class=muted>({_e(mode)})</span>"
                         f"<p>{_e(t['assistant_text'])}</p></li>")
        parts.append(f"<section class=conv><h3>{_local(turns[0]['at'], zone)} · {started}</h3><ol>{''.join(items)}</ol></section>")
    return "".join(parts)


def _settings(conn: sqlite3.Connection, participant_id: str, zone: ZoneInfo) -> str:
    prefs = store.get_preferences(conn, participant_id)
    now = f"<p>Interpretations: <b>{_e(prefs.interpretations)}</b> · How Mirror talks: <b>{_e(prefs.directness)}</b> · Check-ins: <b>{_e(prefs.checkins)}</b></p>"
    changes = conn.execute("SELECT field, old, new, at FROM preference_change ORDER BY at").fetchall()
    if not changes:
        return now
    lis = "".join(f"<li>{_local(c['at'], zone)}: {_e(c['field'])} {_e(c['old'] or '(first setting)')} → {_e(c['new'])}</li>"
                  for c in changes)
    return f"{now}<h3>Changes</h3><ul>{lis}</ul>"


def _ratings(conn: sqlite3.Connection, zone: ZoneInfo) -> str:
    rows = conn.execute("SELECT r.at, r.helpful, r.intrusive, r.comment, t.assistant_text FROM rating r "
                        "LEFT JOIN conversation_turn t ON t.episode_id = r.episode_id ORDER BY r.at").fetchall()
    skipped = conn.execute("SELECT count(*) FROM rating_skip").fetchone()[0]
    note = f"<p class=muted>You skipped {skipped} rating question{'s' if skipped != 1 else ''}.</p>" if skipped else ""
    if not rows:
        return f"<p class=muted>No ratings.</p>{note}"
    lis = "".join(f"<li>{_local(r['at'], zone)}: helpful {r['helpful']}/5, intrusive {r['intrusive']}/5"
                  f"{' · “' + _e(r['comment']) + '”' if r['comment'] else ''}"
                  f"{'<br><span class=muted>about: ' + _e(r['assistant_text'][:160]) + '</span>' if r['assistant_text'] else ''}</li>"
                  for r in rows)
    return f"<ul>{lis}</ul>{note}"


def _checkins(conn: sqlite3.Connection, zone: ZoneInfo) -> str:
    rows = conn.execute("SELECT sent_at, user_replied_at FROM checkin WHERE status = 'sent' ORDER BY sent_at").fetchall()
    if not rows:
        return "<p class=muted>Mirror sent no check-ins.</p>"
    lis = "".join(f"<li>{_local(r['sent_at'], zone)}{' · you replied' if r['user_replied_at'] else ''}</li>" for r in rows)
    return f"<ul>{lis}</ul>"


def _understanding(api: UnderstandingAPI, participant_id: str, now: datetime) -> str:
    full = getattr(api, "export_readable", None)
    if full is not None:
        return _generic(full(participant_id))
    from src.interaction.beliefs_view import active_beliefs
    beliefs = active_beliefs(api, participant_id, now)
    if not beliefs:
        body = "<p class=muted>Mirror held no beliefs about you.</p>"
    else:
        body = "<ul>" + "".join(
            f"<li><p>{_e(b.statement)}</p><p class=muted>How sure: {_e(b.confidence.value if hasattr(b.confidence, 'value') else b.confidence)}"
            f" · why: {_e(b.basis)}</p>"
            + (f"<p class=muted>Mirror raised it {len(b.times_raised)} time(s).</p>" if b.times_raised else "")
            + "</li>" for b in beliefs) + "</ul>"
    return f"<p class=note>{_e(MISSING_UNDERSTANDING)}</p>{body}"


STYLE = """body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#222}
h1{font-size:1.6rem}h2{margin-top:2.2rem;border-bottom:1px solid #ddd}h3{font-size:1rem;margin:1.2rem 0 .4rem}
ol,ul{padding-left:1.2rem}.muted{color:#777;font-size:.9rem}.note{background:#f6f1e8;padding:.6rem .8rem}
li.you p,li.mirror p{margin:.1rem 0 .6rem}time{color:#777;font-size:.85rem}dt{font-weight:600}dd{margin:0 0 .4rem 1rem}"""


def render(conn: sqlite3.Connection, api: UnderstandingAPI, participant_id: str, now: datetime | None = None) -> str:
    now = now or clock.now()
    zone = ZoneInfo(store.participant_timezone(conn))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Your data from Mirror</title><style>{STYLE}</style></head><body>
<h1>Your data from Mirror</h1>
<p class=note id=before-you-read>{_e(BEFORE_YOU_READ)}</p>
<p class=muted>A copy of everything Mirror stored about you, made {_local(now, zone)} when you stopped taking part.
Everything in it is deleted from the study along with your account. This copy is yours to keep; the research team
deletes its own copy of this file by {DELETION_DATE}.</p>
<h2>Your conversations</h2>{_conversations(conn, zone)}
<h2>What Mirror believed about you</h2>{_understanding(api, participant_id, now)}
<h2>Your settings</h2>{_settings(conn, participant_id, zone)}
<h2>Your ratings</h2>{_ratings(conn, zone)}
<h2>Check-ins</h2>{_checkins(conn, zone)}
</body></html>
"""


def write(conn: sqlite3.Connection, api: UnderstandingAPI, participant_id: str,
          directory: str | Path | None = None) -> Path:
    """Render and write the copy; never overwrites. Returns its path."""
    now = clock.now()
    folder = export_dir(directory)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{participant_id}-your-data-{now.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.html"
    if path.exists():
        raise FileExistsError(f"export target already exists: {path}")
    path.write_text(render(conn, api, participant_id, now), encoding="utf-8")
    return path
