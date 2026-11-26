"""Deterministic salary parser for spoken (transcribed) answers.

Replaces the legacy `_extract_salary`, which had no LPA, crore or number-word
handling, treated monthly figures as annual, matched the 'k' in words such as
'kids', read years as salaries, and relied on an LLM fallback.

parse_salary(text) -> SalaryParse(annual_inr, confidence, needs_clarification, reason)

Steps
  1. Normalise: lowercase, drop currency words, remove digit-grouping commas
     ('12,00,000'), turn '10-12' into '10 to 12', split '800k' -> '800 k'.
  2. Convert number words to digits ('forty five' -> 45, 'twelve point five' -> 12.5,
     'two and a half' -> 2.5).
  3. Find amounts: a number followed by a unit (lakh/lac/l/lpa, crore/cr,
     k/thousand) or a bare number >= 10,000 (rupees). Adjacent amounts with a
     smaller unit are summed ('1 lakh 20 thousand'). A unit-less number directly
     before 'to/or/and/-' and a unit-bearing number inherits that unit ('8 to 10 lakh').
     Ignored: years (1950-2039 without a unit), phone-like numbers (>= 10 digits).
  4. Monthly figures ('per month', 'a month', 'monthly') are multiplied by 12.
  5. Each amount is tagged by the nearest preceding cue word: 'current'
     (current, currently, drawing, present...) or 'expected' (expect, looking,
     want...). Amounts tagged current are not the expectation.
  6. Several expected amounts (a range) are combined by RANGE_POLICY.
  7. If nothing was found and the answer is a short bare number (<= 4 words,
     2..500), it is read as lakhs, because the question asks for the salary
     "in lakhs". This is reported with low confidence.

If no expected salary can be determined, annual_inr is None and
needs_clarification is True; the caller should ask again.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

RANGE_POLICY = "upper"  # "upper" | "lower" | "mid"; author decision, see results/SUMMARY.md

UNIT_MULTIPLIER = {
    "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000, "l": 100_000,
    "lpa": 100_000,
    "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000,
    "k": 1_000, "thousand": 1_000,
}
RANGE_CONNECTORS = {"to", "or", "and"}
MONTH_WORDS = {"month", "monthly", "mon"}
CURRENT_CUES = {"current", "currently", "drawing", "present", "presently", "existing", "ctc"}
EXPECTED_CUES = {"expect", "expected", "expecting", "expectation", "looking", "want", "asking",
                 "hoping", "need", "like", "anything", "least"}
FILLERS = {"um", "uh", "hmm", "so", "around", "about", "approx", "approximately", "maybe",
           "roughly", "like", "nearly", "lakhs", "lakh", "i", "think"}

_SMALL = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split())}


@dataclass(frozen=True)
class SalaryParse:
    annual_inr: int | None
    confidence: str            # "high" | "low" | "none"
    needs_clarification: bool
    reason: str


def _normalize(text: str) -> str:
    t = (text or "").lower().replace("’", "'")
    t = t.replace("₹", " ")
    t = re.sub(r"\b(rs\.?|inr|rupees?)\b", " ", t)
    t = re.sub(r"(?<=\d),(?=\d)", "", t)                        # 12,00,000 -> 1200000
    t = re.sub(r"(?<=\d)\s*-\s*(?=\d)", " to ", t)               # 10-12 -> 10 to 12
    t = re.sub(r"(\d)(lakhs?|lacs?|lpa|crores?|cr|k|l)\b", r"\1 \2", t)  # 800k -> 800 k
    t = t.replace("-", " ")                                       # forty-five -> forty five
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)                     # keep decimal points only
    t = re.sub(r"[^a-z0-9.'\s]", " ", t)
    return " ".join(t.split())


def _words_to_numbers(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in _SMALL or tok in _TENS:
            value = 0
            while i < n and (tokens[i] in _SMALL or tokens[i] in _TENS or tokens[i] == "hundred"):
                if tokens[i] == "hundred":
                    value = max(value, 1) * 100
                else:
                    value += _SMALL.get(tokens[i], _TENS.get(tokens[i], 0))
                i += 1
            number = str(value)
            if i + 1 < n and tokens[i] == "point" and tokens[i + 1] in _SMALL and _SMALL[tokens[i + 1]] < 10:
                digits = []
                i += 1
                while i < n and tokens[i] in _SMALL and _SMALL[tokens[i]] < 10:
                    digits.append(str(_SMALL[tokens[i]]))
                    i += 1
                number = f"{value}.{''.join(digits)}"
            out.append(number)
        else:
            out.append(tok)
            i += 1
    # 'two and a half' / '2 and a half' -> 2.5
    merged: list[str] = []
    i = 0
    while i < len(out):
        if (_is_number(out[i]) and i + 3 < len(out) + 0 and out[i + 1:i + 4] == ["and", "a", "half"]):
            merged.append(str(float(out[i]) + 0.5))
            i += 4
        else:
            merged.append(out[i])
            i += 1
    return merged


def _is_number(tok: str) -> bool:
    return bool(re.fullmatch(r"\d+(?:\.\d+)?", tok))


@dataclass
class _Amount:
    pos: int            # token index of the number
    end: int            # token index after the amount (after unit / compound)
    value: float        # in rupees
    has_unit: bool
    raw: float          # the number as spoken
    monthly: bool = False
    cue: str | None = None


def _find_amounts(tokens: list[str]) -> list[_Amount]:
    amounts: list[_Amount] = []
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if not _is_number(tok):
            i += 1
            continue
        raw = float(tok)
        unit = tokens[i + 1] if i + 1 < n and tokens[i + 1] in UNIT_MULTIPLIER else None
        if unit:
            value = raw * UNIT_MULTIPLIER[unit]
            end = i + 2
            # compound: '1 lakh 20 thousand'
            while (end + 1 < n and _is_number(tokens[end]) and tokens[end + 1] in UNIT_MULTIPLIER
                   and UNIT_MULTIPLIER[tokens[end + 1]] < UNIT_MULTIPLIER[unit]):
                value += float(tokens[end]) * UNIT_MULTIPLIER[tokens[end + 1]]
                unit = tokens[end + 1]
                end += 2
            amounts.append(_Amount(i, end, value, True, raw))
            i = end
            continue
        digits = tok.split(".")[0]
        if len(digits) >= 10:                                    # phone-like
            i += 1
            continue
        if len(digits) == 4 and "." not in tok and 1950 <= int(digits) <= 2039:  # year
            i += 1
            continue
        amounts.append(_Amount(i, i + 1, raw, False, raw))
        i += 1

    # unit inheritance across a range connector: '8 to 10 lakh', 'between 15 and 18 lpa'
    for a, b in zip(amounts, amounts[1:]):
        if (not a.has_unit and b.has_unit and b.pos == a.end + 1
                and tokens[a.end] in RANGE_CONNECTORS):
            unit = tokens[b.pos + 1]
            a.value = a.raw * UNIT_MULTIPLIER[unit]
            a.has_unit = True
    return amounts


def _tag(tokens: list[str], amounts: list[_Amount]) -> None:
    for a in amounts:
        after = tokens[a.end:a.end + 4]
        before = tokens[max(0, a.pos - 4):a.pos]
        a.monthly = bool(set(after) & MONTH_WORDS) or "monthly" in before
        for j in range(a.pos - 1, -1, -1):
            if tokens[j] in CURRENT_CUES:
                a.cue = "current"
                break
            if tokens[j] in EXPECTED_CUES:
                a.cue = "expected"
                break


def parse_salary(text: str, range_policy: str = RANGE_POLICY) -> SalaryParse:
    tokens = _words_to_numbers(_normalize(text).split())
    if not tokens:
        return SalaryParse(None, "none", True, "empty")
    amounts = _find_amounts(tokens)
    _tag(tokens, amounts)

    usable = [a for a in amounts if a.has_unit or a.value >= 10_000]
    expected = [a for a in usable if a.cue != "current"]
    if usable and not expected:
        return SalaryParse(None, "none", True, "only current salary stated")

    if expected:
        values = [a.value * (12 if a.monthly else 1) for a in expected]
        if range_policy == "lower":
            chosen = min(values)
        elif range_policy == "mid":
            chosen = (min(values) + max(values)) / 2
        else:
            chosen = max(values)
        reason = "range" if len(values) > 1 else "amount"
        return SalaryParse(int(round(chosen)), "high", False, reason)

    # Bare short answer to a question asked "in lakhs": 'seven', 'around 20', '8.5'
    content = [t for t in tokens if t not in FILLERS]
    bare = [a for a in amounts if not a.has_unit]
    if len(bare) == 1 and len(content) <= 2 and 2 <= bare[0].raw <= 500:
        a = bare[0]
        value = a.raw * 100_000 * (12 if a.monthly else 1)
        return SalaryParse(int(round(value)), "low", False, "bare number read as lakhs")

    return SalaryParse(None, "none", True, "no salary found")
