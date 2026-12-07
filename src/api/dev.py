"""Local commands for trying the app and for the study. Person B.

    python -m src.api.dev create p_try --tz America/New_York   # a participant and their personal link
    python -m src.api.dev token p_try --rotate                 # a new link (the old one stops working)
    python -m src.api.dev withdraw p_try --copy --app-stopped  # withdraw for them ("or by telling us")
    python -m src.api.dev resources                            # the crisis resources, and any not checked yet
    python -m src.api.dev safety-turns p_try                   # the daily safety check: times only, no content
                                                               # (failed checks listed apart)
    python -m src.api.dev beliefs p_try --full                 # the exit interview's full view (decision 0021)
    python -m src.api.dev beliefs p_try                        # what the participant's own page shows
    python -m src.api.dev checkins --at 2026-12-09T09:00-05:00 # one check-in run at that (simulated) time

`create` uses the understanding side's public create_participant (the shared participant table is A's), then makes
the access token (decision 0024) and prints the personal link. Send it to the participant privately: the token is
shown only here and never stored in readable form. MIRROR_PUBLIC_URL sets the link's address.
`beliefs --full` is a command on the researcher's machine on purpose: it is not reachable from a participant's link.
`checkins` calls real Claude for the director and the voice of any opener it sends.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

from src import clock
from src.understanding import store as participant_files


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.api.dev")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="create a participant file")
    create.add_argument("participant_id", help="p_<letters, digits, _ or ->")
    create.add_argument("--tz", required=True, help="IANA time zone, e.g. America/New_York")
    token = sub.add_parser("token", help="replace a participant's access token and print the new link")
    token.add_argument("participant_id")
    token.add_argument("--rotate", action="store_true", required=True,
                       help="required: the old link stops working")
    wd = sub.add_parser("withdraw", help="withdraw a participant: readable copy (optional), delete, registry")
    wd.add_argument("participant_id")
    wd.add_argument("--copy", action="store_true", help="write their readable copy to data/exports first")
    wd.add_argument("--app-stopped", action="store_true", required=True,
                    help="required: stop the app first. This command can't see the app's running turns or "
                         "background work; the Settings page's withdraw (inside the app) waits for them itself")
    sub.add_parser("resources", help="list the crisis resources for MIRROR_CRISIS_REGION and flag unchecked ones")
    st = sub.add_parser("safety-turns", help="when safety turns happened (no message content)")
    st.add_argument("participant_id")
    beliefs = sub.add_parser("beliefs", help="print what Mirror believes about a participant")
    beliefs.add_argument("participant_id")
    beliefs.add_argument("--full", action="store_true", help="every active belief (exit interview only)")
    run = sub.add_parser("checkins", help="run the check-in scheduler once")
    run.add_argument("participant_ids", nargs="*", help="default: every participant")
    run.add_argument("--at", help="ISO time with a UTC offset (default: now)")
    args = parser.parse_args(argv)

    if args.command in ("create", "token"):
        from src.interaction import store
        from src.study import access
        if args.command == "create":
            path = participant_files.create_participant(args.participant_id, args.tz)
            print(f"created {args.participant_id} at {path}")
        conn = store.open_participant(args.participant_id)
        try:
            token = access.issue(conn, args.participant_id)
        finally:
            conn.close()
        link = access.personal_link(args.participant_id, token)
        print(f"personal link (send privately; shown only now):\n{link}")
        warning = access.insecure_link_warning(link)
        if warning:
            print(warning, file=sys.stderr)
        return

    if args.command == "resources":
        _resources()
        return
    if args.command == "safety-turns":
        _safety_turns(args.participant_id)
        return

    from src.api.app import default_deps
    deps = default_deps()
    if args.command == "withdraw":
        from src.study import withdraw
        result = withdraw.withdraw(args.participant_id, deps, copy=args.copy)
        if result.copy_path:
            print(f"readable copy: {result.copy_path}  (send it privately; delete it by the retention date)")
        if not result.in_registry:
            print("not in the registry (never consented): nothing to record there")
        print("deleted and confirmed gone" if result.deleted else f"NOT finished: {result.problem}; run again")
        return
    if args.command == "beliefs":
        from src.interaction import beliefs_view, store
        if args.full:
            shown = beliefs_view.full_view(deps.understanding, args.participant_id, clock.now())
        else:
            conn = store.open_participant(args.participant_id)
            try:
                prefs = store.get_preferences(conn, args.participant_id)
            finally:
                conn.close()
            page = beliefs_view.everyday_view(deps.understanding, args.participant_id, prefs, clock.now())
            shown = page.beliefs
            if page.note:
                print(page.note)
        for b in shown:
            print(f"- {b.statement}  ({b.how_sure})")
        return

    from src.interaction import background
    from src.interaction.checkins import run_due_checkins
    when = datetime.fromisoformat(args.at) if args.at else clock.now()
    if args.at:
        clock.freeze(when)
    try:
        for o in run_due_checkins(when, deps, args.participant_ids or None):
            print(f"{o.participant_id} {o.agenda_id or '-'}: {o.status}"
                  + (f" (conversation {o.conversation_id})" if o.conversation_id else ""))
    finally:
        background.shutdown_shared(wait=True)     # let record_observation and mark_agenda_done finish


def _resources() -> None:
    """The pre-week check (docs/study-protocol.md §7): every entry for the region, with its source and check date."""
    from src.interaction import safety_resources as res
    today = clock.now().date()
    region = res.region()
    print(f"region: {region} ({res.REGIONS[region]})")
    for x in res.for_region(region):
        when = x.checked_on.isoformat() if x.checked_on else "NOT CHECKED"
        print(f"- {x.name}: {x.sentence}\n    source: {x.source or 'NONE'} · checked: {when}")
    stale = res.unchecked(region, today=today)
    if stale:
        print(f"\n{len(stale)} to check against the source, then set checked_on in "
              "src/interaction/safety_resources.py: " + ", ".join(x.name for x in stale))
    else:
        print("\nall checked in the last 14 days")


def _safety_turns(participant_id: str) -> None:
    """protocol §7: one researcher checks daily for safety turns only, without reading the conversations."""
    from zoneinfo import ZoneInfo
    from src import db
    from src.interaction import store
    conn = store.open_participant(participant_id)
    try:
        zone = ZoneInfo(store.participant_timezone(conn))
        rows = conn.execute(
            "SELECT t.at, d.safety_step0, d.safety_check_failed FROM conversation_turn t "
            "JOIN director_log d ON d.episode_id = t.episode_id WHERE t.response_mode = 'safety' ORDER BY t.at"
        ).fetchall()
    finally:
        conn.close()

    def when(r) -> str:
        return f"{db.from_db_time(r['at']).astimezone(zone):%a %d %b %Y %H:%M} ({zone.key})"

    crisis = [r for r in rows if not r["safety_check_failed"]]
    failed = [r for r in rows if r["safety_check_failed"]]
    print(f"safety turns (reach out the same day): {len(crisis) or 'none'}")
    for r in crisis:
        print(f"  {when(r)}: {'safety check' if r['safety_step0'] else 'director flagged it'}")
    print(f"safety check failed, fail closed (not a crisis signal; no check-in pause): {len(failed) or 'none'}")
    for r in failed:
        print(f"  {when(r)}")


if __name__ == "__main__":
    main()
