"""The app's scheduled work: check-ins every 15 minutes and nightly reflection (decision 0022). Person B.

    MIRROR_SCHEDULER=1 uvicorn src.api.app:app     # the app starts the scheduler only with this setting

APScheduler only says *when* to look; every decision reads src.clock.now(), so tests and the persona simulation
call tick() (or run_due_checkins / run_due_reflections) directly with a simulated time instead.

Nightly reflection is the understanding side's `Understanding.reflect(participant_id)`, which is outside the
contract (A's request in docs/requests.md): it runs once per participant per local night, during
REFLECTION_HOUR, and never while a turn or a check-in for that participant is running (the shared turn lock).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Iterable
from zoneinfo import ZoneInfo

from src import clock, settings
from src.interaction import checkins, store
from src.interaction import policy_config as cfg
from src.interaction.turn import TurnDeps, turn_lock

log = logging.getLogger(__name__)

TICK_MINUTES = 15   # REVIEW (docs/schema.md, checkin)


def run_due_reflections(now: datetime, deps: TurnDeps, participants: Iterable[str] | None = None
                        ) -> dict[str, str]:
    """Reflect for each participant whose local time is in REFLECTION_HOUR and who hasn't been reflected on this
    local night. Returns {participant_id: what happened} for the participants it looked at."""
    reflect = getattr(deps.understanding, "reflect", None)
    out: dict[str, str] = {}
    for pid in (checkins.participant_ids(deps.data_dir) if participants is None else participants):
        try:
            out[pid] = _reflect_one(pid, now, deps, reflect)
        except Exception:
            log.exception("nightly reflection for %s failed", pid)
            out[pid] = "failed"
    return out


def _reflect_one(pid: str, now: datetime, deps: TurnDeps, reflect) -> str:
    lock = turn_lock(pid)
    if not lock.acquire(blocking=False):
        return "busy"
    try:
        conn = store.open_participant(pid, deps.data_dir)
        try:
            zone = ZoneInfo(store.participant_timezone(conn))
            local = now.astimezone(zone)
            if local.hour != cfg.REFLECTION_HOUR:
                return "not_now"
            last = store.last_reflection_at(conn, pid)
            if last is not None and last.astimezone(zone).date() == local.date():
                return "done_tonight"
            if reflect is None:
                return "unsupported"            # e.g. the stub
            reflect(pid)
            store.set_last_reflection_at(conn, pid, now)
            return "reflected"
        finally:
            conn.close()
    finally:
        lock.release()


def tick(deps: TurnDeps, now: datetime | None = None) -> None:
    """One scheduler run: check-ins, then reflection."""
    now = now or clock.now()
    checkins.run_due_checkins(now, deps)
    run_due_reflections(now, deps)


def enabled() -> bool:
    return settings.get("MIRROR_SCHEDULER") == "1"


def start(deps: TurnDeps):
    """Start the background scheduler if MIRROR_SCHEDULER=1; returns it (or None). The caller shuts it down."""
    if not enabled():
        return None
    from apscheduler.schedulers.background import BackgroundScheduler
    sched = BackgroundScheduler(timezone="UTC")
    sched.add_job(tick, "interval", minutes=TICK_MINUTES, args=[deps], max_instances=1, coalesce=True,
                  id="mirror-tick")
    sched.start()
    log.info("scheduler started: check-ins and nightly reflection every %d minutes", TICK_MINUTES)
    return sched
