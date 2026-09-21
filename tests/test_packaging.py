from __future__ import annotations

import subprocess
import tomllib
import unittest
from unittest import mock

from support import ROOT, load_module


class ManifestTests(unittest.TestCase):
    def test_two_separate_valid_minimum_version_popup_manifests(self):
        expected = {
            "projects": ("local.projects", "Open project"),
            "attention": ("local.attention", "Open attention"),
        }
        for directory, (plugin_id, action_title) in expected.items():
            with self.subTest(plugin=directory):
                path = ROOT / directory / "herdr-plugin.toml"
                data = tomllib.loads(path.read_text())
                self.assertEqual(data["id"], plugin_id)
                self.assertEqual(data["min_herdr_version"], "0.9.1")
                self.assertEqual(data["platforms"], ["linux", "macos"])
                self.assertEqual(data["actions"][0]["title"], action_title)
                self.assertEqual(data["actions"][0]["command"], ["python3", "open.py"])
                self.assertEqual(data["panes"][0]["placement"], "popup")
                self.assertEqual(data["panes"][0]["command"], ["python3", "picker.py"])

    def test_openers_use_injected_binary_and_argv(self):
        cases = [
            ("projects_opener", "projects/open.py", "local.projects"),
            ("attention_opener", "attention/open.py", "local.attention"),
        ]
        for module_name, path, plugin_id in cases:
            with self.subTest(plugin=plugin_id):
                opener = load_module(module_name, path)
                completed = subprocess.CompletedProcess([], 0)
                with (
                    mock.patch.dict(
                        opener.os.environ,
                        {"HERDR_BIN_PATH": "/path with spaces/herdr"},
                        clear=True,
                    ),
                    mock.patch.object(
                        opener.subprocess, "run", return_value=completed
                    ) as run,
                ):
                    self.assertEqual(opener.main(), 0)
                run.assert_called_once_with(
                    [
                        "/path with spaces/herdr",
                        "plugin",
                        "pane",
                        "open",
                        "--plugin",
                        plugin_id,
                        "--entrypoint",
                        "picker",
                        "--focus",
                    ],
                    check=False,
                )

    def test_openers_fail_without_injected_binary(self):
        for module_name, path in (
            ("projects_opener_missing", "projects/open.py"),
            ("attention_opener_missing", "attention/open.py"),
        ):
            opener = load_module(module_name, path)
            with (
                mock.patch.dict(opener.os.environ, {}, clear=True),
                mock.patch.object(opener.subprocess, "run") as run,
            ):
                self.assertEqual(opener.main(), 1)
                run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
