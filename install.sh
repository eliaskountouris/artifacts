#!/usr/bin/env bash
# Make artifacts usable from any project:
#  - `artifacts` CLI on PATH (~/.local/bin)
#  - its Claude Code skills in every session (~/.claude/skills)
#  - `import artsim` / `import drawio` work in any Python project (user site-packages .pth)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/bin" "$HOME/.claude/skills"
ln -sfn "$HERE/artifacts" "$HOME/.local/bin/artifacts"
echo "cli:    artifacts -> ~/.local/bin/artifacts"
for s in "$HERE"/.claude/skills/*/; do
  name="$(basename "$s")"
  ln -sfn "$s" "$HOME/.claude/skills/$name"
  echo "skill:  $name -> ~/.claude/skills/$name"
done
SITE="$(python3 -m site --user-site)"
mkdir -p "$SITE"
echo "$HERE/scripts" > "$SITE/artifacts.pth"
echo "python: $SITE/artifacts.pth (import artsim, drawio)"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "note: add ~/.local/bin to PATH";; esac
