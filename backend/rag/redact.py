"""Identity redaction before screening.

The candidate's name (as entered on the application form) and gendered pronouns are
replaced with neutral tokens before the resume is embedded and sent to the LLM, so
that the screening score cannot depend on them. Measured effect: results/fairness/
redaction_summary.json (backend/eval/screening/redaction_eval.py).

Only the scoring copy of the text is redacted; the stored resume is unchanged, so HR
still sees the original.
"""
from __future__ import annotations

import re

# The name is deleted, not replaced: with a placeholder word ("Candidate") the token
# itself shifted scores (30/600 threshold flips vs. a name-free resume; see
# results/fairness/redaction_summary_placeholder_variant.json).
PLACEHOLDER = ""
_PRONOUNS = {
    "he": "they", "she": "they", "him": "them", "his": "their", "her": "their",
    "hers": "theirs", "himself": "themself", "herself": "themself",
}
_TITLES = re.compile(r"\b(?:mr|mrs|ms|miss|mx)\.?\s+(?=[A-Z])", re.IGNORECASE)
_MIN_PART = 3  # skip initials and very short name parts (avoid deleting ordinary words)


def redact_identity(text: str, name: str | None) -> str:
    if not text:
        return text
    out = _TITLES.sub("", text)  # before the name, so "Ms. <name>" leaves no title behind
    if name and name.strip():
        parts = [p for p in re.split(r"\s+", name.strip()) if p]
        full = r"\b" + r"\s+".join(map(re.escape, parts)) + r"\b"
        out = re.sub(full, PLACEHOLDER, out, flags=re.IGNORECASE)
        for p in parts:
            if len(p) >= _MIN_PART:
                out = re.sub(r"\b" + re.escape(p) + r"\b", PLACEHOLDER, out, flags=re.IGNORECASE)

    def pron(m: re.Match) -> str:
        w = m.group(0)
        r = _PRONOUNS[w.lower()]
        return r.capitalize() if w[0].isupper() else r
    return re.sub(r"\b(?:" + "|".join(_PRONOUNS) + r")\b", pron, out, flags=re.IGNORECASE)
