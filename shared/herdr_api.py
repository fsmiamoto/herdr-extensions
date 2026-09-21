"""Small, argv-only Herdr CLI adapter shared by the local plugins."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: bytes = b""
    stderr: bytes = b""


class Runner(Protocol):
    def run(
        self,
        argv: Sequence[str],
        *,
        input_bytes: bytes | None = None,
        inherit_stderr: bool = False,
    ) -> CommandResult: ...


class SubprocessRunner:
    """Execute one argv vector without invoking a shell."""

    def run(
        self,
        argv: Sequence[str],
        *,
        input_bytes: bytes | None = None,
        inherit_stderr: bool = False,
    ) -> CommandResult:
        completed = subprocess.run(
            list(argv),
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=None if inherit_stderr else subprocess.PIPE,
            check=False,
        )
        return CommandResult(
            completed.returncode,
            completed.stdout,
            b"" if completed.stderr is None else completed.stderr,
        )


class HerdrError(RuntimeError):
    pass


def required_herdr_bin(env: Mapping[str, str] = os.environ) -> str:
    binary = env.get("HERDR_BIN_PATH")
    if not binary:
        raise HerdrError("HERDR_BIN_PATH is not set by Herdr")
    return binary


class HerdrClient:
    def __init__(self, binary: str, runner: Runner) -> None:
        self.binary = binary
        self.runner = runner

    def _call(self, *args: str) -> dict[str, Any]:
        argv = [self.binary, *args]
        result = self.runner.run(argv)
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace").strip()
            raise HerdrError(
                detail
                or f"Herdr command failed ({result.returncode}): {' '.join(args)}"
            )
        try:
            payload = json.loads(result.stdout)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise HerdrError(
                f"Herdr returned invalid JSON for {' '.join(args)}"
            ) from error
        if not isinstance(payload, dict):
            raise HerdrError(f"Herdr returned an invalid response for {' '.join(args)}")
        if payload.get("ok") is False:
            response_error = payload.get("error")
            if isinstance(response_error, dict):
                error_detail = response_error.get("message") or response_error.get(
                    "code"
                )
            else:
                error_detail = response_error
            raise HerdrError(str(error_detail or "Herdr reported an error"))
        response = payload.get("result", payload)
        if not isinstance(response, dict):
            raise HerdrError(f"Herdr returned an invalid result for {' '.join(args)}")
        return response

    @staticmethod
    def _list(response: dict[str, Any], key: str) -> list[dict[str, Any]]:
        value = response.get(key)
        if not isinstance(value, list) or not all(
            isinstance(item, dict) for item in value
        ):
            raise HerdrError(f"Herdr response is missing a valid '{key}' list")
        return value

    def workspaces(self) -> list[dict[str, Any]]:
        return self._list(self._call("workspace", "list"), "workspaces")

    def worktree_list(self, workspace_id: str) -> dict[str, Any]:
        response = self._call("worktree", "list", "--workspace", workspace_id)
        self._list(response, "worktrees")
        source = response.get("source")
        if source is not None and not isinstance(source, dict):
            raise HerdrError("Herdr response has an invalid worktree 'source'")
        return response

    def worktrees(self, workspace_id: str) -> list[dict[str, Any]]:
        return self.worktree_list(workspace_id)["worktrees"]

    def panes(self, workspace_id: str) -> list[dict[str, Any]]:
        return self._list(
            self._call("pane", "list", "--workspace", workspace_id), "panes"
        )

    def focus_workspace(self, workspace_id: str) -> None:
        self._call("workspace", "focus", workspace_id)

    def create_workspace(self, cwd: str) -> None:
        self._call("workspace", "create", "--cwd", cwd, "--focus")

    def agents(self) -> list[dict[str, Any]]:
        return self._list(self._call("agent", "list"), "agents")

    def agent(self, pane_id: str) -> dict[str, Any]:
        response = self._call("agent", "get", pane_id)
        agent = response.get("agent")
        if not isinstance(agent, dict):
            raise HerdrError("Herdr response is missing a valid 'agent'")
        return agent

    def focus_agent(self, pane_id: str) -> None:
        self._call("agent", "focus", pane_id)
