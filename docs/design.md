# How it's built

## What it's for
One person, on their own Mac, who wants help during real calls: a direct answer when they're asked something, and a good question when it's their turn.
It must be easy to set up for someone who isn't a developer, and it must keep each kind of call's information apart.

Not goals: phone calls, Windows, recording calls, sending anything, reading email or calendars.

## Parts
| File | Job |
|---|---|
| `app/CallCoachLive.swift` | The menu bar app. Runs the server, hears the mic and the Mac's sound as two channels, reads PDFs. An app because macOS gives the sound permissions to apps. |
| `coach/listen.py` | Two channels to Deepgram, words back. Drops the echo when there are no headphones. Stops by itself after the call. |
| `coach/talk.py` | Decides when to ask for an answer, and reads the answer's lines. No network, so it's easy to test. |
| `coach/live.py` | One call. Two Claude sessions follow it, so a slow request doesn't leave the screen empty. |
| `coach/brain.py` | The two prompts, and running Claude Code with no tools. |
| `coach/spaces.py` | Private spaces: files in, words out, one folder each. |
| `coach/ready.py` | The Setup page's checks: Claude, Deepgram key, sound. |
| `coach/server.py` | The page and its API on 127.0.0.1:8777. |
| `web/` | The page. Plain HTML, CSS and JavaScript. |

## Choices, and why
- **Answer first.** Claude has to decide "did they ask, or tell?" before anything else. If they asked, the answer is the whole job, and there's no
  question back. The page shows where the answer came from, and says so when the notes don't have it.
- **Words arrive about once a second**, so a gap between words doesn't mean someone stopped talking. `quiet_for()` also needs their sound to stop.
- **A question gets a draft while they're still talking**, so the answer is up about a second after they finish.
- **The person's own Claude sign-in**, through the normal Claude Code program and its own sign-in page. This is for personal use. To sell this or offer it
  as a service, Anthropic's rules require API keys instead.
- **The code is copied out of the app**, so an update doesn't change the app's signature. When the signature changes, macOS asks for the sound permissions again.

## The lock on the page
The page can read private notes, so other websites and other people on the Mac must not reach it. The server listens on 127.0.0.1 only, checks the
address and the site each request comes from, and needs a secret cookie that only the menu bar link sets. The page loads nothing from the internet,
and everything it shows goes in as plain text.
