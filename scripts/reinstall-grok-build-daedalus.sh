#!/usr/bin/env bash
# Replace the Claude-bridged Daedalus (default cube icon in Grok Build Settings) with the
# native Grok Build plugin that ships the square labyrinth logo.
set -euo pipefail
HUB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLAUDE_SETTINGS="$HOME/.claude/settings.json"
LOCAL="$HOME/.cursor/plugins/local"

echo "==> Disable Claude-bridged daedalus@daedalus (Grok Build cannot uninstall it from Settings)"
if [[ -f "$CLAUDE_SETTINGS" ]]; then
  python3 - <<'PY'
import json
from pathlib import Path
p = Path.home() / ".claude" / "settings.json"
data = json.loads(p.read_text())
enabled = data.get("enabledPlugins") or {}
if enabled.pop("daedalus@daedalus", None) is not None:
    data["enabledPlugins"] = enabled
    p.write_text(json.dumps(data, indent=2) + "\n")
    print("disabled enabledPlugins['daedalus@daedalus']")
else:
    print("already disabled / absent")
PY
fi

if command -v claude >/dev/null 2>&1; then
  claude plugin uninstall daedalus@daedalus -s user || true
else
  echo "claude CLI not found; cleared enabledPlugins only"
fi

echo "==> Install native Grok Build plugin with square logo"
mkdir -p "$LOCAL"
rm -rf "$LOCAL/daedalus" "$LOCAL/daedalus-qa"
cp -R "$HUB/plugins/daedalus-grok-build" "$LOCAL/daedalus"
cp -R "$HUB/plugins/daedalus-grok-build-qa" "$LOCAL/daedalus-qa"
ls -la "$LOCAL/daedalus/assets/"
python3 - <<'PY'
import json
from pathlib import Path
manifest = Path.home() / ".cursor" / "plugins" / "local" / "daedalus" / ".cursor-plugin" / "plugin.json"
print("plugin:", json.loads(manifest.read_text()).get("name"), json.loads(manifest.read_text()).get("version"))
PY
echo "Reload the Grok Build window (Developer: Reload Window), then check Customize → Plugins."
