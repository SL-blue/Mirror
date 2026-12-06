"""The presentation's week demo (Sam's gym week) runs, and its story ends where the slides say it does."""

from src import clock
from src.contract import ConversationState, ReactionKind
from demos import week as week_demo
from src.understanding import agenda, hypotheses, store
from src.understanding.service import Understanding


def test_the_week_demo_runs_and_ends_as_expected(tmp_path, capsys):
    week_demo.run(str(tmp_path))
    out = capsys.readouterr().out
    wednesday = out.split("WEDNESDAY")[1].split("THURSDAY")[0]
    assert "REFUSED" in wednesday and "say-so" in wednesday          # his say-so alone doesn't retract

    conn = store.open_participant(week_demo.PID, tmp_path)
    try:
        by_statement = {h.statement: h for h in hypotheses.list_hypotheses(conn)}
        closed = {a.description: agenda.status_of(conn, a.id) for a in agenda.list_items(conn)}
    finally:
        conn.close()

    harsh = by_statement[week_demo.HARSH]                             # Monday: tender, held low
    assert (harsh.status, harsh.confidence) == ("active", 1) and harsh.sensitivity is not None

    old, new = by_statement[week_demo.EVENING], by_statement[week_demo.LATE_CLASS]
    assert old.status == "superseded" and old.superseded_by == new.id  # Friday: replaced, not deleted
    assert '"Wednesdays I have late classes, not work."' in old.basis  # Wednesday: his words are evidence
    assert '"Kind of. Monday I was also just not feeling it."' in old.basis   # Tuesday: partly
    assert (old.confidence, new.confidence) == (1, 2)                 # the better guess starts at 2
    assert new.sensitivity is None and "ep_7" in new.supporting_evidence

    assert closed["Ask how the evening workout went"] == "done"      # Thursday: due, then marked done
    mirror = Understanding(tmp_path)
    state = ConversationState(participant_id=week_demo.PID, conversation_id="c_x", current_message="hi",
                              now=clock.now())
    [late] = [i for i in mirror.get_relevant_context(state).items if i.kind == "hypothesis" and i.id == new.id]
    assert [r.reaction for r in late.times_raised] == [ReactionKind.PARTLY]   # Tuesday's raise is inherited
    due = [a.description for a in mirror.get_due_agenda(week_demo.PID, clock.now())]
    assert due == ["Check how the twice-a-day gym plan is going"]     # Friday: the persistent item
