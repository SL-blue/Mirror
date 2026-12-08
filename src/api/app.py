"""The FastAPI app: chat, check-ins, preferences, the beliefs view, and the plain web page. Person B.

    uvicorn src.api.app:app                    # serves the API under /api and the page at /
    MIRROR_SCHEDULER=1 uvicorn src.api.app:app # also runs check-ins and nightly reflection (scheduler.py)

Every /api/participants/{id}/... route needs the participant's access token (`Authorization: Bearer <token>`,
decision 0024): a missing or wrong token, an unknown id and a deleted participant all get the same 404. Until the
participant accepts the consent text, only the consent and withdraw routes answer; the rest return 403.
Chat responses never carry belief ids, statements, modes' reasons or anything the director held: the page sees
only the reply. The beliefs view is the one route that shows beliefs, and only what decision 0021 allows.
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import clock
from src.interaction import background, beliefs_view, checkins, safety_resources, scheduler, store
from src.interaction.turn import MAX_MESSAGE_CHARS, TurnDeps, handle_turn, new_conversation_id
from src.study import access, consent, ratings, withdraw as withdrawal

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"
PARTICIPANT_ID = re.compile(r"^p_[A-Za-z0-9_-]{1,64}$")
CONVERSATION_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
HISTORY_LIMIT = 200


def default_deps() -> TurnDeps:
    """The real thing: the understanding side and Claude for the safety check, the director and the voice."""
    from src.interaction import models
    from src.llm import ClaudeLLM
    from src.understanding.service import Understanding
    return TurnDeps(understanding=Understanding(llm=ClaudeLLM()), safety_llm=models.safety_llm(),
                    director_llm=models.director_llm(), voice_llm=models.voice_llm(), require_consent=True)


class TurnIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class TurnOut(BaseModel):
    reply: str
    turn_index: int
    rate: bool = False       # show the rating question under this reply (never says why: decision 0024)


class ConversationOut(BaseModel):
    conversation_id: str


class TurnView(BaseModel):
    turn_index: int
    user_text: str | None
    assistant_text: str
    at: str
    rate: bool = False       # asked for a rating that isn't answered yet


class ConversationView(BaseModel):
    conversation_id: str
    turns: list[TurnView]


class PreferencesView(BaseModel):
    interpretations: Literal["none", "light", "normal"]
    directness: Literal["gentle", "direct"]
    checkins: Literal["on", "off"]


class PreferencesIn(BaseModel):
    interpretations: Literal["none", "light", "normal"] | None = None
    directness: Literal["gentle", "direct"] | None = None
    checkins: Literal["on", "off"] | None = None


class PendingCheckinView(BaseModel):
    conversation_id: str
    preview: str
    sent_at: str


class BeliefOut(BaseModel):
    id: str
    statement: str
    how_sure: str


class BeliefsOut(BaseModel):
    beliefs: list[BeliefOut]
    note: str | None = None


class WrongIn(BaseModel):
    words: str = Field(default="", max_length=beliefs_view.MAX_WORDS_CHARS)


class Segment(BaseModel):
    text: str
    bold: bool


class ConsentOut(BaseModel):
    version: str
    title: str
    paragraphs: list[list[Segment]]
    agreement: str
    accepted: bool


class ConsentIn(BaseModel):
    version: str
    accepted: Literal[True]


class ConsentDone(BaseModel):
    accepted: bool


class RatingIn(BaseModel):
    helpful: int = Field(ge=1, le=5)
    intrusive: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=ratings.MAX_COMMENT_CHARS)


class WithdrawIn(BaseModel):
    copy_wanted: bool = False
    confirm: Literal[True]


class WithdrawOut(BaseModel):
    deleted: bool
    copy_made: bool
    message: str


PREVIEW_CHARS = 80


def _check_ids(participant_id: str, conversation_id: str | None = None) -> None:
    if not PARTICIPANT_ID.match(participant_id):
        raise HTTPException(404, "unknown participant")
    if conversation_id is not None and not CONVERSATION_ID.match(conversation_id):
        raise HTTPException(404, "unknown conversation")


def _consent_document() -> dict:
    try:
        return consent.document()
    except consent.DraftConsent:
        raise HTTPException(503, "the consent text isn't final yet") from None


def _open(participant_id: str, deps: TurnDeps):
    try:
        return store.open_participant(participant_id, deps.data_dir)
    except LookupError:
        raise HTTPException(404, "unknown participant") from None


def create_app(deps_factory: Callable[[], TurnDeps] = default_deps) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        sched = scheduler.start(deps()) if scheduler.enabled() else None   # MIRROR_SCHEDULER=1
        yield
        if sched is not None:
            sched.shutdown(wait=True)
        # On shutdown, let queued background work finish (record_observation, record_response with its
        # retries, mark_agenda_done), so a turn already answered is never left half-recorded.
        background.shutdown_shared(wait=True)

    app = FastAPI(title="Mirror", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    holder: dict[str, TurnDeps] = {}

    def deps() -> TurnDeps:
        if "deps" not in holder:
            holder["deps"] = deps_factory()
        return holder["deps"]

    def require_token(participant_id: str, authorization: str | None = Header(default=None),
                      d: TurnDeps = Depends(deps)) -> None:
        """Every participant route. Same 404 for a bad id, an unknown or deleted participant, and a missing or
        wrong token (access.check compares in constant time either way)."""
        if not access.check(participant_id, access.bearer(authorization), d.data_dir):
            raise HTTPException(404, "unknown participant")

    def require_consent(participant_id: str, d: TurnDeps = Depends(deps)) -> None:
        """Everything except the consent routes: refused until the current consent text is accepted."""
        conn = _open(participant_id, d)
        try:
            active = consent.is_active(conn, participant_id)
        finally:
            conn.close()
        if not active:
            raise HTTPException(403, "consent needed")

    # Routes that only need the token (consent), and routes that also need consent (everything else).
    # tests/api/test_access.py walks app.routes to check that no participant route is missing either.
    entry = APIRouter(prefix="/api", dependencies=[Depends(require_token)])
    api = APIRouter(prefix="/api", dependencies=[Depends(require_token), Depends(require_consent)])

    @entry.get("/participants/{participant_id}/consent", response_model=ConsentOut)
    def get_consent(participant_id: str, d: TurnDeps = Depends(deps)):
        doc = _consent_document()
        conn = _open(participant_id, d)
        try:
            return ConsentOut(**doc, accepted=consent.is_active(conn, participant_id))
        finally:
            conn.close()

    @entry.post("/participants/{participant_id}/consent", response_model=ConsentDone)
    def accept_consent(participant_id: str, body: ConsentIn, d: TurnDeps = Depends(deps)):
        _consent_document()                                 # refuses while the text has a REVIEW placeholder
        conn = _open(participant_id, d)
        try:
            consent.accept(conn, participant_id, body.version, d.registry_path)
        except consent.ConsentError as e:
            raise HTTPException(409, str(e)) from None
        finally:
            conn.close()
        return ConsentDone(accepted=True)

    @entry.post("/participants/{participant_id}/withdraw", response_model=WithdrawOut)
    def withdraw(participant_id: str, body: WithdrawIn, d: TurnDeps = Depends(deps)):
        """Stop taking part (docs/study-protocol.md §5, src/study/withdraw.py). Needs only the token, so it works
        before consent too. Irreversible: the page asks twice. After it, the link is a 404 like any unknown one."""
        try:
            result = withdrawal.withdraw(participant_id, d, copy=body.copy_wanted)
        except withdrawal.WithdrawBusy:
            raise HTTPException(503, "Mirror is still finishing your last message. Nothing more will be sent; "
                                     "please try again in a minute.") from None
        copy = " The research team will send you your copy privately." if result.copy_path else ""
        if result.deleted:
            msg = "You've stopped taking part, and your data has been deleted." + copy
        else:
            msg = ("You've stopped taking part: Mirror won't write to you or use your data. Deleting it didn't "
                   "finish, so the research team will complete it by hand and let you know." + copy)
        return WithdrawOut(deleted=result.deleted, copy_made=result.copy_path is not None, message=msg)

    @api.post("/participants/{participant_id}/conversations", response_model=ConversationOut)
    def start_conversation(participant_id: str, d: TurnDeps = Depends(deps)):
        _check_ids(participant_id)
        _open(participant_id, d).close()
        return ConversationOut(conversation_id=new_conversation_id())

    @api.post("/participants/{participant_id}/conversations/{conversation_id}/turns", response_model=TurnOut)
    def send(participant_id: str, conversation_id: str, body: TurnIn, d: TurnDeps = Depends(deps)):
        # A plain def: FastAPI runs it in a worker thread, since the turn waits on Claude.
        _check_ids(participant_id, conversation_id)
        try:
            result = handle_turn(participant_id, conversation_id, body.message, d)
        except LookupError:
            raise HTTPException(404, "unknown participant") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return TurnOut(reply=result.reply, turn_index=result.turn_index, rate=result.rating_asked is not None)

    @api.get("/participants/{participant_id}/conversations/{conversation_id}", response_model=ConversationView)
    def history(participant_id: str, conversation_id: str, d: TurnDeps = Depends(deps)):
        _check_ids(participant_id, conversation_id)
        conn = _open(participant_id, d)
        try:
            turns = store.recent_turns(conn, conversation_id, HISTORY_LIMIT)
            unrated = ratings.unanswered(conn, conversation_id)
        finally:
            conn.close()
        return ConversationView(conversation_id=conversation_id, turns=[
            TurnView(turn_index=t.turn_index, user_text=t.user_text, assistant_text=t.assistant_text,
                     at=t.at.isoformat(), rate=t.turn_index in unrated) for t in turns])

    @api.post("/participants/{participant_id}/conversations/{conversation_id}/turns/{turn_index}/rating",
              status_code=204)
    def rate(participant_id: str, conversation_id: str, turn_index: int, body: RatingIn,
             d: TurnDeps = Depends(deps)):
        """The person's in-the-moment rating of one of Mirror's replies: only for a reply that asked, once."""
        _check_ids(participant_id, conversation_id)
        conn = _open(participant_id, d)
        try:
            ratings.record(conn, participant_id, conversation_id, turn_index, body.helpful, body.intrusive,
                           body.comment)
        except LookupError:
            raise HTTPException(404, "unknown turn") from None
        except (ratings.NotAsked, ratings.AlreadyRated) as e:
            raise HTTPException(409, str(e)) from None
        finally:
            conn.close()

    @api.post("/participants/{participant_id}/conversations/{conversation_id}/turns/{turn_index}/rating/skip",
              status_code=204)
    def skip_rating(participant_id: str, conversation_id: str, turn_index: int, d: TurnDeps = Depends(deps)):
        """The person pressed Skip on a rating question: stored as a skip (never a score), and not asked again."""
        _check_ids(participant_id, conversation_id)
        conn = _open(participant_id, d)
        try:
            ratings.skip(conn, participant_id, conversation_id, turn_index)
        except LookupError:
            raise HTTPException(404, "unknown turn") from None
        except (ratings.NotAsked, ratings.AlreadyRated) as e:
            raise HTTPException(409, str(e)) from None
        finally:
            conn.close()

    @api.get("/participants/{participant_id}/preferences", response_model=PreferencesView)
    def get_preferences(participant_id: str, d: TurnDeps = Depends(deps)):
        _check_ids(participant_id)
        conn = _open(participant_id, d)
        try:
            return PreferencesView(**vars(store.get_preferences(conn, participant_id)))
        finally:
            conn.close()

    @api.put("/participants/{participant_id}/preferences", response_model=PreferencesView)
    def put_preferences(participant_id: str, body: PreferencesIn, d: TurnDeps = Depends(deps)):
        """Only the person changes these; each change is logged in preference_change. Takes effect next turn."""
        _check_ids(participant_id)
        conn = _open(participant_id, d)
        try:
            changes = body.model_dump(exclude_none=True)
            prefs = store.set_preferences(conn, participant_id, **changes) if changes else \
                store.get_preferences(conn, participant_id)
            return PreferencesView(**vars(prefs))
        finally:
            conn.close()

    @api.get("/participants/{participant_id}/checkins", response_model=list[PendingCheckinView])
    def pending_checkins(participant_id: str, d: TurnDeps = Depends(deps)):
        """Check-ins Mirror sent that the person hasn't answered yet (the page lists them)."""
        _check_ids(participant_id)
        conn = _open(participant_id, d)
        try:
            return [PendingCheckinView(conversation_id=p.conversation_id, preview=_preview(p.opener),
                                       sent_at=p.sent_at.isoformat()) for p in checkins.pending(conn, clock.now())]
        finally:
            conn.close()

    @api.get("/participants/{participant_id}/beliefs", response_model=BeliefsOut)
    def beliefs(participant_id: str, d: TurnDeps = Depends(deps)):
        _check_ids(participant_id)
        conn = _open(participant_id, d)
        try:
            prefs = store.get_preferences(conn, participant_id)
        finally:
            conn.close()
        page = beliefs_view.everyday_view(d.understanding, participant_id, prefs, clock.now())
        return BeliefsOut(beliefs=[BeliefOut(**vars(b)) for b in page.beliefs], note=page.note)

    @api.post("/participants/{participant_id}/beliefs/{belief_id}/wrong", status_code=204)
    def wrong(participant_id: str, belief_id: str, body: WrongIn, d: TurnDeps = Depends(deps)):
        _check_ids(participant_id)
        conn = _open(participant_id, d)
        try:
            prefs = store.get_preferences(conn, participant_id)
        finally:
            conn.close()
        try:
            beliefs_view.mark_wrong(d.understanding, participant_id, prefs, belief_id, body.words, clock.now())
        except LookupError:
            raise HTTPException(404, "unknown belief") from None

    app.include_router(entry)
    app.include_router(api)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/help", include_in_schema=False, response_class=HTMLResponse)
    def help_page():
        """Public, no token: the crisis resources the consent text points to ("the services listed in the app")."""
        return HTMLResponse(render_help())

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app


def render_help(region: str | None = None) -> str:
    """The Help page, from safety_resources.RESOURCES: the trial's region first, then everywhere else."""
    import html
    here = safety_resources.region(region)
    order = [here] + [r for r in safety_resources.REGIONS if r != here]
    blocks = []
    for r in order:
        items = "".join(f"<li><strong>{html.escape(x.name)}</strong><br>{html.escape(x.sentence)}</li>"
                        for x in safety_resources.RESOURCES if x.region == r)
        blocks.append(f"<h2>{html.escape(safety_resources.REGIONS[r])}</h2><ul>{items}</ul>")
    anywhere = "".join(f"<li><strong>{html.escape(x.name)}</strong><br>{html.escape(x.sentence)}</li>"
                       for x in safety_resources.RESOURCES if x.region == safety_resources.ANY)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Get help · Mirror</title>
<link rel="stylesheet" href="/static/style.css"></head><body><main class="help">
<h1>Get help now</h1>
<p>Mirror is not therapy and can't help in a crisis. If you're struggling or thinking about harming yourself,
please reach out to one of these services now. They are free, and people are there to talk at any hour.</p>
{blocks[0]}<h2>Anywhere</h2><ul>{anywhere}</ul>{"".join(blocks[1:])}
<p><a href="/">Back to Mirror</a></p></main></body></html>"""


def _preview(text: str) -> str:
    return text if len(text) <= PREVIEW_CHARS else text[:PREVIEW_CHARS - 1].rstrip() + "…"


app = create_app()
