#!/bin/sh
# Removes Call Coach Live from this Mac. Your spaces go to the Trash, so you can still get them back.
set -eu
NAME="Call Coach Live"
printf 'Remove Call Coach Live and move your spaces to the Trash? Type yes: '
read -r A; [ "$A" = yes ] || { echo "Nothing changed."; exit 0; }
osascript -e 'tell application id "app.callcoach.live" to quit' >/dev/null 2>&1 || true
APP="$HOME/Applications/$NAME.app"; DATA="$HOME/Library/Application Support/$NAME"
security delete-generic-password -a "$USER" -s call-coach-live >/dev/null 2>&1 || true
[ -d "$DATA" ] && "$APP/Contents/MacOS/$NAME" trash "$DATA"
[ -d "$APP" ] && rm -rf "$APP"
echo "Removed. Your Deepgram account and your Claude sign-in are untouched."
