# First real-API run: interaction side

Things the unit tests can't prove, because they never call Claude (`tests/conftest.py`). Check each one by hand on the first run of the director and the voice against the real API, and tick it here with the date and the model. The understanding side's real run is `python -m demos.real_run` (README).

**Status:** not run yet.

## `LLM.converse()` (the voice)
- [ ] A plain reply comes back as text; `ConverseResult.model` names the model that answered (`MIRROR_VOICE_MODEL`).
- [ ] **Tool loop:** a message like "what did I tell you about my advisor meeting?" makes the voice call `recall`. The result goes back in one user message, and the reply uses it (E-070).
- [ ] **Tool rounds:** after 4 rounds of tool calls, the last request sends `tool_choice: none` and the API accepts it together with `tools`.
- [ ] **Check-in opener:** a history that starts with Mirror's check-in message (an assistant message) is accepted. `converse()` puts `(Mirror started this conversation.)` before it as a user message. Check that the API accepts the request, and that the reply reads naturally: it doesn't mention or answer the placeholder.
- [ ] **Empty reply:** if the API ever returns no text (e.g. only a tool call at the last round), `converse()` raises `LLMError` rather than sending the user a blank message. Note what triggered it.
- [ ] The `server-side-fallback` beta and `fallbacks="default"` are accepted on `messages.create` with tools.
- [ ] `output_config.effort` from `MIRROR_VOICE_EFFORT` is accepted.

## The director
- [ ] `prompts/director.md` returns a valid `DirectorDecision` through structured outputs with `MIRROR_DIRECTOR_MODEL`.
- [ ] `validate_against_candidates` problems that show up on real output are logged in `director_log.validation_problems`. Note any kind that appears often: it points to a prompt fix.

## HR-10 on real prompts
- [ ] `find_hr10_leaks(system, user, held)` is empty on every turn's code-built voice prompt.
