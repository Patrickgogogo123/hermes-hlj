#!/usr/bin/env bash
# Fill in what the repository cannot carry: the bots' models and keys, the SLS query key,
# the warehouse account, the code snapshot directory.
#   ./init.sh                     ask for what is missing
#   ./init.sh --from-home ~/.hlj   take the defaults from another home's .env
#   ./init.sh --save-defaults      keep this run's answers for the next one
#   ./init.sh --yes                ask nothing: fill from the defaults
#   ./init.sh --repos-from <dir>   clone the code from the addresses that directory already has
#   ./init.sh --no-clone           only ask for the code directory, fetch nothing
#   ./init.sh --verify             check the result afterwards
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HLJ_HOME="${HLJ_HOME:-$HOME/.hlj}"
exec python3 "$ROOT/scripts/init_env.py" --home "$HLJ_HOME" "$@"
