#!/bin/bash
set -e
REPO="https://github.com/yassine-aitmohamed/VanoAtlas-App"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [ -n "$SRC" ] && [ -f "$SRC/VanoAtlas/vanoatlas.py" ]; then
  DIR="$SRC"
else
  DIR="${VANOATLAS_DIR:-$HOME/VanoAtlas-App}"
  echo "Downloading VanoAtlas to $DIR ..."
  TMP="$(mktemp -d)"
  curl -fsSL "$REPO/archive/refs/heads/main.zip" -o "$TMP/vanoatlas.zip"
  unzip -q "$TMP/vanoatlas.zip" -d "$TMP"
  mkdir -p "$DIR"
  cp -R "$TMP"/VanoAtlas-App-main/. "$DIR"/
  rm -rf "$TMP"
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is required. On macOS: xcode-select --install  (or https://www.python.org/downloads/)"
  exit 1
fi
chmod +x "$DIR/start.command"
if [ "$(uname)" = "Darwin" ] && [ -d "$HOME/Desktop" ]; then
  printf '#!/bin/bash\nexec "%s/start.command"\n' "$DIR" > "$HOME/Desktop/VanoAtlas App.command"
  chmod +x "$HOME/Desktop/VanoAtlas App.command"
  echo "Shortcut created on the Desktop: VanoAtlas App"
fi
echo "VanoAtlas is installed in $DIR. Starting ..."
exec "$DIR/start.command"
