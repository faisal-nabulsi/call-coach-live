"""What has to be in place before a call: the Claude sign-in, a Deepgram key, and macOS's permission to hear both sides."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time

from .brain import bare_env, claude_path
from .listen import key_works
from .spaces import Problem, app_binary, home, read_json

ITEM = os.environ.get("COACH_KEY_ITEM", "call-coach-live")      # the name of the Keychain entry
USER = os.environ.get("USER", "")
_claude = {"at": 0.0, "state": "missing"}
_asking = threading.Lock()


def claude_state(fresh: float = 5.0) -> str:
    """missing | signed-out | ok"""
    if time.time() - _claude["at"] > fresh:
        state = "missing"
        if claude_path():
            try:
                r = subprocess.run([claude_path(), "auth", "status"], capture_output=True, text=True, timeout=20, env=bare_env())
                state = "ok" if json.loads(r.stdout or "{}").get("loggedIn") else "signed-out"
            except (OSError, ValueError, subprocess.TimeoutExpired):
                state = "signed-out"
        _claude.update(at=time.time(), state=state)
    return _claude["state"]


def has_key() -> bool:
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", USER, "-s", ITEM], capture_output=True)
    return r.returncode == 0


def read_key() -> str:
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-a", USER, "-s", ITEM, "-w"], capture_output=True, text=True)
    if not r.stdout.strip():
        raise Problem("Add your Deepgram key on the Setup page first.")
    return r.stdout.strip()


def save_key(key: str) -> None:
    """Checked with Deepgram, then kept in the Mac's Keychain. It goes in through stdin, so it never shows in the list of running programs."""
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,120}", key):
        raise Problem("That doesn't look like a Deepgram key. Copy the whole key and paste it again.")
    try:
        if not key_works(key):
            raise Problem("Deepgram doesn't know that key. Copy it again, or make a new one.")
    except OSError:
        raise Problem("Couldn't reach Deepgram to check the key. Check your internet and try again.") from None
    r = subprocess.run(["/usr/bin/security", "-i"], input=f'add-generic-password -U -a "{USER}" -s "{ITEM}" -w "{key}"\n', capture_output=True, text=True)
    if r.returncode != 0 or not has_key():
        raise Problem("Couldn't save the key in your Keychain.")


def sound() -> dict:
    d = read_json(home() / "permissions.json", {})
    return {"mic": bool(d.get("mic")), "system": bool(d.get("system_audio")), "asking": _asking.locked()}


def ask_for_sound() -> None:
    """macOS shows its own two questions. The app plays a soft sound until it can hear the Mac, then writes down what was allowed."""
    def ask() -> None:
        with _asking:
            try:
                subprocess.run([app_binary(), "permissions"], capture_output=True, timeout=90, env={**os.environ, "COACH_HOME": str(home())})
            except (OSError, subprocess.TimeoutExpired):
                pass
    if not _asking.locked():
        threading.Thread(target=ask, daemon=True).start()
        time.sleep(0.1)


def state() -> dict:
    s = {"claude": claude_state(), "key": has_key(), "sound": sound()}
    s["ok"] = s["claude"] == "ok" and s["key"] and s["sound"]["mic"] and s["sound"]["system"]
    return s
