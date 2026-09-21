#!/usr/bin/env python3
"""Open the attention picker declared by this plugin."""

import os
import subprocess
import sys


def main() -> int:
    binary = os.environ.get("HERDR_BIN_PATH")
    if not binary:
        print("Attention: HERDR_BIN_PATH is not set by Herdr", file=sys.stderr)
        return 1
    result = subprocess.run(
        [
            binary,
            "plugin",
            "pane",
            "open",
            "--plugin",
            "local.attention",
            "--entrypoint",
            "picker",
            "--focus",
        ],
        check=False,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
