#!/bin/sh
# Installs or updates Call Coach Live for this Mac user. Safe to run again: your spaces, key and settings are never touched.
#   app       ~/Applications/Call Coach Live.app
#   the rest  ~/Library/Application Support/Call Coach Live   (code, its own Python, your spaces)
set -eu
cd "$(dirname "$0")"
NAME="Call Coach Live"
HOME_DIR="${COACH_HOME:-$HOME/Library/Application Support/$NAME}"
APPS="${COACH_APPS:-$HOME/Applications}"
APP="$APPS/$NAME.app"

stop() { echo; echo "$1"; exit 1; }

[ "$(uname)" = Darwin ] || stop "Call Coach Live only runs on a Mac."
V="$(sw_vers -productVersion)"
[ "$(printf '%s\n14.4\n' "$V" | sort -V | head -1)" = 14.4 ] || stop "This Mac has macOS $V. Call Coach Live needs 14.4 or newer. Update in System Settings, General, Software Update."
if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install >/dev/null 2>&1 || true
  stop "Apple's command line tools are missing. Click Install in the window that just opened, wait until it's done, then run the install line again."
fi
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || stop "Update Apple's command line tools in System Settings, General, Software Update, then run the install line again."

echo "1 of 3  Copying the code"
umask 077
mkdir -p "$HOME_DIR" "$APPS"
rm -rf "$HOME_DIR/code.new"; mkdir "$HOME_DIR/code.new"
cp -R coach web requirements.txt "$HOME_DIR/code.new/"
osascript -e 'tell application id "app.callcoach.live" to quit' >/dev/null 2>&1 || true
rm -rf "$HOME_DIR/code"; mv "$HOME_DIR/code.new" "$HOME_DIR/code"

echo "2 of 3  Setting up its own Python"
[ -x "$HOME_DIR/venv/bin/python" ] && "$HOME_DIR/venv/bin/python" -c 1 2>/dev/null || { rm -rf "$HOME_DIR/venv"; /usr/bin/python3 -m venv "$HOME_DIR/venv"; }
"$HOME_DIR/venv/bin/python" -m pip install --quiet --disable-pip-version-check --require-hashes -r requirements.txt

echo "3 of 3  Building the app"
# Built only when it changed: a new build gets a new signature, and macOS then asks for the microphone again.
SUM="$(cat app/CallCoachLive.swift app/Info.plist | shasum | cut -d' ' -f1)"
if [ ! -d "$APP" ] || [ "$(cat "$HOME_DIR/app-build.txt" 2>/dev/null || true)" != "$SUM" ]; then
  T="$(mktemp -d)"; B="$T/$NAME.app/Contents"; mkdir -p "$B/MacOS"
  swiftc -O -suppress-warnings app/CallCoachLive.swift -o "$B/MacOS/$NAME"
  cp app/Info.plist "$B/Info.plist"
  xattr -cr "$T/$NAME.app"          # files from a downloaded ZIP carry a "downloaded" mark
  codesign --force --sign - "$T/$NAME.app" 2>/dev/null
  rm -rf "$APP"; mv "$T/$NAME.app" "$APP"; rmdir "$T"
  rm -f "$HOME_DIR/permissions.json"
  echo "$SUM" > "$HOME_DIR/app-build.txt"
fi

echo
echo "Done. Call Coach is in $APPS. Its icon is a speech bubble in the menu bar."
[ "${COACH_NO_OPEN:-}" = 1 ] || open "$APP"
