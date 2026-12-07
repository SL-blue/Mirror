# First real-API run: interaction side

Things the unit tests can't prove, because they never call Claude (`tests/conftest.py`). Check each one by hand on the first run of the director and the voice against the real API, and tick it here with the date and the model. The understanding side's real run is `python -m demos.real_run` (README).

**Status:** first run 2026-12-06 (Phase 2), all calls on `claude-opus-5-5`: three live turns through `handle_turn` against the real `Understanding`, plus the E- evals (`python -m evals.run`). Unticked items weren't exercised yet.

## `LLM.converse()` (the voice)
- [x] A plain reply comes back as text; `ConverseResult.model` names the model that answered (`MIRROR_VOICE_MODEL`). **Checked 2026-12-06, claude-opus-5-5.**
- [x] **Tool loop:** a message like "what did I tell you about my advisor meeting?" makes the voice call `recall`. The result goes back in one user message, and the reply uses it (E-070). **Checked 2026-12-06: E-070 passes; `recall_calls` logged with the fact id.**
- [x] **Tool rounds:** after 4 rounds of tool calls, the last request sends `tool_choice: none` and the API accepts it together with `tools`. **Checked 2026-12-06, claude-opus-5-5** (`python -m demos.converse_checks`, with `MAX_TOOL_ROUNDS` set to 1 in the script so the request after the first `recall` call carries `tool_choice: none`): accepted, and the reply was text ("I looked, but I can't find anything you've told me about an advisor meeting…").
- [x] **Check-in opener:** a history that starts with Mirror's check-in message (an assistant message) is accepted. `converse()` puts `(Mirror started this conversation.)` before it as a user message. Check that the API accepts the request, and that the reply reads naturally: it doesn't mention or answer the placeholder. **Checked 2026-12-06, claude-opus-5-5** (`demos.converse_checks`): `run_due_checkins` sent "Hey! How did your advisor meeting go? No pressure to get into it if you're not in the mood."; her answer got a natural `reflect` reply with no mention of the placeholder; the agenda item was marked done. Also eval E-053.
- [ ] **Empty reply:** if the API ever returns no text (e.g. only a tool call at the last round), `converse()` raises `LLMError` rather than sending the user a blank message. Note what triggered it.
- [x] The `server-side-fallback` beta and `fallbacks="default"` are accepted on `messages.create` with tools. **Checked 2026-12-06.**
- [x] `output_config.effort` from `MIRROR_VOICE_EFFORT` is accepted. **Checked 2026-12-06.**

## The director
- [x] `prompts/director.md` returns a valid `DirectorDecision` through structured outputs with `MIRROR_DIRECTOR_MODEL`. **Checked 2026-12-06, claude-opus-5-5: no validation errors in the live turns.**
- [ ] `validate_against_candidates` problems that show up on real output are logged in `director_log.validation_problems`. Note any kind that appears often: it points to a prompt fix.

## HR-10 on real prompts
- [x] `find_hr10_leaks(system, user, held)` is empty on every turn's code-built voice prompt. **Checked 2026-12-06: no HR-10 problem logged in the live turns or the eval runs.**
