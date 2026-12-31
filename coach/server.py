"""The page and its small API, on this Mac only: http://127.0.0.1:8777

Your notes are behind it, so it is locked down: it listens on this Mac only, needs the secret link the menu bar opens, and turns
away requests that come from any other website.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import brain, listen, ready, spaces
from .live import Call, log
from .spaces import Problem, Space

PORT = int(os.environ.get("COACH_PORT", "8777"))
WEB = Path(__file__).resolve().parent.parent / "web"
PAGES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/app.css": ("app.css", "text/css; charset=utf-8")}
POLICY = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"

lock = threading.Lock()
live: dict = {"call": None, "listener": None, "space": None, "keep": False, "practice": False, "saved": False}
writing: dict = {}            # space id -> {"busy": bool, "error": str}


def token() -> str:
    path = spaces.home() / "token"
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(24))
    return path.read_text().strip()


def settings() -> dict:
    return spaces.read_json(spaces.home() / "settings.json", {})


def my_name() -> str:
    return str(settings().get("name") or "") or "the user"


# ---- plans ----

def make_plan(space: Space, body: dict) -> None:
    who, topic = str(body.get("who", "")).strip()[:200], str(body.get("topic", "")).strip()[:4000]
    try:
        minutes = min(240, max(5, int(body.get("minutes") or 30)))
    except (TypeError, ValueError):
        minutes = 30
    space.save_plan(who=who, topic=topic, minutes=minutes)
    if not body.get("write"):
        return
    with lock:
        if writing.get(space.id, {}).get("busy"):
            return
        writing[space.id] = {"busy": True, "error": ""}

    def work() -> None:
        error = ""
        try:
            space.save_plan(text=brain.write_plan(my_name(), space.context()[0], who, topic, minutes))
        except (RuntimeError, OSError) as e:
            error = str(e)
            log("plan failed")
        with lock:
            writing[space.id] = {"busy": False, "error": error}
    threading.Thread(target=work, daemon=True).start()


# ---- the call ----

PRACTICE = ("Hi, thanks for joining me today. So, to start off, could you tell me a little about yourself?",
            "Nice. So, on our side, we're a team of six, and honestly the biggest problem right now is that testing takes three full days.",
            "What's something you've worked on that you're proud of, and what was your part in it?",
            "That's helpful. Do you have any questions for me?")


def start_call(space: Space, keep: bool, practice: bool = False) -> None:
    if not listen.TEST_SOUND:
        s = ready.state()
        if not s["ok"]:
            raise Problem("Finish the Setup page first.")
    key = ready.read_key()
    stop_call()
    p = space.plan
    who = "Coach" if practice else (re.split(r"[,(]| from | at | - ", p["who"])[0].strip()[:40] or "Them")
    call = Call(my_name(), space.context()[0], p["text"], who, p["topic"], p["minutes"])

    def ended(why: str) -> None:
        if why:
            with call.lock:
                call.note = why
        stop_call(call)
    ear = listen.Listener(key, who, call.heard, call.sounded, ended, listen.TEST_SOUND)
    with lock:
        live.update(call=call, listener=ear, space=space, keep=keep and not practice, practice=practice, saved=False)
    threading.Thread(target=call.run, daemon=True).start()
    threading.Thread(target=ear.run, daemon=True).start()
    if practice and not listen.TEST_SOUND:
        threading.Thread(target=play_practice, args=(call, ear), daemon=True).start()
    log("practice started" if practice else "call started")


def play_practice(call: Call, ear: listen.Listener) -> None:
    """The Mac plays the other person out loud. You answer, and see the coach work, with nobody on the line."""
    while not call.over and not any(s["ready"] for s in call.pool):
        time.sleep(0.2)
    for i, line in enumerate(PRACTICE):
        began = time.time()
        while not call.over and i:              # wait until you've answered and stopped, or 20 seconds without a word
            with call.lock:
                mine, quiet = bool(call.blocks) and call.blocks[-1][0] == "You", time.time() - call.changed_at
            if (mine and quiet > 2.5) or (not mine and time.time() - began > 20):
                break
            time.sleep(0.2)
        if call.over:
            return
        subprocess.run(["/usr/bin/say", line], check=False)
    time.sleep(25)
    if not call.over:
        with call.lock:
            call.note = "That's the end of the practice call."
        stop_call(call)


def stop_call(only: Call | None = None) -> None:
    with lock:
        call, ear, space = live["call"], live["listener"], live["space"]
        if call is None or (only is not None and call is not only):
            return
        first, live["saved"] = not live["saved"], True
        keep = live["keep"]
    ear.stop()
    call.stop()
    if first:
        log("call stopped")
        if keep and call.blocks:
            try:
                space.keep_call(call.who, call.blocks, call.started)
            except OSError:
                log("couldn't keep the call")


def live_view() -> dict:
    with lock:
        call, ear, space = live["call"], live["listener"], live["space"]
        practice = live["practice"]
    if call is None:
        return {"none": True}
    v = call.view()
    h = ear.hearing()
    return {**v, "hearing": h, "error": v["error"] or h["problem"], "space": space.id, "practice": practice}


# ---- requests ----

class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "CallCoach", ""

    def log_message(self, *a) -> None:
        pass

    def allowed(self) -> bool:
        """Only this Mac's own page: the right address, no other website behind the request, and the secret from the link."""
        good = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        if self.headers.get("Host", "") not in good:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and urlparse(origin).netloc not in good:
            return False
        if self.command != "GET" and (origin is None or self.headers.get("X-Coach") != "1"):
            return False
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("coach")
        return bool(cookie) and hmac.compare_digest(cookie.value, token())

    def send(self, code: int, raw: bytes, kind: str = "application/json", *more: tuple) -> None:
        self.send_response(code)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                     ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", POLICY), *more):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def reply(self, data: object, code: int = 200) -> None:
        self.send(code, json.dumps(data).encode())

    def body(self, most: int = 200_000) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > most:
            self.close_connection = True
            raise Problem("That's too big.")
        return self.rfile.read(n)

    def handle_any(self) -> None:
        url = urlparse(self.path)
        ask = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/" and "k" in ask and self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            if hmac.compare_digest(ask["k"].encode(), token().encode()):
                return self.send(303, b"", "text/plain", ("Location", "/"), ("Set-Cookie", f"coach={token()}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000"))
        if not self.allowed():
            return self.send(403, b"Open Call Coach from its icon in the menu bar.", "text/plain; charset=utf-8")
        try:
            if self.command == "GET" and url.path in PAGES:
                name, kind = PAGES[url.path]
                return self.send(200, (WEB / name).read_bytes(), kind)
            if not url.path.startswith("/api/"):
                return self.reply({"error": "Nothing here."}, 404)
            out = self.route(self.command, [unquote(p) for p in url.path[5:].split("/")], ask)
            self.reply(out if out is not None else {"ok": True})
        except Problem as e:
            self.reply({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            log(f"{self.command} {url.path.split('/')[-1][:20]}: {type(e).__name__}")
            self.reply({"error": "Something went wrong. Try again."}, 500)

    do_GET = do_POST = do_DELETE = handle_any

    def json_body(self) -> dict:
        try:
            d = json.loads(self.body() or b"{}")
        except ValueError:
            d = {}
        return d if isinstance(d, dict) else {}

    def route(self, how: str, path: list, ask: dict):
        what = (how, *path)
        if what == ("GET", "state"):
            with lock:
                on = live["call"] is not None and not live["call"].over
            return {"name": settings().get("name", ""), "setup": ready.state(), "spaces": spaces.everything(), "live": on}
        if what == ("GET", "live"):
            return live_view()
        if what == ("POST", "live", "stop"):
            return stop_call()
        if what == ("POST", "name"):
            name = " ".join(str(self.json_body().get("name", "")).split())[:40]
            if not name:
                raise Problem("Type your first name.")
            return spaces.write_json(spaces.home() / "settings.json", {**settings(), "name": name})
        if what == ("POST", "key"):
            return ready.save_key(str(self.json_body().get("key", "")))
        if what == ("POST", "sound"):
            return ready.ask_for_sound()
        if what == ("POST", "spaces"):
            return {"id": spaces.create(self.json_body().get("name", "")).id}
        if path[0] == "spaces" and len(path) >= 2:
            return self.space(how, Space(path[1]), path[2:], ask)
        raise Problem("Nothing here.")

    def space(self, how: str, s: Space, path: list, ask: dict):
        what = (how, *path)
        if what == ("GET",):
            with lock:
                w = writing.get(s.id, {"busy": False, "error": ""})
            return {**s.view(), "parts": brain_parts(s), "writing": w}
        if what == ("POST",):
            return s.update(self.json_body())
        if what == ("DELETE",):
            with lock:
                on = live["space"] is not None and live["space"].id == s.id
            if on:
                stop_call()
                with lock:
                    live.update(call=None, listener=None, space=None)
            return spaces.remove(s.id)
        if what == ("POST", "files"):
            return {"name": s.add_file(ask.get("name", ""), self.body(spaces.MAX_FILE + 1))}
        if what == ("DELETE", "files"):
            return s.drop_file(ask.get("name", ""))
        if what == ("POST", "plan"):
            return make_plan(s, self.json_body())
        if what == ("POST", "plan", "text"):
            return s.save_plan(text=str(self.json_body().get("text", ""))[:20_000].replace("\r\n", "\n"))
        if what == ("POST", "start"):
            return start_call(s, bool(self.json_body().get("keep")))
        if what == ("POST", "practice"):
            return start_call(s, False, practice=True)
        if len(path) == 2 and path[0] == "calls":
            p = s.call_path(path[1])
            return spaces.read_json(p, {}) if how == "GET" else spaces.trash(p) if how == "DELETE" else None
        raise Problem("Nothing here.")


def brain_parts(s: Space) -> dict:
    from .talk import plan_parts
    return plan_parts(s.plan["text"])


class Server(ThreadingHTTPServer):
    daemon_threads, allow_reuse_address = True, True


def main() -> None:
    os.umask(0o077)
    spaces.home().mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(spaces.home(), 0o700)
    spaces.wipe_leftovers()
    token()
    if os.environ.get("COACH_PARENT") == "1":       # the app closed: don't stay behind
        def follow() -> None:
            sys.stdin.read()
            stop_call()
            os._exit(0)
        threading.Thread(target=follow, daemon=True).start()
    log("server started")
    try:
        Server(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_call()


if __name__ == "__main__":
    main()
