"""Run: python3 -m unittest discover -s tests -t .      (no microphone, no internet, no Claude, no Deepgram)"""
from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

HOME = tempfile.mkdtemp(prefix="coach-test-")
with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]
os.environ.update(COACH_HOME=HOME, COACH_PORT=str(PORT), COACH_APP="/usr/bin/false", COACH_KEY_ITEM="call-coach-live-test-only")
sys.modules.setdefault("websocket", types.ModuleType("websocket"))     # the tests never open a connection

from coach import brain, listen, live, ready, server, spaces, talk  # noqa: E402

THEM = "Dana"


class Talk(unittest.TestCase):
    def test_a_turn_survives_your_yeah(self):
        b = [["You", "Hi there, good to meet you"], [THEM, "We build bridges."], ["You", "Yeah, okay"], [THEM, "Mostly small ones."]]
        self.assertEqual(talk.their_turn(b), (1, "We build bridges. Mostly small ones."))

    def test_nothing_to_answer_when_you_spoke_last(self):
        self.assertEqual(talk.their_turn([[THEM, "We build bridges."], ["You", "What kind do you build?"]])[1], "")

    def test_a_question_is_drafted_sooner_than_a_story(self):
        self.assertEqual(talk.Pacer().decide([[THEM, "Why did you leave?"]], 0.0, False), "draft")
        self.assertEqual(talk.Pacer().decide([[THEM, "We left the old office."]], 0.0, False), "")

    def test_no_new_draft_every_second(self):
        p, words = talk.Pacer(), "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
        self.assertEqual(p.decide([[THEM, words]], 0.0, False), "draft")
        p.sent([[THEM, words]], "draft")
        self.assertEqual(p.decide([[THEM, words + " " + words]], 0.0, False, since=1.0), "")
        self.assertEqual(p.decide([[THEM, words + " " + words]], 0.0, False, since=4.5), "draft")

    def test_the_draft_becomes_the_answer(self):
        p, b = talk.Pacer(), [[THEM, "What did you do on the bridge team last year?"]]
        p.sent(b, "draft")
        self.assertEqual(p.decide(b, 0.8, False), "keep")
        self.assertEqual(p.decide(b, 5.0, False), "")

    def test_a_question_at_the_very_end_is_never_missed(self):
        p = talk.Pacer()
        p.sent([[THEM, "We had a rough year with the new software."]], "draft")
        self.assertEqual(p.decide([[THEM, "We had a rough year with the new software. And you?"]], 0.8, False), "final")

    def test_nods_need_no_answer(self):
        self.assertEqual(talk.Pacer().decide([[THEM, "Mm-hmm, right."]], 3.0, False), "")

    def test_a_gap_between_words_is_not_the_end(self):
        self.assertEqual(talk.quiet_for(1.2, 0.1), 0.0)       # still making sound
        self.assertEqual(talk.quiet_for(0.9, 0.7), 0.9)       # really stopped
        self.assertEqual(talk.quiet_for(2.5, 0.0), 2.5)       # a noisy line, but no words for a while

    def test_an_answer_with_everything(self):
        a = talk.as_answer(talk.parse_answer("THEY: Asked: How big was the team?\nSAY: “Five of us.”\nFROM: resume.pdf\nADD: led it | 2026 | -\nASK: -\nWHY: -\nALSO: —\nDONE: 1, 3"))
        self.assertEqual((a["asked"], a["they"], a["say"], a["from"], a["add"], a["ask"], a["also"]), (True, "How big was the team?", "Five of us.", "resume.pdf", ["led it", "2026"], "", ""))

    def test_not_in_the_notes_is_flagged(self):
        a = talk.as_answer(talk.parse_answer("THEY: Asked: Your GPA?\nSAY: I'll check.\nFROM: not in notes\nADD: -\nASK: -"))
        self.assertTrue(a["unknown"])
        self.assertEqual(a["from"], "")

    def test_plan_parts(self):
        x = talk.plan_parts("## Open with\nHi Dana.\nOkay to use a note taker?\n\n## If they ask\nQ: Why us?\nA: I like\nbridges.\n\nQ: Why now?\nA: I graduate in May.\n\n## Ask them\n1. What's hard?\n2) “Who decides?”\n\n## Close with\nWhat's next?")
        self.assertEqual(x["open"], "Hi Dana. Okay to use a note taker?")
        self.assertEqual(x["answers"], [["Why us?", "I like bridges."], ["Why now?", "I graduate in May."]])
        self.assertEqual(x["questions"], ["What's hard?", "Who decides?"])
        self.assertEqual(x["close"], "What's next?")
        self.assertEqual(talk.plan_parts("")["questions"], [])


class Spaces(unittest.TestCase):
    def setUp(self):
        self.a, self.b = spaces.create("Interviews"), spaces.create("Clients")

    def test_a_call_reads_one_space_only(self):
        self.a.update({"about": "I like bridges", "never": "the other offer"})
        self.a.add_file("resume.txt", b"Led the steel bridge team")
        self.b.add_file("client.txt", b"Secret client budget is 40k")
        text, _ = self.a.context()
        self.assertIn("steel bridge", text)
        self.assertNotIn("Secret client", text)
        self.assertLess(text.index("PRIVATE: NEVER BRING UP"), text.index("the other offer"))

    def test_names_cannot_leave_the_folder(self):
        for bad in ("../../../escape.txt", "..\\..\\escape.txt", "/etc/escape.txt", "a/b/escape.txt"):
            self.assertEqual(self.a.add_file(bad, b"three small words here"), "escape.txt")
        self.assertEqual([p.name for p in (self.a.dir / "files").iterdir()], ["escape.txt"])
        for bad in ("run.sh", "photo.png", ".txt", "", "resume"):
            with self.assertRaises(spaces.Problem):
                self.a.add_file(bad, b"three small words here")

    def test_ids_cannot_leave_the_folder(self):
        for bad in ("..", "../" + self.a.id, "", self.a.id + "/files", "ZZZZZZZZ", "00000000"):
            with self.assertRaises(spaces.Problem):
                spaces.Space(bad)
        for bad in ("../plan", "x", "20261230-1820331"):
            with self.assertRaises(spaces.Problem):
                self.a.call_path(bad)

    def test_a_link_to_somewhere_else_is_ignored(self):
        outside = Path(HOME) / "outside.txt"
        outside.write_text("private things outside the space")
        self.a.add_file("ok.txt", b"these words are fine")
        os.symlink(outside, self.a.dir / "files" / "sneaky.txt")
        os.symlink(outside, self.a.dir / "text" / "sneaky.txt.txt")
        self.assertNotIn("private things", self.a.context()[0])

    def test_too_much_text_is_shared_out_and_shown(self):
        self.a.add_file("one.txt", b"word " * 9000)
        self.a.add_file("two.txt", b"term " * 9000)
        text, share = self.a.context()
        self.assertLess(len(text), spaces.MAX_WORDS_OUT + 400)
        self.assertTrue(0.4 < share["one.txt"] < 0.6 and share["one.txt"] == share["two.txt"])
        self.assertIn("the rest didn't fit", text)

    def test_empty_and_huge_files(self):
        for data in (b"", b"  \n ", b"x" * (spaces.MAX_FILE + 1)):
            with self.assertRaises(spaces.Problem):
                self.a.add_file("a.txt", data)
        self.assertEqual(self.a.view()["files"], [])
        self.assertEqual(list(self.a.dir.glob("incoming-*")), [])

    def test_edits_at_the_same_moment_all_stick(self):
        jobs = [lambda: self.a.update({"about": "A"}), lambda: self.a.update({"never": "N"}), lambda: self.a.save_plan(who="W"), lambda: self.a.save_plan(text="T")] * 10
        ts = [threading.Thread(target=j) for j in jobs]
        [t.start() for t in ts], [t.join() for t in ts]
        self.assertEqual((self.a.info["about"], self.a.info["never"], self.a.plan["who"], self.a.plan["text"]), ("A", "N", "W", "T"))

    def test_only_you_can_read_it(self):
        self.a.add_file("ok.txt", b"these words are fine")
        self.assertEqual(oct((self.a.dir / "files/ok.txt").stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct(self.a.dir.stat().st_mode & 0o777), "0o700")

    def test_the_data_is_outside_the_code(self):
        with mock.patch.dict(os.environ):
            del os.environ["COACH_HOME"]
            self.assertNotIn(Path(spaces.__file__).resolve().parent.parent, [spaces.home(), *spaces.home().parents])

    def test_kept_calls(self):
        self.a.keep_call("Dana", [[THEM, "hi"]], time.time() - 120)
        c = self.a.calls()[0]
        self.assertEqual((c["who"], c["minutes"]), ("Dana", 2))
        self.assertTrue(self.a.call_path(c["id"]).is_file())


class Listen(unittest.TestCase):
    def test_echo_is_dropped(self):
        them = [(1.0, "how"), (1.2, "big"), (1.4, "was"), (1.6, "it")]
        mic = [(1.1, "How"), (1.3, "big"), (1.5, "was"), (1.7, "it?"), (5.0, "Five"), (5.2, "people")]
        self.assertEqual(listen.conversation(mic, them, THEM), [[THEM, "how big was it"], ["You", "Five people"]])

    def test_words_arrive_in_order(self):
        got = []
        x = listen.Listener("k", THEM, got.append, lambda: None, lambda why: None)
        def msg(lane, start, text, final):
            x.on_message(None, json.dumps({"type": "Results", "channel_index": [lane, 2], "is_final": final, "channel": {"alternatives": [
                {"words": [{"start": start + i * .2, "word": w, "punctuated_word": w} for i, w in enumerate(text.split())]}]}}))
        msg(1, 1.0, "Tell me", False); msg(1, 1.0, "Tell me more.", True); msg(0, 3.0, "Sure thing.", True)
        x.on_message(None, "not json"); x.on_message(None, '{"type":"Metadata"}')
        self.assertEqual(got[-1], [[THEM, "Tell me more."], ["You", "Sure thing."]])

    def test_loudness_per_side(self):
        import array
        self.assertEqual(listen.peaks(array.array("h", [5, -900, -7, 100]).tobytes()), (7, 900))

    def test_stops_when_the_call_app_lets_go_of_the_mic(self):
        why, users = [], iter(["us.zoom.xos\n", "app.callcoach.live\n", ""])
        x = listen.Listener("k", THEM, lambda b: None, lambda: None, lambda w: why.append(w))
        with mock.patch.object(listen.time, "sleep"), mock.patch.object(listen.subprocess, "run", side_effect=lambda *a, **k: mock.Mock(stdout=next(users, ""))):
            x.watch_for_the_end(gone_most=0)
        self.assertEqual(why, ["Stopped listening, because your call ended."])

    def test_stops_when_nobody_talks(self):
        why = []
        x = listen.Listener("k", THEM, lambda b: None, lambda: None, lambda w: why.append(w))
        x.word_at -= 300
        with mock.patch.object(listen.time, "sleep"):
            x.watch_for_the_end()
        self.assertIn("4 minutes", why[0])


class Fake:
    """Stands in for Claude."""
    answers: list = []

    def __init__(self, name, brief):
        self.name, self.brief, self.heard, self.wait, self.on = name, brief, [], None, False

    def start(self, recap=""):
        self.on = True

    def stop(self):
        self.on = False

    def ask(self, text, timeout=20, on_text=None):
        self.heard.append(text)
        if self.wait:
            self.wait.wait(5)
        return Fake.answers.pop(0) if Fake.answers else "THEY: Asked: q\nSAY: s\nFROM: -\nADD: -\nASK: -\nWHY: -\nALSO: -\nDONE: 1"


def call(**k):
    c = live.Call("Sam", "NOTES HERE", "## Ask them\n1. What's hard?\n2. Who decides?", THEM, "", 30, make=Fake, **k)
    for s in c.pool:
        s["claude"].start(); s["ready"] = True
    return c


def until(test, most=3.0):
    end = time.time() + most
    while time.time() < end and not test():
        time.sleep(0.01)
    return test()


class Live(unittest.TestCase):
    def test_answers_once_they_stop(self):
        c = call()
        c.heard([[THEM, "How big was your team?"]]); c.sounded()
        self.assertEqual(c.step(c.changed_at + 0.1), "draft")
        self.assertTrue(until(lambda: c.answer and not any(s["busy"] for s in c.pool)))
        self.assertTrue(c.view()["answer"]["draft"])
        self.assertEqual(c.step(c.changed_at + 1.0), "keep")
        self.assertFalse(c.view()["answer"]["draft"])
        self.assertEqual(c.done, [1])
        self.assertIn("DANA'S WHOLE TURN SO FAR (still talking)\nHow big was your team?", "".join(s["claude"].heard[0] for s in c.pool if s["claude"].heard))

    def test_the_other_session_steps_in_when_one_is_stuck(self):
        c, gate = call(), threading.Event()
        c.pool[0]["claude"].wait = gate
        c.heard([[THEM, "How big was your team?"]])
        t = c.changed_at
        c.step(t + 1.0)
        self.assertEqual(c.step(t + 1.5), "")
        self.assertEqual(c.step(t + 5.0), "final")
        self.assertTrue(until(lambda: c.answer))
        self.assertEqual((c.answer["seq"], len(c.pool[1]["claude"].heard)), (2, 1))
        late = c.answer
        gate.set()
        self.assertTrue(until(lambda: not c.pool[0]["busy"]))
        self.assertIs(c.answer, late)                       # the old answer came late and was dropped

    def test_half_a_sentence_never_shows(self):
        c = call()
        c.show("THEY: Asked: q\nSAY: I led", False, "draft", 1, 0)
        self.assertIsNone(c.answer)
        c.show("THEY: Asked: q\nSAY: I led five people.\nFROM: res", False, "draft", 1, 0)
        self.assertEqual((c.answer["say"], c.answer["from"]), ("I led five people.", ""))
        c.show("THEY: Asked: q\nSAY: I ran it.\nFROM: resume.pdf\nADD:", False, "draft", 2, 0)
        self.assertEqual(c.answer["say"], "I led five people.")  # same turn: the screen waits for the whole new answer

    def test_nothing_after_stop(self):
        c = call()
        c.stop()
        c.heard([[THEM, "Hello again there"]])
        self.assertEqual((c.blocks, c.pool[0]["claude"].on), ([], False))

    def test_the_notes_are_in_the_briefing(self):
        self.assertIn("NOTES HERE", call().pool[0]["claude"].brief)

    def test_the_log_never_holds_words_from_the_call(self):
        c = call()
        c.heard([[THEM, "How big was your zebra team?"]])
        c.step(c.changed_at + 1.0)
        until(lambda: c.answer)
        time.sleep(0.05)
        self.assertNotIn("zebra", (Path(HOME) / "log.txt").read_text())


class Brain(unittest.TestCase):
    def test_claude_gets_no_tools_and_no_settings(self):
        c = brain.command("m", "s")
        for flag, value in (("--tools", ""), ("--setting-sources", "")):
            self.assertEqual(c[c.index(flag) + 1], value)
        self.assertIn("--strict-mcp-config", c)
        self.assertIn("--no-session-persistence", c)

    def test_claude_gets_a_bare_environment(self):
        with mock.patch.dict(os.environ, {"SECRET_THING": "x", "ANTHROPIC_API_KEY": "x"}):
            self.assertEqual(set(brain.bare_env()) - {"HOME", "USER", "TMPDIR", "LANG", "PATH", "MAX_THINKING_TOKENS"}, set())

    def test_the_prompts_fill_in(self):
        for text in (brain.LIVE.format(name="Sam"), brain.PLAN.format(name="Sam")):
            self.assertIn("Sam", text)
            self.assertNotIn("{", text)


class Setup(unittest.TestCase):
    def test_a_bad_key_is_never_saved(self):
        with mock.patch.object(ready.subprocess, "run") as run, mock.patch.object(ready, "key_works", return_value=False):
            for bad in ("", "short", 'x" -w "y' * 5, "a" * 40):
                with self.assertRaises(spaces.Problem):
                    ready.save_key(bad)
            run.assert_not_called()

    def test_the_key_is_not_on_the_command_line(self):
        with mock.patch.object(ready.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, mock.patch.object(ready, "key_works", return_value=True):
            ready.save_key("k" * 40)
        for c in run.call_args_list:
            self.assertNotIn("k" * 40, " ".join(c[0][0]))


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = server.Server(("127.0.0.1", PORT), server.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.token = server.token()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close()

    def ask(self, how, path, body=None, **headers):
        base = {"Host": f"127.0.0.1:{PORT}", "Cookie": "coach=" + self.token, "Origin": f"http://127.0.0.1:{PORT}", "X-Coach": "1"}
        h = {k: v for k, v in {**base, **{k.replace("_", "-"): v for k, v in headers.items()}}.items() if v is not None}
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        c.request(how, path, body if isinstance(body, (bytes, type(None))) else json.dumps(body), h)
        r = c.getresponse()
        return r.status, r.read(), r.headers

    def test_locked_without_the_link(self):
        self.assertEqual(self.ask("GET", "/", Cookie=None)[0], 403)
        self.assertEqual(self.ask("GET", "/", Cookie="coach=wrong")[0], 403)
        self.assertEqual(self.ask("GET", "/?k=wrong", Cookie=None)[0], 403)
        code, _b, h = self.ask("GET", "/?k=" + self.token, Cookie=None)
        self.assertEqual(code, 303)
        self.assertTrue("HttpOnly" in h["Set-Cookie"] and "SameSite=Strict" in h["Set-Cookie"])

    def test_other_websites_are_turned_away(self):
        for bad in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}, {"Origin": "null"}, {"X_Coach": None}, {"Origin": None}):
            self.assertEqual(self.ask("POST", "/api/spaces", {"name": "x"}, **bad)[0], 403, bad)
        self.assertEqual(self.ask("GET", "/api/state", Host="evil.example")[0], 403)
        self.assertNotIn("Access-Control-Allow-Origin", self.ask("GET", "/")[2])

    def test_only_the_three_page_files(self):
        self.assertEqual(self.ask("GET", "/app.js")[0], 200)
        for bad in ("/../coach/server.py", "/token", "/spaces", "//etc/passwd"):
            self.assertEqual(self.ask("GET", bad)[0], 404, bad)

    def test_a_space_from_start_to_finish(self):
        sid = json.loads(self.ask("POST", "/api/spaces", {"name": "Web"})[1])["id"]
        self.assertEqual(self.ask("POST", f"/api/spaces/{sid}/files?name=a.md", b"three small words")[0], 200)
        self.ask("POST", f"/api/spaces/{sid}/plan", {"who": "Dana", "minutes": "soon"})
        d = json.loads(self.ask("GET", f"/api/spaces/{sid}")[1])
        self.assertEqual((d["files"][0]["words"], d["plan"]["who"], d["plan"]["minutes"]), (3, "Dana", 30))
        self.assertEqual(self.ask("GET", "/api/spaces/..%2F..")[0], 400)
        self.assertEqual(self.ask("POST", "/api/nothing", {})[0], 400)

    def test_no_call_before_setup(self):
        sid = json.loads(self.ask("POST", "/api/spaces", {"name": "Web"})[1])["id"]
        with mock.patch.object(ready, "state", return_value={"ok": False}):
            code, body, _h = self.ask("POST", f"/api/spaces/{sid}/start", {})
        self.assertEqual((code, json.loads(body)["error"]), (400, "Finish the Setup page first."))

    def test_a_call_keeps_its_transcript_only_when_asked(self):
        s = spaces.create("Calls")
        for keep, kept in ((False, 0), (True, 1)):
            c = call()
            c.blocks = [[THEM, "hi"]]
            server.live.update(call=c, listener=mock.Mock(), space=s, keep=keep, practice=False, saved=False)
            server.stop_call(); server.stop_call()
            self.assertEqual(len(s.calls()), kept)
        server.live.update(call=None, listener=None, space=None)


class Practice(unittest.TestCase):
    def test_the_mac_waits_for_you(self):
        c, spoken = call(), []
        def say(cmd, **k):
            spoken.append(cmd[1])
            c.blocks = c.blocks + [[THEM, cmd[1]], ["You", "my long real answer to that"]]
            c.changed_at = time.time() - 10
        with mock.patch.object(server.subprocess, "run", side_effect=say), mock.patch.object(server.time, "sleep"):
            server.play_practice(c, mock.Mock())
        self.assertEqual(tuple(spoken), server.PRACTICE)
        self.assertIn("practice", c.note)


if __name__ == "__main__":
    unittest.main()
