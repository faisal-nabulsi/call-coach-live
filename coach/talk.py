"""The conversation, and when to ask for a suggestion. Pure logic, no network.

A "turn" is everything the other person has said since you last really spoke. Your "yeah" and "makes sense" in the middle
don't end it, so a long answer in five pieces is read as one answer.
"""
from __future__ import annotations

import re

PAUSE = 0.7            # quiet seconds that count as "they finished"
DRAFT_WORDS = 14       # this many new words while they're still talking is worth a fresh draft...
DRAFT_GAP = 4.0        # ...but not more often than this, or the screen changes while you are reading it
ASKED_WORDS = 4        # a question gets its draft sooner, so the answer is up when they stop
ASKED_GAP = 2.0
KEEP_WORDS = 3         # they stopped within this many words of the last draft: the draft is already the answer
_NOD = set("""yeah yes yep yup okay ok right sure mm mmhmm mhm hmm uh huh um oh ah wow nice cool great gotcha totally exactly
absolutely definitely interesting true no got it i see makes sense that that's thats for good awesome perfect really""".split())

KEYS = ("THEY", "SAY", "FROM", "ADD", "ASK", "WHY", "ALSO", "DONE")


def quiet_for(since_word: float, since_sound: float) -> float:
    """How long they have really been quiet. New words only arrive about once a second, so a gap between words doesn't mean they
    stopped: their sound has to stop too. On a noisy line the sound never stops, and then 2 seconds without a new word counts."""
    return since_word if since_sound >= 0.6 or since_word >= 2.0 else 0.0


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:['’][^\W_]+)*", text)


def is_nod(text: str) -> bool:
    w = [x.lower().replace("’", "'") for x in words(text)]
    return len(w) <= 6 and all(x in _NOD for x in w)


def their_turn(blocks: list) -> tuple[int, str]:
    """(index of the block where their current turn starts, all of it). Text is '' when you spoke last."""
    i, start, parts = len(blocks) - 1, -1, []
    while i >= 0:
        who, text = blocks[i]
        if who == "You":
            if not is_nod(text):
                break
        else:
            parts.insert(0, text)
            start = i
        i -= 1
    return start, " ".join(parts)


class Pacer:
    """Decides, a few times a second, whether to ask for a draft, ask for the final word, or keep what's on screen."""

    def __init__(self) -> None:
        self.turn = -1            # which turn the last request was about
        self.asked_words = 0      # how much of it that request had
        self.asked_text = ""
        self.settled = False      # this turn already has its final answer

    def decide(self, blocks: list, quiet: float, busy: bool, since: float = 99.0) -> str:
        """'' | 'draft' | 'final' | 'keep' (the draft on screen is the answer, no need to ask again).
        quiet: seconds since the last word. since: seconds since the last request."""
        start, text = their_turn(blocks)
        n = len(words(text))
        if n < 2 or is_nod(text):             # "mm-hmm" from them needs no answer
            return ""
        if start != self.turn:
            self.turn, self.asked_words, self.asked_text, self.settled = start, 0, "", False
        if n > self.asked_words + KEEP_WORDS:
            self.settled = False
        if busy or self.settled:
            return ""
        new = n - self.asked_words
        question = "?" in text[len(self.asked_text):] if text.startswith(self.asked_text) else text.rstrip().endswith("?")
        if quiet >= PAUSE:
            if self.asked_words and new <= KEEP_WORDS and not (question and new > 0):
                self.settled = True
                return "keep"
            return "final"
        first = not self.asked_words          # the first draft of a turn comes at once, so something is up early
        if question and new >= ASKED_WORDS and (first or since >= ASKED_GAP):
            return "draft"
        return "draft" if new >= DRAFT_WORDS and (first or since >= DRAFT_GAP) else ""

    def unsend(self) -> None:
        """The last request is stuck, so this turn counts as not asked about yet."""
        self.asked_words, self.asked_text, self.settled = 0, "", False

    def sent(self, blocks: list, kind: str) -> None:
        self.turn, self.asked_text = their_turn(blocks)
        self.asked_words = len(words(self.asked_text))
        self.settled = kind == "final"


def _dash(text: str) -> str:
    return "" if text.strip(" .") in ("", "-", "—", "–", "none", "None") else text


def parse_answer(text: str) -> dict:
    """The coach's lines as a dict, tolerant of a half-written answer. 'seen' lists the keys that have started."""
    out: dict = {"seen": []}
    for line in text.splitlines():
        m = re.match(r"\W*(" + "|".join(KEYS) + r")\W*?:\W*?\s*(.*)$", line.strip())
        if m:
            out["seen"].append(m[1])
            out[m[1]] = m[2].strip().strip("*").strip().strip('"“”').strip()
    if "DONE" in out:
        out["DONE"] = sorted({int(x) for x in re.findall(r"\d+", out["DONE"]) if 0 < int(x) < 20})
    return out


def as_answer(a: dict) -> dict:
    """What the page shows, from parse_answer()."""
    they = a.get("THEY", "")
    asked = bool(re.match(r"asked\b", they, re.I))
    source = _dash(a.get("FROM", ""))
    unknown = bool(re.search(r"\bnot in (?:the |your |my |their )?notes\b", source, re.I))
    return {"asked": asked, "they": re.sub(r"^(asked|said)\s*:\s*", "", they, flags=re.I), "say": a.get("SAY", ""),
            "from": "" if unknown else source, "unknown": asked and unknown,
            "add": [x.strip() for x in _dash(a.get("ADD", "")).split("|") if _dash(x.strip())][:3],
            "ask": _dash(a.get("ASK", "")), "why": _dash(a.get("WHY", "")), "also": _dash(a.get("ALSO", ""))}


# ---- the plan: plain text with four headings, so it can be edited by hand ----

def plan_parts(plan: str) -> dict:
    """{"open": str, "answers": [[question, answer]], "questions": [str], "close": str}"""
    part = {}
    for m in re.finditer(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", plan, re.M | re.S):
        part[m[1].strip().lower()] = m[2].strip()
    def find(*names: str) -> str:
        return next((v for k, v in part.items() if any(k.startswith(n) for n in names)), "")
    answers = [[q.strip(), re.sub(r"\s+", " ", a).strip()]
               for q, a in re.findall(r"^Q:\s*(.+?)\n+A:\s*(.+?)(?=^Q:|\Z)", find("if they ask"), re.M | re.S)]
    asks = [re.sub(r"\s+", " ", m).strip().strip('"“”') for m in re.findall(r"^\s*\d+[.)]\s+(.+)$", find("ask them"), re.M)]
    return {"open": re.sub(r"\s+", " ", find("open")).strip('"“”'), "answers": answers, "questions": asks,
            "close": re.sub(r"\s+", " ", find("close")).strip('"“”')}
