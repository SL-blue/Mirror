"""The FastAPI app: chat routes and the plain web page. Person B.

    uvicorn src.api.app:app            # serves the API under /api and the chat page at /

No authentication yet (Phase 4 adds the consent gate; auth stays basic for the prototype). Responses never carry
belief ids, statements, modes' reasons or anything the director held: the page sees only the reply.
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.interaction import background, store
from src.interaction.turn import MAX_MESSAGE_CHARS, TurnDeps, handle_turn, new_conversation_id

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
                    director_llm=models.director_llm(), voice_llm=models.voice_llm())


class TurnIn(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class TurnOut(BaseModel):
    reply: str
    turn_index: int


class ConversationOut(BaseModel):
    conversation_id: str


class TurnView(BaseModel):
    turn_index: int
    user_text: str | None
    assistant_text: str
    at: str


class ConversationView(BaseModel):
    conversation_id: str
    turns: list[TurnView]


def _check_ids(participant_id: str, conversation_id: str | None = None) -> None:
    if not PARTICIPANT_ID.match(participant_id):
        raise HTTPException(404, "unknown participant")
    if conversation_id is not None and not CONVERSATION_ID.match(conversation_id):
        raise HTTPException(404, "unknown conversation")


def _open(participant_id: str, deps: TurnDeps):
    try:
        return store.open_participant(participant_id, deps.data_dir)
    except LookupError:
        raise HTTPException(404, "unknown participant") from None


def create_app(deps_factory: Callable[[], TurnDeps] = default_deps) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        # On shutdown, let queued background work finish (record_observation, record_response with its
        # retries, mark_agenda_done), so a turn already answered is never left half-recorded.
        background.shutdown_shared(wait=True)

    app = FastAPI(title="Mirror", lifespan=lifespan)
    holder: dict[str, TurnDeps] = {}

    def deps() -> TurnDeps:
        if "deps" not in holder:
            holder["deps"] = deps_factory()
        return holder["deps"]

    api = APIRouter(prefix="/api")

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
        return TurnOut(reply=result.reply, turn_index=result.turn_index)

    @api.get("/participants/{participant_id}/conversations/{conversation_id}", response_model=ConversationView)
    def history(participant_id: str, conversation_id: str, d: TurnDeps = Depends(deps)):
        _check_ids(participant_id, conversation_id)
        conn = _open(participant_id, d)
        try:
            turns = store.recent_turns(conn, conversation_id, HISTORY_LIMIT)
        finally:
            conn.close()
        return ConversationView(conversation_id=conversation_id, turns=[
            TurnView(turn_index=t.turn_index, user_text=t.user_text, assistant_text=t.assistant_text,
                     at=t.at.isoformat()) for t in turns])

    app.include_router(api)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    return app


app = create_app()
