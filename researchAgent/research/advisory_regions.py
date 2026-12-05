"""Find the sub-country areas a US State Department travel advisory singles out.

The advisory feed (travel.state.gov) gives one level per country, but the advisory text often names dangerous
areas inside a country, in sentences like:

    Do Not Travel to the Nairobi neighborhoods of Eastleigh and Kibera due to risk of crime and kidnapping.
    Reconsider travel to: Tajikistan's border with Afghanistan due to terrorism.
    Exercise Increased Caution in Phnom Penh due to crime.

`parse_regions` pulls those out with plain regular expressions. No model is used, so nothing can be invented: every
`area` is a span copied from the advisory text, and `source_url` on the advisory points at the full text.

The feed text is untrusted web content (product rule 6, threat model T1). It is only ever matched against these
patterns and copied as a short, cleaned string. It never becomes an instruction.

Known limits (also in README.md):
* Area names are free text ("the Nairobi neighborhoods of Eastleigh and Kibera"), not geocoded or matched to a map.
* Lists after a bare "Do not travel to:" that the feed puts on separate lines are only captured up to the first
  "due to" / "for any reason" or the end of the sentence.
* A sentence that refers back ("Do not travel to these areas") names nothing, so it is skipped.
* English text only (the feed is English).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

MAX_REGIONS = 12        # per advisory; the longest ones list dozens
MAX_AREA_CHARS = 200
MAX_REASON_CHARS = 160

_LEVEL = {"do not travel": "do_not_travel", "reconsider travel": "reconsider", "exercise increased caution": "caution"}

# <directive> [to|in|near|on|along] [:] <area> [due to|because of|for any reason|...|end of sentence]
_DIRECTIVE = re.compile(
    r"\b(do not travel|reconsider travel|exercise increased caution)\s*(?:to|in|near|on|along|within)?\s*:?\s+"
    r"(?P<area>.+?)"
    r"(?:\s+(?:due to|because of|owing to|for any reason|for all reasons|as a result of)\b(?P<reason>[^.]*)|\s*(?:\.\s|\.$|$))",
    re.I,
)
_HIDDEN = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f-\u009f​-‏‪-‮⁠-⁤﻿]")
_BACKREF = re.compile(r"^(these|this|those|that|such|the above|all of the above|any of)\b", re.I)
_GENERIC = re.compile(r"^(areas that|any area|anywhere|all areas|areas off)\b|off the beaten path", re.I)


def _clean(s: str) -> str:
    s = _HIDDEN.sub("", s)
    s = re.sub(r"\s+([,.;:])", r"\1", s)          # the feed writes "terrorism ," with a stray space
    return re.sub(r"\s+", " ", s).strip(" ,;:-")


def _fold(s: str) -> str:
    """Lowercase, accent-free, punctuation-free, single-spaced: for comparing names."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def _is_whole_country(area: str, names: set) -> bool:
    a = _fold(re.sub(r"^(the|mainland)\s+", "", area, flags=re.I))
    return a in names or not a


def parse_regions(text: str, country: str, *, extra_country_names: Optional[list] = None) -> list[dict]:
    """Return [{"level", "area", "reason"}] for areas inside `country` that the advisory text singles out.

    level is "do_not_travel", "reconsider" or "caution" (the same words as the advisory levels). `reason` is the clause
    after "due to", or None. Sentences about the whole country are left out: a sentence is whole-country when its area
    is the country name, or is the same as the advisory's first sentence (its headline), whatever the country is called.
    """
    if not text:
        return []
    text = _clean(text)
    names = {_fold(country)} | {_fold(n) for n in (extra_country_names or [])}
    names.discard("")
    found = list(_DIRECTIVE.finditer(text))
    # The headline is the advisory's opening sentence. Level 1 advisories open with "Exercise normal precaution in X",
    # which is not a directive here, so a first match later in the text is a real area, not a headline.
    headline = (_fold(re.sub(r"^(the|mainland)\s+", "", found[0].group("area"), flags=re.I))
                if found and found[0].start() == 0 else None)
    if headline:
        names.add(headline)
    out, seen = [], set()
    for m in found:
        area = _clean(m.group("area"))
        reason = _clean(m.group("reason") or "") or None
        if not area or _BACKREF.match(area) or _GENERIC.search(area) or _is_whole_country(area, names):
            continue
        if len(area) > MAX_AREA_CHARS:          # a run-on span means the sentence did not end where we expected
            area = area[:MAX_AREA_CHARS].rsplit(" ", 1)[0] + "..."
        key = (m.group(1).lower(), _fold(area))
        if key in seen:
            continue
        seen.add(key)
        out.append({"level": _LEVEL[m.group(1).lower()], "area": area,
                    "reason": (reason[:MAX_REASON_CHARS] if reason else None)})
        if len(out) >= MAX_REGIONS:
            break
    return out


def mentions_place(area: str, place: str) -> bool:
    """True when the area text names `place` (a city), ignoring case and accents. It can still describe only part of
    the city ("the Nairobi neighborhoods of Eastleigh and Kibera"), so show the area text, never just a flag."""
    p = _fold(place)
    return bool(p) and re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", _fold(area) or "") is not None


def short_summary(text: str, limit: int = 300) -> str:
    """The advisory's opening sentences, cut at a sentence end that fits `limit` (never mid-word).

    The summary used to be a blind character cut, which ended mid-word ("...citizens seeking assistance ... KyivAC")
    and read badly in the UI. If even the first sentence is too long, cut at a word and add an ellipsis.
    """
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)          # "war ." from stripped markup -> "war."
    if len(text) <= limit:
        return text
    protected = text.replace("U.S.", "U\u2024S\u2024")      # do not end a sentence at "U.S."
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", protected)
    out = ""
    for sent in sentences:
        nxt = (out + " " + sent).strip()
        if len(nxt) > limit:
            break
        out = nxt
    if not out:
        cut = protected[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:")
        out = cut + "\u2026"
    return out.replace("U\u2024S\u2024", "U.S.")
