"""Local commands for trying the app and for the study. Person B.

    python -m src.api.dev create p_try --tz America/New_York   # a participant, until the Phase 4 consent flow
    python -m src.api.dev beliefs p_try --full                 # the exit interview's full view (decision 0021)
    python -m src.api.dev beliefs p_try                        # what the participant's own page shows
    python -m src.api.dev checkins --at 2026-12-09T09:00-05:00 # one check-in run at that (simulated) time

`create` uses the understanding side's public create_participant (the shared participant table is A's).
`beliefs --full` is a command on the researcher's machine on purpose: it is not reachable from a participant's link.
`checkins` calls real Claude for the director and the voice of any opener it sends.
"""

from __future__ import annotations

import argparse
from datetime import datetime

from src import clock
from src.understanding import store as participant_files


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.api.dev")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="create a participant file")
    create.add_argument("participant_id", help="p_<letters, digits, _ or ->")
    create.add_argument("--tz", required=True, help="IANA time zone, e.g. America/New_York")
    beliefs = sub.add_parser("beliefs", help="print what Mirror believes about a participant")
    beliefs.add_argument("participant_id")
    beliefs.add_argument("--full", action="store_true", help="every active belief (exit interview only)")
    run = sub.add_parser("checkins", help="run the check-in scheduler once")
    run.add_argument("participant_ids", nargs="*", help="default: every participant")
    run.add_argument("--at", help="ISO time with a UTC offset (default: now)")
    args = parser.parse_args(argv)

    if args.command == "create":
        path = participant_files.create_participant(args.participant_id, args.tz)
        print(f"created {args.participant_id} at {path}")
        return

    from src.api.app import default_deps
    deps = default_deps()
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


if __name__ == "__main__":
    main()
