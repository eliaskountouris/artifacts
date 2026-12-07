#!/usr/bin/env bash
# Download the front-end libraries into static/vendor/ so the viewer works offline.
# Without this, the server redirects /vendor/* to the jsDelivr CDN.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p static/vendor/fonts
python3 -c "import sys; sys.path.insert(0,'.'); from server import CDN; [print(f'{n} {u}') for n,u in CDN.items()]" | while read -r name url; do
  curl -fsSL "$url" -o "static/vendor/$name" && echo "ok  $name"
done
# KaTeX fonts referenced relatively by katex.min.css
for f in $(grep -o 'fonts/[A-Za-z0-9_-]*\.woff2' static/vendor/katex.min.css | sort -u); do
  curl -fsSL "https://cdn.jsdelivr.net/npm/katex@0.16/dist/$f" -o "static/vendor/$f"
done
echo "fonts ok"
