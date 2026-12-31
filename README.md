# Call Coach Live

Listens to your calls and shows you what to say, on your Mac.

- When they ask you something, you get a direct answer to read out, built from your own notes, about a second after they finish.
- When it's your turn to ask, you get the best next question.
- When the answer isn't in your notes, it says so instead of making something up.

![The call screen: what they asked, and the answer in large text](docs/call.png)

## What you need

- A Mac with macOS 14.4 or newer
- A paid Claude plan. Calls count toward that plan's limits.
- A Deepgram account, which turns the speech into text. New accounts get $200 of free credit and don't need a card. That's about 300 hours of calls (prices checked December 2026).

## Install

1. On this page, click the green **Code** button, then **Download ZIP**.
2. Open the ZIP in your Downloads folder, if your Mac didn't already.
3. Open the Terminal app, paste this line, and press Return:

```bash
sh ~/Downloads/call-coach-live-main/install.sh
```

If Terminal asks to use your Downloads folder, click Allow. If your Mac asks to install Apple's command line tools, click Install, wait until it finishes, and run the line again.

The installer opens a setup page in your browser. It walks you through signing in to Claude, adding your Deepgram key, and letting the app hear your calls. After that, Call Coach lives in the menu bar, as a speech bubble.

## Use it

1. **Make a space** for one kind of call, like "Job interviews". Add your resume, notes or a job post, and write a few lines about yourself. The more real detail you give it, the better its answers.
2. **Say who the call is with**, and press "Write a plan first" if you want an opening, answers to likely questions, and questions to ask.
3. **Press "Practice call"** once. Your Mac plays the other person, and you answer out loud.
4. **Press "Start listening"** when your real call starts. It works with Zoom, Meet, Teams, FaceTime and anything else that plays through your Mac, with or without headphones.

It stops by itself when the call ends, or when nobody has spoken for 4 minutes.

It can't hear a call on your phone. Take the call on your Mac instead.

**Tell people.** The coach turns the call into text while you talk, so ask first: "Is it okay if I use a note taker?" Some places, like California, require everyone on the call to agree. Some interviews also have rules about help during the call, so check those too.

## Your information

- Each space is its own folder in `~/Library/Application Support/Call Coach Live`, on your Mac. It's outside this project, so it can't end up on GitHub.
- A call reads one space and nothing else: no other space, no other files, no email, no calendar.
- During a call, the sound goes to Deepgram, and the text of that space and of the call goes to Claude. Both are your own accounts. The sound is never saved on your Mac.
- What was said is only kept if you tick "Keep a transcript".
- Claude runs with no tools, so it can only write text back. It can't open, send or search anything.
- The page only works on your Mac, from the menu bar icon.
- Your Deepgram key is in your Mac's Keychain.

## Update or remove

To update, download the ZIP again and run the same install line. Your spaces, key and settings stay.

To remove it, run this. Your spaces go to the Trash.

```bash
sh ~/Downloads/call-coach-live-main/uninstall.sh
```

## If something's wrong

| What you see | What to do |
|---|---|
| "The coach hasn't heard you yet" | Pick the right microphone in System Settings, Sound, Input |
| "The coach can't hear the other person" | System Settings, Privacy & Security, Screen & System Audio Recording: turn on Call Coach Live, then ask again on the Setup page |
| "The coach can't reach Claude" | Check your internet, then the Claude step on the Setup page |
| The menu bar icon is gone | Open Call Coach Live from the Applications folder inside your home folder |

`log.txt` in the folder above has times and errors, never words from a call.

## For developers

`docs/design.md` explains how it's built. Run the tests with:

```bash
python3 -m unittest discover -s tests -t .
```
