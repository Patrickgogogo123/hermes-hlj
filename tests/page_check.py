"""Where the tests find a JavaScript engine, for the checks that run the page's own script.

The page is one script: one stray bracket and it sits still on 「连接中」. So the tests that
parse it must not quietly step aside just because `node` is not on PATH — on a machine where
it is installed somewhere else, they should find it there.
"""

from __future__ import annotations

import glob
import os
import shutil
from pathlib import Path


def node_binary() -> str | None:
    """`node` from PATH, or from the places it is usually installed; None when there is none."""
    found = shutil.which("node") or shutil.which("nodejs")
    if found:
        return found
    home = Path.home()
    candidates = ["/opt/homebrew/bin/node", "/usr/local/bin/node", "/usr/bin/node"]
    # Version managers and the agent runtimes that ship their own copy keep it under the home.
    for pattern in (".hermes/tools/node-*/bin/node", ".nvm/versions/node/*/bin/node", ".local/share/zcode-node/*/bin/node"):
        candidates += sorted(glob.glob(str(home / pattern)), reverse=True)
    candidates += [str(home / ".volta" / "bin" / "node"), str(home / ".fnm" / "aliases" / "default" / "bin" / "node")]
    for candidate in candidates:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None
