#!/usr/bin/env bash
# Publish the current commit to a Hugging Face Docker Space.
#   ./deploy-hf.sh https://huggingface.co/spaces/<user>/<space>
# The Space gets a one-commit snapshot (binary model left out; the Dockerfile
# downloads it), replacing whatever the Space held before. GitHub is untouched.
set -euo pipefail
SPACE=${1:?usage: ./deploy-hf.sh https://huggingface.co/spaces/<user>/<space>}
cd "$(dirname "$0")"
[ -z "$(git status --porcelain)" ] || { echo "Commit your changes first."; exit 1; }
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
git archive HEAD | tar -x -C "$TMP"
rm -f "$TMP/backend/models/face_landmarker.task"
mv "$TMP/README.md" "$TMP/PROJECT_README.md"
cat > "$TMP/README.md" <<'MD'
---
title: FotoLab
emoji: 📸
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 8080
pinned: false
short_description: Passport and visa photos, sized and checked.
---
Passport and visa photo maker. See PROJECT_README.md.
MD
cd "$TMP"
git init -q -b main
git add -A
git -c user.name="FotoLab deploy" -c user.email="deploy@localhost" commit -qm "Deploy $(git -C "$OLDPWD" rev-parse --short HEAD)"
git push -f "$SPACE" main
echo "Pushed. Build progress: $SPACE (Logs tab)."
