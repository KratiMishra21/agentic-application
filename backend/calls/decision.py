"""Classify a candidate's spoken reply as 'yes', 'no' or 'ambiguous'.

Replaces the legacy substring check `_is_yes`, which matched words inside
other words ('ok' in 'book', 'sure' in 'unsure', 'agree' in 'disagree') and
ignored negation ('not okay' -> yes).

Rules, applied in order:
  1. empty text                      -> ambiguous
  2. any hesitation / condition cue  -> ambiguous  ('not sure', 'maybe', 'but', 'if', ...)
  3. any negation                    -> no         ('no', 'not', "don't", 'cannot', ...)
  4. any affirmative word or phrase  -> yes
  5. otherwise                       -> ambiguous

Matching is on whole tokens or whole phrases, never substrings. The caller
decides what to do with 'ambiguous' (ask once more, then flag for a human).
"""
from __future__ import annotations

import re

YES, NO, AMBIGUOUS = "yes", "no", "ambiguous"

# Phrases are checked before single words so that e.g. 'no problem' is not read as 'no'.
_AFFIRMATIVE_PHRASES = [
    "of course", "go ahead", "sounds good", "works for me", "happy to", "no problem",
    "why not", "fine with", "okay with", "ok with", "haan ji",
]
_AMBIGUOUS_PHRASES = [
    "not sure", "let me think", "think about", "call me back", "call back", "look into",
    "kind of", "don't know", "dont know", "do not know", "not certain", "no idea",
    "what is", "how much", "only if", "thank you for watching",
]
_NEGATIVE_PHRASES = ["rather not", "not interested", "no thanks", "no thank you"]

_AMBIGUOUS_WORDS = {
    "maybe", "possibly", "perhaps", "unsure", "depends", "hmm", "hm", "later", "repeat",
    "discuss", "but", "if", "unclear", "pardon", "sorry",
}
_NEGATIVE_WORDS = {
    "no", "not", "nope", "nah", "never", "nahi", "nahin", "cannot", "can't", "cant",
    "don't", "dont", "won't", "wont", "doesn't", "doesnt", "isn't", "isnt", "wouldn't",
    "wouldnt", "decline", "declined", "disagree", "refuse", "reject",
}
_AFFIRMATIVE_WORDS = {
    "yes", "yeah", "yea", "yep", "yup", "sure", "ok", "okay", "okk", "absolutely",
    "definitely", "certainly", "alright", "agree", "agreed", "fine", "proceed",
    "consent", "haan", "accept", "correct",
}


def _normalize(text: str) -> str:
    text = (text or "").lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9'\s]", " ", text)
    return " ".join(text.split())


def _has_phrase(norm: str, phrases: list[str]) -> bool:
    padded = f" {norm} "
    return any(f" {p} " in padded for p in phrases)


def classify_reply(text: str) -> str:
    norm = _normalize(text)
    if not norm:
        return AMBIGUOUS
    tokens = set(norm.split())

    affirmative_phrase = _has_phrase(norm, _AFFIRMATIVE_PHRASES)
    # Remove affirmative phrases that contain a negative-looking word ('no problem')
    # before checking negation.
    stripped = f" {norm} "
    for phrase in _AFFIRMATIVE_PHRASES:
        stripped = stripped.replace(f" {phrase} ", " ")
    stripped_tokens = set(stripped.split())

    if _has_phrase(norm, _AMBIGUOUS_PHRASES) or tokens & _AMBIGUOUS_WORDS:
        return AMBIGUOUS
    if _has_phrase(norm, _NEGATIVE_PHRASES) or stripped_tokens & _NEGATIVE_WORDS:
        return NO
    if affirmative_phrase or tokens & _AFFIRMATIVE_WORDS:
        return YES
    return AMBIGUOUS
