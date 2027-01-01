#!/usr/bin/env bash
set -euo pipefail

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MANIFEST="$PLUGIN_DIR/manifest.json"

fail() {
  echo "validate_plugin: $*" >&2
  exit 1
}

[[ -f "$MANIFEST" ]] || fail "missing manifest.json"
jq -e . "$MANIFEST" >/dev/null 2>&1 || fail "manifest.json is not valid JSON"
jq -e '.schemaVersion == 1' "$MANIFEST" >/dev/null 2>&1 || fail "schemaVersion must be numeric 1"

for field in id name version kinds entryPoints; do
  jq -e --arg f "$field" 'has($f)' "$MANIFEST" >/dev/null 2>&1 || fail "missing required field '$field'"
done

ID="$(jq -r '.id // ""' "$MANIFEST")"
[[ -n "$ID" ]] || fail "empty plugin id"
[[ "$ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || fail "invalid plugin id '$ID'"
[[ "$ID" != *".."* ]] || fail "plugin id contains '..'"
[[ "$ID" != omarchy.* ]] || fail "plugin id uses reserved omarchy.* namespace"

jq -e '(.kinds | type) == "array" and (.kinds | length) > 0' "$MANIFEST" >/dev/null 2>&1 \
  || fail "'kinds' must be a non-empty array"
jq -e '(.entryPoints | type) == "object"' "$MANIFEST" >/dev/null 2>&1 \
  || fail "'entryPoints' must be an object"

jq -e '
  if ((.barWidget? | type) == "object" and (.barWidget | has("defaultSection"))) then
    .barWidget.defaultSection as $section
    | ($section | type) == "string"
      and (["left", "centerBegin", "center", "centerEnd", "tray", "right"] | index($section)) != null
  else
    true
  end
' "$MANIFEST" >/dev/null 2>&1 || fail "invalid barWidget.defaultSection"

while IFS= read -r ep_json; do
  [[ -n "$ep_json" ]] || continue
  ep="$(jq -r '.' <<<"$ep_json")"
  [[ -n "$ep" ]] || fail "empty entry point"
  [[ "$ep" != /* ]] || fail "entry point must be relative: $ep"
  [[ "$ep" != *".."* ]] || fail "entry point may not contain '..': $ep"
  [[ -f "$PLUGIN_DIR/$ep" ]] || fail "entry point not found: $ep"
done < <(jq -c '.entryPoints | to_entries[] | .value' "$MANIFEST")

for kind_entry_point in \
  "bar:bar" \
  "bar-widget:barWidget" \
  "menu:menu" \
  "overlay:overlay" \
  "panel:panel" \
  "service:service"; do
  kind="${kind_entry_point%%:*}"
  entry_point="${kind_entry_point##*:}"
  jq -e --arg kind "$kind" '(.kinds | index($kind)) != null' "$MANIFEST" >/dev/null 2>&1 || continue
  jq -e --arg ep "$entry_point" '.entryPoints | has($ep)' "$MANIFEST" >/dev/null 2>&1 \
    || fail "kind '$kind' requires entryPoints.$entry_point"
done

link="$(find "$PLUGIN_DIR" -name .git -prune -o -type l -print -quit 2>/dev/null || true)"
[[ -z "$link" ]] || fail "symlinks are not allowed inside a plugin folder: $link"

# Omarchy 4.5 / 4.6+ (Qt 6.12) compatibility check: no unqualified Color.* in QML
while IFS= read -r qml_file; do
  if grep -Pn '(?<![A-Za-z0-9_.])Color\.' "$qml_file" >/dev/null 2>&1; then
    fail "unqualified Color.* reference found in $qml_file (use Commons.Color.* for Qt 6.12 compatibility)"
  fi
done < <(find "$PLUGIN_DIR" -name .git -prune -o -name '*.qml' -print)

[[ -x "$PLUGIN_DIR/scripts/steam-sd-reader-backend.py" ]] || fail "scripts/steam-sd-reader-backend.py must be executable"
[[ -f "$PLUGIN_DIR/README.md" ]] || fail "missing root README.md"
[[ -f "$PLUGIN_DIR/LICENSE" ]] || fail "missing root LICENSE"

echo "OK: Omarchy plugin manifest, structure, and Quattro QML compatibility checks passed."
