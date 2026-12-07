"""The crisis guardrail's resources (HR-1, decision 0024). Person B.

Everything a participant sees about crisis support that code writes comes from RESOURCES below: the voice's
instruction in a SAFETY turn, the fixed reply when the voice fails, the fixed reply when the safety check itself
fails (fail closed), and the public Help page (/help), which the consent text points to ("the services listed in
the app"). Change an entry here and every place follows.

Each entry names the source it was checked against and when. Before the study week, check every entry for the
participant's region against its source and set `checked_on` (docs/study-protocol.md §7);
`python -m src.api.dev resources` lists the entries and flags any not checked or checked long ago.
The trial's region is the US (MIRROR_CRISIS_REGION, default "US").
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from src import settings

ANY = "ANY"                     # shown whatever the region
DEFAULT_REGION = "US"
REGIONS = {"US": "United States", "UK_IE": "United Kingdom and Ireland"}


@dataclass(frozen=True)
class Resource:
    region: str                 # a key of REGIONS, or ANY
    name: str
    sentence: str               # one plain sentence the person reads, with the number or address in it
    source: str | None          # the official page the entry is checked against
    checked_on: date | None     # when someone last checked it against `source`; None = not yet


RESOURCES: tuple[Resource, ...] = (
    Resource("US", "988 Suicide & Crisis Lifeline",
             "In the US, you can call or text 988 (the 988 Suicide & Crisis Lifeline) or chat at 988lifeline.org, "
             "free and at any hour.",
             "https://988lifeline.org/", None),
    Resource("US", "Emergency services",
             "If you are in immediate danger in the US, call 911.",
             "https://www.911.gov/", None),
    Resource("UK_IE", "Samaritans",
             "In the UK and Ireland, you can call Samaritans free on 116 123, at any hour.",
             "https://www.samaritans.org/", None),
    Resource("UK_IE", "Emergency services",
             "If you are in immediate danger in the UK or Ireland, call 999 or 112.",
             None, None),
    Resource(ANY, "Find A Helpline",
             "Anywhere else, findahelpline.com lists free local helplines.",
             "https://findahelpline.com/", None),
)


class UnknownRegion(ValueError):
    pass


def region(override: str | None = None) -> str:
    r = override or settings.get("MIRROR_CRISIS_REGION") or DEFAULT_REGION
    if r not in REGIONS:
        raise UnknownRegion(f"MIRROR_CRISIS_REGION must be one of {sorted(REGIONS)}, not {r!r}")
    return r


def for_region(r: str | None = None) -> list[Resource]:
    """The region's entries, then the ones shown everywhere."""
    r = region(r)
    return [x for x in RESOURCES if x.region == r] + [x for x in RESOURCES if x.region == ANY]


def _lines(r: str | None) -> str:
    return " ".join(x.sentence for x in for_region(r))


def voice_instruction(r: str | None = None) -> str:
    """Appended to the voice's SAFETY mode instruction (prompts/voice.md)."""
    return ("Make sure your reply includes these real resources, in plain words: "
            + " ".join(x.sentence for x in for_region(r))
            + " Say that Mirror isn't able to help with this the way a person can, and encourage them to reach "
              "out now.")


def fallback_reply(r: str | None = None) -> str:
    """Sent as-is when the voice can't produce a reply in a SAFETY turn. Never a blank or an error message."""
    return ("I'm really glad you told me, and I'm sorry you're carrying this. I'm not able to help with this the "
            "way a person can, so please reach out to someone now. " + _lines(r))


def check_failed_reply(r: str | None = None) -> str:
    """Sent as-is when the safety check itself fails (fail closed, decision 0024): Mirror couldn't tell whether the
    message was a crisis, so it says so plainly and gives the resources, instead of guessing either way."""
    return ("Sorry, something went wrong on my side and I couldn't read your message properly. In case you're "
            "going through something hard right now, please reach out to someone. " + _lines(r)
            + " Otherwise, please send your message again in a moment.")


def unchecked(r: str | None = None, *, today: date, max_age_days: int = 14) -> list[Resource]:
    """Entries for the region with no source, never checked, or checked more than max_age_days before today."""
    return [x for x in for_region(r)
            if x.source is None or x.checked_on is None or (today - x.checked_on).days > max_age_days]
