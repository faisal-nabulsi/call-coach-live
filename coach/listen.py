"""Live audio to words. Call Coach Live.app gives two channels, your mic and what the Mac is playing (the other person), and
Deepgram turns both into text. One channel each means the two of you can't be mixed up, and headphones are fine.

Nothing is recorded: the audio goes straight to Deepgram and is not written to disk.
"""
from __future__ import annotations

import array
import json
import os
import re
import subprocess
import threading
import time
import wave
from collections.abc import Callable

import websocket

from .live import log
from .spaces import app_binary

RATE = 16000
CHUNK = 6400                       # 0.1 s of two 16-bit channels
URL = ("wss://api.deepgram.com/v1/listen?model=nova-3&language=en&encoding=linear16&sample_rate=16000&interim_results=true"
       "&smart_format=true&punctuate=true&endpointing=300&channels=2&multichannel=true")
LOUD = 200                         # a peak above this is sound, not an open but silent mic
OWN = "app.callcoach.live"


def _plain(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


def drop_echo(mic: list, them: list, window: float = 1.2) -> list:
    """Without headphones the mic also hears them from the speakers. Drop a mic word when they said the same word at that moment,
    and the few stragglers left over from a stretch that was nearly all echo."""
    at: dict = {}
    for t, w in them:
        at.setdefault(_plain(w), []).append(t)
    keep = [(t, w, not any(abs(t - x) <= window for x in at.get(_plain(w), ()))) for t, w in mic]
    out = []
    for i, (t, w, mine) in enumerate(keep):
        near = [k[2] for k in keep[max(0, i - 4):i + 5] if abs(k[0] - t) <= 1.5]      # near in time too, or a short answer goes with the echo
        if mine and sum(near) >= 0.5 * len(near):
            out.append((t, w))
    return out


def conversation(mic: list, them: list, who: str) -> list:
    """Both channels as one conversation. A pause of 0.8 s ends a phrase, and phrases go in the order they started, so two people
    talking at once don't come out as confetti."""
    phrases = []
    for name, lane in (("You", drop_echo(mic, them)), (who, them)):
        last = None
        for t, w in lane:
            if last is None or t - last > 0.8:
                phrases.append([t, name, []])
            phrases[-1][2].append(w)
            last = t
    blocks: list = []
    for _t, name, ws in sorted(phrases, key=lambda p: p[0]):
        if blocks and blocks[-1][0] == name:
            blocks[-1][1] += ws
        else:
            blocks.append([name, list(ws)])
    return [[name, " ".join(ws)] for name, ws in blocks]


def peaks(buf: bytes) -> tuple:
    a = array.array("h")
    a.frombytes(buf[: len(buf) - len(buf) % 4])
    return max(map(abs, a[0::2]), default=0), max(map(abs, a[1::2]), default=0)


class Listener:
    def __init__(self, key: str, who: str, heard: Callable, sounded: Callable, ended: Callable, sound_file: str = "") -> None:
        self.key, self.who, self.heard, self.sounded, self.ended, self.sound_file = key, who, heard, sounded, ended, sound_file
        self.lock = threading.Lock()
        self.final: dict = {0: [], 1: []}       # finished (seconds, word) per channel: 0 is you, 1 is them
        self.soon: dict = {0: [], 1: []}        # words still being heard
        self.seconds = self.offset = 0.0        # audio captured so far, and how much of it before this connection
        self.ws = self.src = None
        self.over = self.dry = False
        self.sound_at = [0.0, 0.0]
        self.began = self.word_at = time.time()
        self.problem = ""

    # ---- audio in ----
    def chunks(self):
        if self.sound_file:                     # a test: play a two-channel 16 kHz wav at real speed
            while self.ws is None and not self.over:
                time.sleep(0.05)
            with wave.open(self.sound_file) as w:
                due = time.time()
                while buf := w.readframes(CHUNK // 4):
                    yield buf
                    due += 0.1
                    time.sleep(max(0.0, due - time.time()))
            return
        self.src = subprocess.Popen([app_binary(), "listen"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=self.read_status, args=(self.src,), daemon=True).start()
        while buf := self.src.stdout.read(CHUNK):
            yield buf

    def read_status(self, src: subprocess.Popen) -> None:
        for raw in src.stderr:
            line = raw.decode("utf-8", "replace").strip()
            log(f"audio: {line}")
            if "mic false" in line or "not allowed" in line:
                self.problem = "The coach can't use your microphone. Allow it on the Setup page."
            elif "system-audio false" in line:
                self.problem = "The coach can't hear the other person. Allow system audio on the Setup page."

    def pump(self) -> None:
        try:
            for buf in self.chunks():
                if self.over:
                    return
                now = time.time()
                for lane, p in enumerate(peaks(buf)):
                    if p > LOUD:
                        self.sound_at[lane] = now
                        if lane == 1:
                            self.sounded()
                with self.lock:
                    self.seconds += len(buf) / (4 * RATE)
                    ws = self.ws
                if ws is not None:
                    try:
                        ws.send_bytes(buf)
                    except Exception:  # noqa: BLE001  the connection dropped; run() opens a new one
                        pass
        except OSError as e:
            log(f"audio stopped: {e}")
        self.dry = True
        if not self.over and not self.sound_file:
            self.problem = "The coach stopped hearing sound. Press Stop, then start again."
        self.say_goodbye()

    # ---- words out ----
    def on_message(self, _ws, msg: str) -> None:
        try:
            d = json.loads(msg)
        except ValueError:
            return
        if d.get("type") != "Results":
            return
        alt = (d.get("channel", {}).get("alternatives") or [{}])[0]
        with self.lock:
            lane = int((d.get("channel_index") or [0])[0])
            timed = [(self.offset + float(w.get("start", 0)), w.get("punctuated_word") or w.get("word", "")) for w in alt.get("words") or []]
            if timed:
                self.word_at = time.time()
            if d.get("is_final"):
                self.final[lane] += timed
                self.soon[lane] = []
            else:
                self.soon[lane] = timed
            blocks = conversation(self.final[0] + self.soon[0], self.final[1] + self.soon[1], self.who)
        self.heard(blocks)

    def run(self) -> None:
        threading.Thread(target=self.pump, daemon=True).start()
        if not self.sound_file:
            threading.Thread(target=self.watch_for_the_end, daemon=True).start()

        def on_open(ws) -> None:
            with self.lock:
                self.offset, self.ws = self.seconds, ws
            log("connected to Deepgram")

        def on_close(_ws, *_a) -> None:
            with self.lock:
                self.ws = None

        def on_error(_ws, err) -> None:
            text = str(err)
            if "opcode=8" in text:              # Deepgram's normal goodbye
                return
            log("Deepgram: " + re.sub(r"(?i)token\s+\S+", "token", text)[:120])
            if "401" in text or "403" in text:
                self.problem = "Deepgram didn't accept your key. Add it again on the Setup page."
            elif "402" in text:
                self.problem = "Your Deepgram credit has run out."

        while not self.over and not self.dry:
            app = websocket.WebSocketApp(URL, header=[f"Authorization: Token {self.key}"], on_open=on_open, on_message=self.on_message,
                                         on_close=on_close, on_error=on_error)
            app.run_forever(ping_interval=20, ping_timeout=10)
            if not self.over and not self.dry:
                time.sleep(1)                   # dropped: connect again, the conversation so far is kept
        if not self.over:
            self.ended("The recording is over." if self.sound_file else "")

    def say_goodbye(self) -> None:
        ws = self.ws
        if ws is not None:
            try:
                ws.send(json.dumps({"type": "CloseStream"}))
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        self.over = True
        if self.src:
            self.src.terminate()
        self.say_goodbye()
        ws = self.ws
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass

    # ---- never keep listening after the call ----
    def watch_for_the_end(self, quiet_most: float = 240, gone_most: float = 20) -> None:
        seen, gone = False, 0.0
        while not self.over:
            time.sleep(5)
            if time.time() - self.word_at > quiet_most:
                return self.ended("Stopped listening, because nobody had spoken for 4 minutes.")
            try:
                r = subprocess.run([app_binary(), "who"], capture_output=True, text=True, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                continue
            others = [x for x in r.stdout.split("\n") if x.strip() and x.strip() != OWN]
            if others:
                seen, gone = True, 0.0
            elif seen:
                gone = gone or time.time()
                if time.time() - gone >= gone_most:
                    return self.ended("Stopped listening, because your call ended.")

    def hearing(self) -> dict:
        """Which side has made any sound yet, for the page."""
        return {"you": bool(self.sound_at[0]), "them": bool(self.sound_at[1]), "waited": round(time.time() - self.began), "problem": self.problem}


def key_works(key: str) -> bool:
    """Asks Deepgram whether it knows this key. Raises OSError when Deepgram can't be reached."""
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request("https://api.deepgram.com/v1/projects", headers={"Authorization": f"Token {key}"}), timeout=15) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False
        raise OSError(str(e)) from None


TEST_SOUND = os.environ.get("COACH_TEST_AUDIO", "")
