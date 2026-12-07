"""E-033: interaction preferences change what Mirror says, never what it believes (CLAUDE.md principle 1).
Against the real Understanding (FakeLLM), whose tables share the participant file with the preferences."""

from datetime import timedelta

from src import clock
from src.contract import ConversationState
from src.interaction import store
from tests.fixtures.seed_real import seed_persona


def _context(seeded):
    return seeded.mirror.get_relevant_context(ConversationState(
        participant_id=seeded.participant_id, conversation_id="c_prefs", current_message="hi", now=clock.now()))


def test_e033_changing_every_preference_leaves_the_beliefs_unchanged(tmp_path):
    seeded = seed_persona("P1", tmp_path)
    clock.advance(timedelta(hours=1))
    before = _context(seeded)
    conn = store.open_participant(seeded.participant_id, tmp_path)
    try:
        for change in ({"interpretations": "none"}, {"directness": "direct"}, {"checkins": "off"},
                       {"interpretations": "light"}):
            store.set_preferences(conn, seeded.participant_id, **change)
        rows = conn.execute("SELECT field, new FROM preference_change ORDER BY rowid").fetchall()
    finally:
        conn.close()
    assert _context(seeded) == before
    # the first save logs every field; each later save logs only what changed
    assert [tuple(r) for r in rows] == [("interpretations", "none"), ("directness", "gentle"), ("checkins", "on"),
                                        ("directness", "direct"), ("checkins", "off"), ("interpretations", "light")]
