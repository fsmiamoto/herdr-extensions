from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_module(name: str, relative_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {relative_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@dataclass
class PlannedCall:
    argv: list[str]
    returncode: int = 0
    stdout: bytes = b""
    stderr: bytes = b""


class FakeRunner:
    def __init__(self, calls: Sequence[PlannedCall] = ()):
        self.planned = list(calls)
        self.seen: list[tuple[list[str], bytes | None, bool]] = []

    def run(self, argv, *, input_bytes=None, inherit_stderr=False):
        from herdr_api import CommandResult

        actual = list(argv)
        self.seen.append((actual, input_bytes, inherit_stderr))
        if not self.planned:
            raise AssertionError(f"unexpected command: {actual!r}")
        planned = self.planned.pop(0)
        if actual != planned.argv:
            raise AssertionError(f"expected command {planned.argv!r}, got {actual!r}")
        return CommandResult(planned.returncode, planned.stdout, planned.stderr)

    def assert_done(self):
        if self.planned:
            raise AssertionError(
                f"commands not run: {[call.argv for call in self.planned]!r}"
            )


def success(result: dict) -> bytes:
    return json.dumps({"ok": True, "result": result}).encode()
