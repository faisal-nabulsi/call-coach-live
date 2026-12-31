"""Private spaces. A space is one folder on this Mac that holds what the coach may know for one kind of call.

  <home>/spaces/<id>/space.json     name, about you, things never to bring up
  <home>/spaces/<id>/files/         the files you added, exactly as they were
  <home>/spaces/<id>/text/          the words read out of them (this is what Claude gets)
  <home>/spaces/<id>/plan.json      the plan for the next call
  <home>/spaces/<id>/calls/         calls you chose to keep

The folder sits in ~/Library/Application Support, outside the code, so git can never pick it up. A call reads one space and
nothing else: ids are checked, names are cleaned, and links that point out of the folder are ignored.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

MAX_FILE = 15 * 1024 * 1024
MAX_WORDS_OUT = 45_000          # characters of a space that go to Claude for one call, about 11,000 tokens
PLAIN = (".txt", ".md", ".markdown", ".csv", ".json", ".vtt", ".srt")
WORDY = (".docx", ".doc", ".rtf", ".odt", ".html", ".htm")
KINDS = PLAIN + WORDY + (".pdf",)


saving = threading.RLock()       # two edits can arrive at the same moment; each one reads, changes and writes on its own


class Problem(Exception):
    """Something the person can fix. The message goes on the page as it is."""


def home() -> Path:
    return Path(os.environ.get("COACH_HOME") or Path.home() / "Library/Application Support/Call Coach Live")


def app_binary() -> str:
    return os.environ.get("COACH_APP") or str(Path.home() / "Applications/Call Coach Live.app/Contents/MacOS/Call Coach Live")


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_json(path: Path, fallback):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return fallback


def clean_name(name: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f/\\:]", " ", os.path.basename(name.replace("\\", "/"))).strip().lstrip(".").strip()
    stem, ext = os.path.splitext(name)
    if ext.lower() not in KINDS or not stem:
        raise Problem("The coach can read PDF, Word, text, Markdown, web page and CSV files.")
    return stem[:100] + ext.lower()


def read_words(path: Path) -> str:
    """The text of a file. Nothing in the file is run: PDFs go through macOS's PDFKit, Word files through textutil."""
    ext = path.suffix.lower()
    if ext in PLAIN:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    else:
        cmd = [app_binary(), "text", str(path)] if ext == ".pdf" else ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(path)]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            raise Problem(f"Couldn't read {path.name}.") from None
        text = r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
    text = re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", ""))
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()
    if len(re.findall(r"\w+", text)) < 3:
        raise Problem(f"There are no words to read in {path.name}. If it's a scan or a photo, paste the text into About you instead.")
    return text


def trash(path: Path) -> None:
    """To the Trash, so a wrong click can be undone."""
    r = subprocess.run([app_binary(), "trash", str(path)], capture_output=True, timeout=20)
    if r.returncode != 0:
        raise Problem("Couldn't move that to the Trash.")


class Space:
    def __init__(self, sid: str) -> None:
        if not re.fullmatch(r"[0-9a-f]{8}", sid or ""):
            raise Problem("There's no space like that.")
        self.id, self.dir = sid, home() / "spaces" / sid
        if not (self.dir / "space.json").is_file() or self.dir.is_symlink():
            raise Problem("There's no space like that.")

    # ---- what's in it ----
    @property
    def info(self) -> dict:
        d = read_json(self.dir / "space.json", {})
        return {"name": str(d.get("name", "Space")), "about": str(d.get("about", "")), "never": str(d.get("never", ""))}

    def update(self, body: dict) -> None:
        with saving:
            d = {**read_json(self.dir / "space.json", {}), **self.info}
            for key, most in (("name", 60), ("about", 20_000), ("never", 5_000)):
                if isinstance(body.get(key), str):
                    d[key] = body[key].strip()[:most]
            if not d["name"]:
                raise Problem("Give the space a name.")
            write_json(self.dir / "space.json", d)

    def texts(self) -> list:
        """[(file name, words)] for real files only, oldest first."""
        out = []
        for p in sorted((self.dir / "files").glob("*"), key=lambda p: p.stat().st_mtime if p.is_file() else 0):
            t = self.dir / "text" / (p.name + ".txt")
            if p.is_file() and not p.is_symlink() and t.is_file() and not t.is_symlink():
                out.append((p.name, t.read_text()))
        return out

    def add_file(self, name: str, data: bytes) -> str:
        name = clean_name(name)
        if not data:
            raise Problem(f"{name} is empty.")
        if len(data) > MAX_FILE:
            raise Problem(f"{name} is over 15 MB. Try a smaller file.")
        files, texts = self.dir / "files", self.dir / "text"
        for d in (files, texts):
            d.mkdir(mode=0o700, exist_ok=True)
        tmp = self.dir / ("incoming-" + secrets.token_hex(4) + os.path.splitext(name)[1])
        try:
            tmp.write_bytes(data)
            os.chmod(tmp, 0o600)
            try:
                text = read_words(tmp)
            except Problem as e:
                raise Problem(str(e).replace(tmp.name, name)) from None
            (texts / (name + ".txt")).write_text(text)
            os.chmod(texts / (name + ".txt"), 0o600)
            os.replace(tmp, files / name)
        finally:
            tmp.unlink(missing_ok=True)
        return name

    def drop_file(self, name: str) -> None:
        name = clean_name(name)
        p = self.dir / "files" / name
        if not p.is_file():
            raise Problem("That file is already gone.")
        trash(p)
        t = self.dir / "text" / (name + ".txt")
        if t.exists():
            t.unlink()

    def context(self) -> tuple[str, dict]:
        """(everything Claude may know, {file name: share of it that fits, 0 to 1}). About you comes first, then the files.
        When it's too long, every file gives up the same share, so none is dropped without a word."""
        info, texts = self.info, self.texts()
        head = ("ABOUT THEM, IN THEIR OWN WORDS\n" + info["about"]) if info["about"] else ""
        room, total = max(0, MAX_WORDS_OUT - len(head)), sum(len(t) for _n, t in texts)
        share = 1.0 if total <= room else room / total
        parts = [head] if head else []
        for name, t in texts:
            parts.append(f"FILE: {name}\n" + (t if share == 1.0 else t[: int(len(t) * share)] + "\n[the rest didn't fit]"))
        if info["never"]:
            parts.append("PRIVATE: NEVER BRING UP, HINT AT OR CONFIRM ANY OF THIS ON THE CALL\n" + info["never"])
        return "\n\n".join(parts), {name: share for name, _t in texts}

    # ---- the plan and kept calls ----
    @property
    def plan(self) -> dict:
        d = read_json(self.dir / "plan.json", {})
        return {"who": str(d.get("who", "")), "topic": str(d.get("topic", "")), "minutes": int(d.get("minutes", 30)), "text": str(d.get("text", ""))}

    def save_plan(self, **new) -> None:
        with saving:
            write_json(self.dir / "plan.json", {**self.plan, **new})

    def calls(self) -> list:
        out = []
        for p in sorted((self.dir / "calls").glob("*.json"), reverse=True):
            d = read_json(p, {})
            out.append({"id": p.stem, "who": d.get("who", ""), "when": d.get("when", ""), "minutes": d.get("minutes", 0)})
        return out

    def call_path(self, cid: str) -> Path:
        p = self.dir / "calls" / f"{cid}.json"
        if not re.fullmatch(r"\d{8}-\d{6}", cid or "") or not p.is_file():
            raise Problem("That call is already gone.")
        return p

    def keep_call(self, who: str, blocks: list, started: float) -> None:
        write_json(self.dir / "calls" / (time.strftime("%Y%m%d-%H%M%S", time.localtime(started)) + ".json"),
                   {"who": who, "when": time.strftime("%B %-d, %-I:%M %p", time.localtime(started)),
                    "minutes": max(1, round((time.time() - started) / 60)), "blocks": blocks})

    def view(self) -> dict:
        _text, share = self.context()
        return {"id": self.id, **self.info, "plan": self.plan, "calls": self.calls(),
                "files": [{"name": n, "words": len(re.findall(r"\w+", t)), "share": round(share[n], 2)} for n, t in self.texts()]}


def create(name: str) -> Space:
    name = " ".join(str(name).split())[:60]
    if not name:
        raise Problem("Give the space a name.")
    sid = secrets.token_hex(4)
    write_json(home() / "spaces" / sid / "space.json", {"name": name, "about": "", "never": "", "made": time.time()})
    os.chmod(home() / "spaces" / sid, 0o700)
    return Space(sid)


def everything() -> list:
    out = []
    for p in (home() / "spaces").glob("*/space.json"):
        try:
            s = Space(p.parent.name)
        except Problem:
            continue
        out.append((read_json(p, {}).get("made", 0), {"id": s.id, "name": s.info["name"], "files": len(s.texts()), "calls": len(s.calls())}))
    return [d for _t, d in sorted(out, key=lambda x: x[0])]


def remove(sid: str) -> None:
    trash(Space(sid).dir)


def wipe_leftovers() -> None:
    """Half-finished uploads from a crash."""
    for p in [*(home() / "spaces").glob("*/incoming-*"), *(home() / "spaces").glob("*/*.new")]:
        p.unlink() if p.is_file() else shutil.rmtree(p, ignore_errors=True)
