#!/usr/bin/env bash
# Fail if the repository still contains a path or endpoint that only works on
# the original development Mac. Run from anywhere inside the repo.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Patterns are assembled so this script does not match itself.
patterns=(
  "/Users/[A-Za-z0-9._-]+"
  "43[.]98[.]178[.]166"
)

# In a linked worktree .git is a file that points at the main checkout by absolute path;
# it is not part of the repository, so it is left out along with the directory.
status=0
for pattern in "${patterns[@]}"; do
  if matches=$(grep -rInE --exclude-dir=.git --exclude=.git --exclude-dir=tests --exclude-dir=vendor "$pattern" . 2>/dev/null); then
    printf 'forbidden local reference /%s/:\n%s\n\n' "$pattern" "$matches"
    status=1
  fi
done

if [ "$status" -eq 0 ]; then
  echo "portability audit: no machine-local paths or hardcoded relay IPs"
fi
exit "$status"
