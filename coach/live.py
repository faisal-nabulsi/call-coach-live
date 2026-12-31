"""One live call: keeps the conversation, asks Claude at the right moments, and holds what the page shows."""
from __future__ import annotations

import threading
import time

from .brain import Claude, briefing
from .spaces import home
from .talk import PAUSE, Pacer, as_answer, parse_answer, plan_parts, quiet_for, their_turn


def log(line: str) -> None:
    """Times and errors only. Never what anyone said."""
    try:
        path = home() / "log.txt"
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.exists() and path.stat().st_size > 1_000_000:
            path.replace(path.with_suffix(".old.txt"))
        with open(path, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line.replace("\n", " ")[:300] + "\n")
    except OSError:
        pass


class Call:
    """Two Claude sessions follow the call. One answers; the other steps in when they stop talking mid-draft, or when a request
    stalls (Claude's service sometimes takes 10 to 20 s). The newest answer wins, a late old one is dropped."""

    STALL = 3.5              # seconds without an answer before the other session is asked too

    def __init__(self, name: str, notes: str, plan: str, who: str, topic: str, minutes: int, sessions: int = 2, make=Claude) -> None:
        self.name, self.who, self.minutes = name, who or "Them", minutes
        self.plan = plan_parts(plan)
        brief = briefing(notes, plan, who, topic)
        self.lock, self.wake, self.over = threading.Lock(), threading.Event(), False
        self.blocks: list = []
        self.changed_at = self.sound_at = 0.0     # their last new word, and the last sound on their side
        self.started = time.time()
        self.answer: dict | None = None
        self.done: list = []
        self.error = self.note = ""
        self.pool = [{"claude": make(name, brief), "told": 0, "ready": False, "busy": 0.0, "passed": False} for _ in range(sessions)]
        self.pacer, self.seq, self.sent_at = Pacer(), 0, 0.0
        self.firm: int | None = None      # the turn whose draft became the answer

    # ---- words coming in ----
    def heard(self, blocks: list) -> None:
        with self.lock:
            if self.over or not blocks or blocks == self.blocks:
                return
            if not self.blocks:
                self.started = time.time()
            self.blocks, self.changed_at = blocks, time.time()
        self.wake.set()

    def sounded(self) -> None:
        self.sound_at = time.time()

    def quiet(self, now: float) -> float:
        """Caller holds the lock."""
        return quiet_for(now - self.changed_at, now - self.sound_at) if self.changed_at else 0.0

    def transcript(self, blocks: list) -> str:
        return "\n".join(f"{self.name if who == 'You' else who}: {text}" for who, text in blocks)

    # ---- asking Claude ----
    def message(self, s: dict, blocks: list, kind: str) -> str:
        start, turn = their_turn(blocks)
        news = blocks[s["told"]:start]
        out = [f"[Minute {int((time.time() - self.started) / 60) + 1} of {self.minutes}]"]
        if news:
            out.append("SINCE LAST TIME\n" + self.transcript(news))
        with self.lock:
            a = self.answer
        if a:
            out.append(f"ON THE SCREEN NOW\nTHEY: {'Asked' if a['asked'] else 'Said'}: {a['they']}\nSAY: {a['say']}\nASK: {a['ask'] or '-'}")
        out.append(f"{self.who.upper()}'S WHOLE TURN SO FAR ({'still talking' if kind == 'draft' else f'just finished, {self.name} is up'})\n{turn}")
        s["told"] = max(s["told"], start)
        return "\n\n".join(out)

    def show(self, text: str, whole: bool, kind: str, seq: int, turn: int) -> None:
        a = parse_answer(text)
        if not a.get("SAY") or not (whole or a["seen"][-1] not in ("THEY", "SAY")):      # half a sentence helps nobody
            return
        with self.lock:
            old = self.answer
            if self.over or (old and old["seq"] > seq):
                return
            if not whole and old and old["turn"] == turn and old["seq"] != seq:
                return                                         # don't rewrite the screen word by word while it is being read
            if not whole:                                      # the line still being written waits until it is finished
                a.pop(a["seen"][-1], None)
            self.answer = {**as_answer(a), "turn": turn, "draft": kind == "draft" and self.firm != turn, "seq": seq}
            if whole and isinstance(a.get("DONE"), list):
                self.done = sorted(set(self.done) | {n for n in a["DONE"] if n <= len(self.plan["questions"])})

    def reply(self, s: dict, blocks: list, kind: str, seq: int) -> None:
        turn, asked = their_turn(blocks)[0], time.time()
        try:
            text = s["claude"].ask(self.message(s, blocks, kind), on_text=lambda t: self.show(t, False, kind, seq, turn))
            self.show(text, True, kind, seq, turn)
            with self.lock:
                self.error = ""
            log(f"{kind} answered in {time.time() - asked:.1f}s")
            s["busy"] = 0.0
        except (RuntimeError, OSError) as e:
            if self.over:
                return
            log(f"{kind} failed: {e}")
            s["ready"] = False
            self.revive(s)

    def revive(self, s: dict) -> None:
        for wait in (0, 3, 8, 20, 30, 30):
            time.sleep(wait)
            if self.over:
                return
            with self.lock:
                blocks = [list(b) for b in self.blocks]
            try:
                s["claude"].start("THE CALL SO FAR\n" + self.transcript(blocks) + "\n\n" if blocks else "")
                if self.over:
                    s["claude"].stop()
                    return
                s["told"], s["busy"], s["ready"] = (max(0, their_turn(blocks)[0]) if blocks else 0), 0.0, True
                with self.lock:
                    self.error = ""
                self.wake.set()
                return
            except (RuntimeError, OSError) as e:
                log(f"start failed: {e}")
                if not any(x["ready"] for x in self.pool):
                    with self.lock:
                        self.error = "The coach can't reach Claude right now. It keeps trying. Your plan is still below."

    def step(self, now: float) -> str:
        """One look at the call. Returns what it did, for the tests."""
        with self.lock:
            blocks = [list(b) for b in self.blocks]
            quiet = self.quiet(now)
        s = next((x for x in self.pool if x["ready"] and not x["busy"]), None)
        waiting = [x for x in self.pool if x["busy"] and not x["passed"]]
        stuck = [x for x in waiting if now - x["busy"] >= self.STALL]
        if s and stuck:                                        # let the other session answer instead
            for x in stuck:
                x["passed"] = True
                waiting.remove(x)
            self.pacer.unsend()
            log("a request is stuck, asking the other session")
        busy = s is None or (bool(waiting) and quiet < PAUSE)  # one draft at a time while they talk
        kind = self.pacer.decide(blocks, quiet, busy, now - self.sent_at)
        if kind == "keep":                                     # the draft is the answer, on screen or about to be
            with self.lock:
                self.firm = self.pacer.turn
                if self.answer and self.answer["turn"] == self.firm:
                    self.answer["draft"] = False
        elif kind:
            self.pacer.sent(blocks, kind)
            self.firm = None
            self.seq, self.sent_at, s["busy"], s["passed"] = self.seq + 1, now, now, False
            threading.Thread(target=self.reply, args=(s, blocks, kind, self.seq), daemon=True).start()
        return kind

    def run(self) -> None:
        for s in self.pool:
            threading.Thread(target=self.revive, args=(s,), daemon=True).start()
        while not self.over:
            self.wake.wait(0.15)
            self.wake.clear()
            self.step(time.time())

    def stop(self) -> None:
        with self.lock:
            self.over = True
        self.wake.set()
        for s in self.pool:
            s["claude"].stop()

    # ---- what the page shows ----
    def view(self) -> dict:
        now = time.time()
        with self.lock:
            blocks, a = self.blocks, self.answer
            turn, _ = their_turn(blocks)
            return {"ready": any(s["ready"] for s in self.pool), "over": self.over, "answer": a, "error": self.error, "note": self.note,
                    "who": self.who, "talking": bool(blocks) and blocks[-1][0] != "You" and self.quiet(now) < PAUSE,
                    "quiet": round(now - self.changed_at, 1) if self.changed_at else None,
                    "stale": bool(a) and turn not in (-1, a["turn"]), "tail": blocks[-4:], "plan": self.plan, "done": self.done,
                    "seconds": int(now - self.started) if blocks else 0, "minutes": self.minutes}
