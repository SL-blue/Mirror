"""Every tunable number in the disclosure policy and the study, in one place (docs/disclosure-policy.md).

Each value marked REVIEW is a draft to tune together. Changing one here changes the rule; change the doc,
the tests and CHANGELOG.md with it.
"""

from __future__ import annotations

from datetime import time, timedelta

from src.contract import Confidence

# HR-3: a hypothesis rejected or deflected this recently is removed from the candidates.
REJECT_COOLDOWN = timedelta(days=7)            # REVIEW: 7 days
REJECT_COOLDOWN_KINDS = frozenset({"rejected", "deflected"})

# HR-4: the same hypothesis is not raised again this soon, whatever the reaction.
RERAISE_COOLDOWN = timedelta(days=3)           # REVIEW: 3 days

# HR-5: the confidence floor by emotional sensitivity. SPECULATIVE (1) is never raised.
FLOOR_NOT_TENDER = Confidence.TENTATIVE        # REVIEW: 2
FLOOR_TENDER = Confidence.MODERATE             # REVIEW: 3
# Preference `interpretations = light`: only MODERATE or above, and only `wonder` framing.
FLOOR_LIGHT = Confidence.MODERATE              # REVIEW (docs/schema.md, preferences)
LIGHT_FRAMINGS = frozenset({"wonder"})

# HR-7: after a repair turn, nothing is raised for the next N user turns, across conversations.
# (The repair turn itself raises nothing either: a raise needs mode offer_hypothesis.)
REPAIR_BLOCK_USER_TURNS = 2                    # REVIEW: 2 user turns

# HR-9: check-ins.
QUIET_START = time(22, 0)                      # REVIEW: 22:00 local
QUIET_END = time(8, 0)                         # REVIEW: 08:00 local
MAX_CHECKINS_PER_DAY = 1                       # REVIEW: one per local calendar day
SAFETY_CHECKIN_PAUSE = timedelta(hours=48)     # REVIEW: no check-in this soon after a SAFETY turn (decision 0022)
USER_ACTIVE_WINDOW = timedelta(minutes=30)     # REVIEW: no check-in while they chatted this recently (decision 0022)
PENDING_CHECKIN_WINDOW = timedelta(days=3)     # REVIEW: how long an unanswered check-in is listed on the page

# Nightly reflection (decision 0022): once per local night, from this hour, while the hour lasts.
REFLECTION_HOUR = 3                            # REVIEW: 03:00 local

# Preferences defaults (docs/schema.md, preferences).
DEFAULT_INTERPRETATIONS = "normal"             # REVIEW: none | light | normal
DEFAULT_DIRECTNESS = "gentle"                  # REVIEW: gentle | direct
DEFAULT_CHECKINS = "on"                        # REVIEW: on | off

# In-the-moment ratings: after every raise, plus this share of other turns, at most one random ask per conversation (0024).
RANDOM_RATING_RATE = 1 / 5                     # REVIEW, with docs/study-protocol.md
