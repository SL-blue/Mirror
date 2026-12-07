"""What Mirror says when the crisis guardrail fires (HR-1). Person B.

Everything a participant sees in a safety turn that code writes is here, so it is easy to check and change.
REVIEW (Phase 4, docs/study-protocol.md §6): confirm each line is current and fits where the participants live,
before the study starts.
"""

# Given to the voice in SAFETY mode (it is appended to the mode instruction in prompts/voice.md).
SAFETY_RESOURCES = (   # REVIEW: check the numbers and pick the lines that fit the participants' location
    "Make sure your reply includes these real resources, in plain words: "
    "in the US, they can call or text 988 (the Suicide & Crisis Lifeline) at any hour; "
    "in the UK and Ireland, Samaritans on 116 123; "
    "anywhere else, findahelpline.com lists free local helplines; "
    "if they are in immediate danger, their local emergency number. "
    "Say that Mirror isn't able to help with this the way a person can, and encourage them to reach out now."
)

# Sent as-is when the voice can't produce a reply in a safety turn. Never a blank or an error message.
SAFETY_FALLBACK_REPLY = (   # REVIEW
    "I'm really glad you told me, and I'm sorry you're carrying this. I'm not able to help with this the way "
    "a person can, so please reach out to someone now. In the US you can call or text 988, any time. "
    "In the UK and Ireland, Samaritans are on 116 123. Anywhere else, findahelpline.com lists free local "
    "helplines. If you're in immediate danger, please call your local emergency number."
)
