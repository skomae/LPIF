#!/usr/bin/env bash
# Deploy the web app to fr1.
#
# The public site serves exactly what is in web/. Adult titles live in ../games/
# and are local-only by the owner's instruction, so this refuses to run if one has
# been copied across. Do not remove the guard to "see if it works".
set -euo pipefail

cd "$(dirname "$0")/.."

BLOCKED=(bj-drifter i-0 stiffy-makane)
hit=0
for name in "${BLOCKED[@]}"; do
  if compgen -G "web/games/${name}*" > /dev/null; then
    echo "REFUSING TO DEPLOY: adult title '${name}' found in web/games/" >&2
    hit=1
  fi
done
[ "$hit" -eq 0 ] || exit 1

echo "deploying web/ -> fr1:/var/www/lpif"
rsync -az --delete -e "ssh -p 51821" web/ skomae@fr1.x0t.cc:/var/www/lpif/
echo "done. bump CACHE in web/sw.js when shipping a change."
