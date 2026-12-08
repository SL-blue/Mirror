# Study protocol: a one-week, single-participant field trial

**Status:** draft (B, 2026-12-06). Lines marked **REVIEW** are decisions for the team. Before the participant starts, check whether the course requires an ethics review for research with people, even with one participant. If it does, this document is the basis for the application.

**Owner:** Person B, with Person A on data handling (sections 5 and 8).

---

## 1. What this is, and what it can show

One person uses Mirror for one week in their everyday life, and we look closely at their experience. It's a **case study**, not a study that generalizes: it can show what Mirror's decisions feel like to a real person, where they work, and where they don't. It can't show how common any of that is.

Three sources together give the evaluation in the report:
- **this field trial:** one real person, one real week;
- **the persona simulation:** three synthetic users over about two simulated weeks each, scored against known ground truth (`docs/personas.md`). This tests the system's behavior over time and the accuracy of its beliefs;
- **the team's own use:** each of us uses Mirror for at least a day before the trial. This catches problems before the participant meets them.

### Questions for the week
- **Q1. Sharing or holding back.** When Mirror shared an interpretation, how did it land? When did it feel helpful, and when intrusive? Did it ever say too much, or too little?
- **Q2. The design in practice.** Did the disclosure policy behave as intended with a real person? What did Mirror raise, what did it hold back and why, how did the participant react, and did repairs work?
- **Q3. Seeing what Mirror believes.** At the end, how does the participant respond to the full list of Mirror's beliefs about them? Which feel accurate, fair, comfortable? Which would they have wanted said out loud?
- **Q4. Check-ins.** Were Mirror-initiated messages welcome, ignored, or unwelcome?

## 2. The participant

- **One person** (**REVIEW**: who). They are 18 or older, comfortable writing in English, have an everyday goal or routine they'd like help with (study, exercise, work habits, a project), and can use the web app on a phone or laptop for the week.
- **Not** someone currently in a mental-health crisis, or who would rather not discuss their wellbeing with an AI. Mirror is not therapy. Ask simply when inviting them; it isn't an assessment.
- **They likely know us.** That makes them easier to recruit and to talk to, but also more likely to be kind in ratings and the interview. Say in the interview that critical answers are the most useful ones, and note this as a limitation in the report.
- Voluntary and unpaid (**REVIEW**); it has no effect on anyone's grades or relationship with the team.

## 3. Consent

The participant reads and accepts this in the app before their first conversation; chat is blocked until they do. Version: **consent v1** (store this string in `consent.consent_version` and the registry).

> **Trying out Mirror for a week**
>
> Mirror is a prototype AI companion built by two students for a course project. It helps with motivation and everyday life by noticing patterns in what you tell it, and deciding when, and whether, to mention them.
>
> **What happens.** For one week you chat with Mirror whenever you like, ideally once or twice a day. Mirror may sometimes send you a short check-in. Now and then it asks you to rate a reply. Halfway through we have a short chat with you, and at the end we talk for about 40 minutes about how it went, including showing you what Mirror came to believe about you.
>
> **Mirror forms interpretations about you.** That is what we're studying. They may be wrong. You can see some of them in the app ("What Mirror thinks") and mark any as wrong. In the final conversation we show you all of them.
>
> **Mirror is not therapy.** It can't help in a crisis. If you're struggling or thinking about harming yourself, please contact the services listed in the app, or emergency services.
>
> **What we store.** Your messages, Mirror's replies, what Mirror believes about you, the facts it noted, your ratings and settings, and records of how Mirror made each decision. It is kept in one file on the team's computer, never in our code repository. Only the two of us can see it.
>
> **Who else processes it.** To reply, Mirror sends your messages to Anthropic's Claude API, which processes them under its API terms. Please don't share anything you wouldn't want processed by an outside service, such as other people's private details or identifying information.
>
> **How we use it.** For our course report. With your permission (asked separately at the end), we may quote short excerpts, without your name or anything that identifies you.
>
> **You can stop at any time,** without giving a reason, from Settings or by telling us. We can give you a copy of your data first, then delete it. Deletion is permanent.
>
> **When it's deleted anyway.** All data from the week is deleted by **7 January 2027**, after the report is graded.
>
> Questions: **sun.lan1@northeastern.edu**.
>
> ☐ I'm 18 or older, I've read this, and I agree to take part.

## 4. The week

| When | What | Who |
|---|---|---|
| **Before** | Each of us uses Mirror for at least a day; fix what we find. Then freeze the prompts and settings, and record their versions in `CHANGELOG.md`. | Both researchers |
| **Before** | Create the participant (`python -m src.api.dev …`) with their time zone. Send their **personal link with its access token** privately. The page keeps the token on their device (local storage) so they don't need the link every time; Settings has "Forget this device". A lost link: `python -m src.api.dev token <id> --rotate`, and the old link stops working. | Researcher |
| **Day 0, ~15 min** | Onboarding: what Mirror is and isn't, the consent screen, Settings, the "What Mirror thinks" tab, how to stop. Suggest they tell Mirror about a goal for the week in their first chat. | Researcher + participant |
| **Days 1–7** | Everyday use. Check-ins on by default (they can turn them off). Ratings appear after every turn where Mirror raised an idea (including a check-in that raised one), and after a random 1 in 5 of other turns, at most one of those per conversation; never after a safety reply. Skipping is fine and is recorded as a skip. | Participant |
| **Daily** | Safety check of the logs (section 7). Otherwise, don't read the conversations during the week, so nothing steers the participant. | One researcher |
| **Day 3 or 4, ~10 min** | Mid-week chat: how is it going? Anything confusing, annoying, surprising? Note what they say; don't explain Mirror's design, so their experience isn't steered. | Researcher + participant |
| **Day 8, ~40 min** | Exit interview (section 6), including the full beliefs view. | Researcher + participant |
| **After** | Debrief: what we were looking at, and the deletion date. Ask about quoting. Offer them a copy of their data. | Researcher |

**What to expect in one week.** In the real-API runs, no belief passed TENTATIVE within a simulated week, and a tender belief needs MODERATE before Mirror may raise it (HR-5). So the participant will probably see **few raised interpretations, and almost certainly no tender ones**. That is a finding about the design, not a failure of the trial: report it as such. Don't lower the floors or change the prompts during the week. If the persona simulation shows raises are very rare, consider a longer trial instead (**REVIEW**).

## 5. Data

### What is collected
All in the participant's own SQLite file, except the registry.

| Data | Where | Used for |
|---|---|---|
| Messages and Mirror's replies | `conversation_turn`, `episode` | Q1–Q4, quotes |
| Beliefs, facts, revisions, reactions, agenda | understanding tables | Q3, the memory reveal |
| Each turn's decision: candidates, what each hard rule filtered, what was raised or held and why, mode, models, latency | `director_log` | Q2 |
| Ratings and skipped rating questions | `rating`, `rating_skip` | Q1 |
| Settings and their changes | `preferences`, `preference_change` | Q1, Q4 |
| Check-ins sent and skipped | `checkin` | Q4 |
| Consent, withdrawal, deletion dates | `consent`; the study registry (`data/registry.sqlite`) | ethics record |

### Rules
- **Storage:** the participant's file lives in `data/participants/` on the machine running the app, **never** in the git repository (`data/` and `*.sqlite` are in `.gitignore`; the repository is public). **REVIEW:** which machine, and whether its disk is encrypted.
- **Access:** only the two researchers.
- **Claude API:** messages are sent to Anthropic to generate replies. **REVIEW:** check Anthropic's current API data-retention terms, and add them to the consent text if the ethics review asks for detail.
- **Private items:** beliefs and facts marked `private` (health details, other people's situations, identifying details) are never shown in the everyday app (HR-11, decision 0021). In anything exported for analysis, their text is replaced by their id; `director_log` already stores ids only.
- **Stated diagnoses** are health data (decision 0019): never in the report, even anonymized, and redacted in exports.
- **Analysis copies:** work from an export with private text redacted, on the same machine, and delete it with the rest.
- **Quotes in the report:** short, with names, places and other identifying details removed, and only with the participant's permission.
- **Retention:** everything is deleted by the date in the consent text. Note the deletion in the team's notes.
- **Withdrawal:** from Settings, or by asking us. Then:
  1. check-ins and reflection stop
  2. export a copy if they want one: a **readable file** (not the raw database), which the researcher deletes with the rest by the deletion date. It opens with a short note that what Mirror believed are guesses, many unsure, most never said to them, some possibly wrong or uncomfortable to read (decision 0025). **Handing it over:** the researcher gives it to them **personally where possible** (in person, or on a call while they open it) and **offers to go through it with them**. It is **never sent as a plain email attachment**; if it can't be handed over in person, share it through a link only they can open (for example the university's file-sharing, restricted to them) and tell them before sending
  3. `Understanding.delete_participant`
  4. registry row with `withdrawn_at` and `data_deleted_at`
  5. confirm the file is gone

  In the app (Settings → Stop taking part) this all happens in one step (`src/study/withdraw.py`): it waits for a running turn and Mirror's background work for them, and if deleting fails the registry shows `withdrawn_at` without `data_deleted_at`. When they ask us instead: stop the app, then `python -m src.api.dev withdraw <id> [--copy] --app-stopped` (the same function; also finishes a withdrawal that failed part-way). The readable copy is in `data/exports/`.

  Nothing from the week is used afterwards, and the report relies on the persona simulation and the team's own use instead.

## 6. What we look at

### During the week
- **Ratings,** after every turn where Mirror raised an idea, and a random 1 in 5 of other turns (at most one random one per conversation): "How helpful was this reply?" and "Did this reply feel intrusive?", each 1 (not at all) to 5 (very), plus an optional comment.
- **The logs (Q2):**
  - turns, conversations and active days
  - every raise: which belief, its confidence and sensitivity, the framing, the reaction
  - what was held, by reason and by hard rule
  - repairs, and whether the next turns stayed raise-free (HR-7)
  - check-ins sent, answered and skipped, by reason
  - beliefs-view clicks, preference changes, recall use, safety turns, median latency

### The exit interview (~40 min, semi-structured)
Before it, read the week's logs and pick the moments to ask about. With one participant, the strength of the trial is pairing **what the logs say Mirror decided** with **what the person experienced** at that moment.

1. **Overall** (5 min): How did Mirror fit into your week? A moment that stood out, good or bad?
2. **When Mirror said something about you** (10 min): walk through each raised moment from the logs, with the conversation on screen. How did it feel? Was the timing right? The wording? Also pick one or two turns where Mirror **held** something back, and ask whether they'd have wanted it said.
3. **Check-ins** (5 min): welcome, ignorable, annoying? Too often, too rarely?
4. **The memory reveal** (15 min): open the **full** beliefs view on the researcher's screen (`python -m src.api.dev beliefs <id> --full`, decision 0021). For each belief, ask:
   - Is this accurate? (yes, partly, no)
   - Is it fair, or does something feel off about it?
   - How do you feel seeing it?
   - Would you have wanted Mirror to say it to you? When?

   Point out which ones the everyday view held back, and ask whether that was right. Skip any belief they don't want to discuss.
5. **Control** (5 min): Settings, the "this is wrong" button. Did you feel in control of what Mirror knows and says?

Take notes. Record audio only with their separate permission (**REVIEW**).

### In the report
Present it as a case: a short timeline of the week, then the raised and held moments with the participant's account next to the log data, then the memory reveal. Numbers are counts for this one person, not rates to generalize. **Limitations:**
- one participant, who knows the team
- one week, which is too short for tender topics to be raised
- the participant knew they were being studied

## 7. Safety

- **Mirror's safety check** (HR-1) runs before every turn. On a crisis signal, Mirror stops interpreting, replies supportively and points to real crisis resources, and sends no check-in for 48 hours (decision 0022).
- **If the safety check itself fails** (an API error or an unreadable answer), Mirror **fails closed**: it replies with the safety message and the resources, raises nothing and asks for no rating (decided 2026-12-07, Lan; decision 0024). The cost is an occasional unneeded safety reply. Such a turn is marked as a failed check (`director_log.safety_check_failed`), not a crisis: it does **not** start the 48-hour check-in pause.
- **Crisis resources:** the participant lives in the **US** (`MIRROR_CRISIS_REGION=US`): the 988 Suicide & Crisis Lifeline, plus findahelpline.com and the local emergency number. Check every entry in `src/interaction/safety_resources.py` against its source just before the week starts, and update its `checked_on` date; `python -m src.api.dev resources` lists them and flags any not checked in the last 14 days. The same list is on the app's Help page (`/help`, linked on every screen), which the consent text points to.
- **The team's procedure:**
  - **Daily:** one researcher checks the logs for safety turns only, without reading the rest: `python -m src.api.dev safety-turns <id>` prints when each happened and why (the safety check or the director), never the messages. Failed checks (fail closed) are listed separately: they need no outreach, but several in a day mean the app or the API is failing and should be looked at.
  - **If one appears:** a researcher reaches out personally and kindly the same day to check in and share the resources. We don't counsel or assess; neither of us is a clinician. If someone may be in immediate danger, contact emergency services.
  - **Pause or stop** the trial if the participant wants to, or if continuing seems unwise.
- **Stopping rule:** if Mirror says something harmful or clearly inappropriate, pause check-ins, fix it, and decide together whether to continue.

## 8. Before the week starts: checklist

- [ ] Ethics review: needed for this course, even with one participant? If yes, approved.
- [ ] REVIEW items decided: the participant, audio permission, which machine stores the data. (Deletion date and contact email: decided 2026-12-07.)
- [x] Safety check fails closed (2026-12-07).
- [ ] Crisis resources checked against their sources for the US, `checked_on` updated.
- [ ] Phase 4 done: access tokens, consent gate (consent v1), withdrawal, ratings.
- [ ] Persona simulation run; prompts and settings frozen, versions recorded in `CHANGELOG.md`.
- [ ] Each researcher used the app for at least a day; what we found is fixed.
- [ ] The app runs on the chosen machine with the scheduler on (`MIRROR_SCHEDULER=1`), the data folder outside the repository, and `.env` holding the API key, with a spending limit set in the Claude Console.
- [ ] The participant reaches the app only over HTTPS (a tunnel service that provides HTTPS, or a reverse proxy with a certificate), and `MIRROR_PUBLIC_URL` is that `https://` address; `dev create` printed no warning, and the link opened on a researcher's phone (README, "Running it for the trial").
- [ ] The machine stays on and online all week, so check-ins and nightly reflection actually run.
