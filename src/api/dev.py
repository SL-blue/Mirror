"""Create a participant for trying the app, until the Phase 4 consent flow exists. Person B.

    python -m src.api.dev create p_try --tz America/New_York

Uses the understanding side's public create_participant (the shared participant table is A's).
"""

from __future__ import annotations

import argparse

from src.understanding import store as participant_files


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.api.dev")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="create a participant file")
    create.add_argument("participant_id", help="p_<letters, digits, _ or ->")
    create.add_argument("--tz", required=True, help="IANA time zone, e.g. America/New_York")
    args = parser.parse_args(argv)
    path = participant_files.create_participant(args.participant_id, args.tz)
    print(f"created {args.participant_id} at {path}")


if __name__ == "__main__":
    main()
