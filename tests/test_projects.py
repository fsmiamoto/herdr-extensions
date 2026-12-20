from __future__ import annotations

import fcntl
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from support import FakeRunner, PlannedCall, load_module, success

projects = load_module("projects_picker", "projects/picker.py")
# Loading the picker bootstraps the sibling shared/ import path.
from herdr_api import HerdrClient, HerdrError  # noqa: E402

BIN = "/safe/herdr"


def workspace(workspace_id: str, number: int, label: str = "anything") -> dict:
    return {"workspace_id": workspace_id, "number": number, "label": label}


def pane(pane_id: str, cwd: str | None) -> dict:
    return {"pane_id": pane_id, "cwd": cwd}


class DiscoveryTests(unittest.TestCase):
    def test_direct_children_include_non_git_and_special_names(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = ["ordinary", "with spaces", "dot.name", "日本語"]
            for name in names:
                (root / name).mkdir()
            (root / "ordinary" / "nested").mkdir()
            (root / "a-file").write_text("not a directory")

            found = projects.discover_projects(root)

            self.assertCountEqual([path.name for path in found], names)
            self.assertNotIn("nested", [path.name for path in found])
            self.assertFalse((root / "ordinary" / ".git").exists())

    def test_directory_symlink_is_included_but_file_symlink_is_not(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            tempfile.TemporaryDirectory() as target_dir,
        ):
            root = Path(directory)
            target = Path(target_dir)
            file_target = target / "file"
            file_target.write_text("x")
            (root / "linked-dir").symlink_to(target, target_is_directory=True)
            (root / "linked-file").symlink_to(file_target)

            found = projects.discover_projects(root)

            self.assertEqual([path.name for path in found], ["linked-dir"])

    def test_missing_root_is_clear_error(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing"
            with self.assertRaisesRegex(projects.ProjectError, "not a directory"):
                projects.discover_projects(missing)

    def test_config_file_and_environment_override(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config"
            config.mkdir()
            (config / "root").write_text("~/somewhere\n")
            from_file = projects.configured_root(
                {"HERDR_PLUGIN_CONFIG_DIR": str(config)}
            )
            from_env = projects.configured_root(
                {
                    "HERDR_PLUGIN_CONFIG_DIR": str(config),
                    "HERDR_PROJECTS_ROOT": "/env/root",
                }
            )
            self.assertEqual(from_file, Path.home() / "somewhere")
            self.assertEqual(from_env, Path("/env/root"))


class SelectionTests(unittest.TestCase):
    def test_real_fzf_renders_and_selects_visible_cv_match(self):
        self.assertIsNotNone(
            shutil.which("fzf"), "Install fzf 0.60.0+ to run the full suite"
        )
        version = subprocess.run(
            ["fzf", "--version"], capture_output=True, text=True, check=True, timeout=5
        ).stdout
        match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:\s|$)", version)
        self.assertIsNotNone(match, f"Unrecognized fzf version: {version!r}")
        self.assertGreaterEqual(
            tuple(map(int, match.groups())), (0, 60, 0), "Install fzf 0.60.0+"
        )

        paths = [Path("/root/alpha"), Path("/root/cv"), Path("/root/zeta")]
        child, terminal = os.forkpty()
        if child == 0:
            try:
                os.environ["TERM"] = "xterm-256color"
                os.environ.pop("FZF_DEFAULT_OPTS", None)
                os.environ.pop("FZF_DEFAULT_OPTS_FILE", None)
                selected = projects.pick_project(paths, projects.SubprocessRunner())
                marker = f"\r\nSELECTED={selected.name if selected else '<none>'}\r\n"
                os.write(1, marker.encode())
                os._exit(0)
            except BaseException as error:
                os.write(1, f"\r\nCHILD_ERROR={error!r}\r\n".encode())
                os._exit(1)

        output = bytearray()

        def read_until(needle: bytes, timeout: float = 5.0) -> None:
            deadline = time.monotonic() + timeout
            while needle not in output and time.monotonic() < deadline:
                ready, _, _ = select.select([terminal], [], [], 0.1)
                if ready:
                    try:
                        output.extend(os.read(terminal, 65536))
                    except OSError:
                        break
            self.assertIn(needle, output, output.decode(errors="replace"))

        try:
            fcntl.ioctl(
                terminal,
                __import__("termios").TIOCSWINSZ,
                struct.pack("HHHH", 30, 100, 0, 0),
            )
            read_until(b"Projects>")
            os.write(terminal, b"cv")
            read_until(b"1/3")
            os.write(terminal, b"\r")
            read_until(b"SELECTED=cv")
        finally:
            try:
                os.close(terminal)
            finally:
                try:
                    os.kill(child, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(child, 0)

    def test_fzf_receives_nul_delimited_exact_names(self):
        paths = [Path("/root/a space"), Path("/root/日本語")]
        runner = FakeRunner(
            [
                PlannedCall(
                    [
                        "fzf",
                        "--read0",
                        "--print0",
                        "--no-multi",
                        "--delimiter=\t",
                        "--nth=1..",
                        "--with-nth=2..",
                        "--accept-nth=1",
                        "--layout=reverse",
                        "--border=none",
                        "--height=100%",
                        "--prompt=Projects> ",
                    ],
                    stdout=b"1\0",
                )
            ]
        )
        selected = projects.pick_project(paths, runner)
        self.assertEqual(selected, paths[1])
        self.assertEqual(
            runner.seen[0][1], b"0\ta space\0" + b"1\t" + os.fsencode("日本語") + b"\0"
        )
        self.assertTrue(runner.seen[0][2])

    def test_opaque_index_is_not_ambiguous_when_display_bytes_are_replaced(self):
        paths = [Path(os.fsdecode(b"/root/bad-\xff")), Path("/root/bad-�")]
        argv = [
            "fzf",
            "--read0",
            "--print0",
            "--no-multi",
            "--delimiter=\t",
            "--nth=1..",
            "--with-nth=2..",
            "--accept-nth=1",
            "--layout=reverse",
            "--border=none",
            "--height=100%",
            "--prompt=Projects> ",
        ]
        runner = FakeRunner([PlannedCall(argv, stdout=b"0\0")])
        self.assertIs(projects.pick_project(paths, runner), paths[0])
        self.assertTrue(runner.seen[0][1].startswith(b"0\tbad-\xff\0"))

    def test_escape_or_no_choice_has_no_selection(self):
        runner = FakeRunner(
            [
                PlannedCall(
                    [
                        "fzf",
                        "--read0",
                        "--print0",
                        "--no-multi",
                        "--delimiter=\t",
                        "--nth=1..",
                        "--with-nth=2..",
                        "--accept-nth=1",
                        "--layout=reverse",
                        "--border=none",
                        "--height=100%",
                        "--prompt=Projects> ",
                    ],
                    returncode=130,
                )
            ]
        )
        self.assertIsNone(projects.pick_project([Path("/root/a")], runner))

    def test_fzf_error_and_unknown_output_are_safe(self):
        argv = [
            "fzf",
            "--read0",
            "--print0",
            "--no-multi",
            "--delimiter=\t",
            "--nth=1..",
            "--with-nth=2..",
            "--accept-nth=1",
            "--layout=reverse",
            "--border=none",
            "--height=100%",
            "--prompt=Projects> ",
        ]
        with self.assertRaisesRegex(projects.ProjectError, "fzf failed"):
            projects.pick_project(
                [Path("/root/a")], FakeRunner([PlannedCall(argv, returncode=2)])
            )
        with self.assertRaisesRegex(projects.ProjectError, "outside"):
            projects.pick_project(
                [Path("/root/a")], FakeRunner([PlannedCall(argv, stdout=b"999\0")])
            )


class ActivationTests(unittest.TestCase):
    def test_checkout_path_distinguishes_worktrees_and_skips_pane_lookup(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            checkout = repo / "linked"
            alias = repo / "symlink"
            checkout.mkdir()
            alias.symlink_to(checkout, target_is_directory=True)
            workspaces = [
                {
                    **workspace(f"w{number}", number),
                    "worktree": {"repo_root": str(repo), "checkout_path": str(path)},
                }
                for number, path in enumerate([checkout, repo], 1)
            ]
            for selected, expected in [(repo, "w2"), (alias, "w1")]:
                with self.subTest(selected=selected):
                    runner = FakeRunner(
                        [
                            PlannedCall(
                                [BIN, "workspace", "list"],
                                stdout=success({"workspaces": workspaces}),
                            ),
                            PlannedCall(
                                [BIN, "workspace", "focus", expected],
                                stdout=success({}),
                            ),
                        ]
                    )
                    self.assertEqual(
                        projects.activate_project(selected, HerdrClient(BIN, runner)),
                        "focused",
                    )
                    runner.assert_done()

    def test_invalid_checkout_path_fails_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            record = {**workspace("w1", 1), "worktree": {"checkout_path": ""}}
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success({"workspaces": [record]}),
                    ),
                ]
            )
            with self.assertRaisesRegex(projects.ProjectError, "invalid checkout"):
                projects.activate_project(Path(directory), HerdrClient(BIN, runner))
            runner.assert_done()

    def test_canonical_cwd_reuses_workspace_and_ignores_label(self):
        with tempfile.TemporaryDirectory() as directory:
            real = Path(directory) / "real"
            alias = Path(directory) / "selected alias"
            real.mkdir()
            alias.symlink_to(real, target_is_directory=True)
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success(
                            {
                                "type": "workspace_list",
                                "workspaces": [workspace("w7", 7, "wrong label")],
                            }
                        ),
                    ),
                    PlannedCall(
                        [BIN, "pane", "list", "--workspace", "w7"],
                        stdout=success(
                            {"type": "pane_list", "panes": [pane("w7:p9", str(real))]}
                        ),
                    ),
                    PlannedCall(
                        [BIN, "workspace", "focus", "w7"],
                        stdout=success({"type": "workspace_focus"}),
                    ),
                ]
            )
            action = projects.activate_project(alias, HerdrClient(BIN, runner))
            self.assertEqual(action, "focused")
            runner.assert_done()

    def test_duplicate_canonical_matches_use_workspace_number_then_id(self):
        with tempfile.TemporaryDirectory() as directory:
            selected = Path(directory)
            workspaces = [workspace("w9", 9), workspace("w2b", 2), workspace("w2a", 2)]
            calls = [
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success({"workspaces": workspaces}),
                ),
                PlannedCall(
                    [BIN, "pane", "list", "--workspace", "w2a"],
                    stdout=success({"panes": [pane("w2a:p2", str(selected))]}),
                ),
                PlannedCall(
                    [BIN, "pane", "list", "--workspace", "w2b"],
                    stdout=success({"panes": [pane("w2b:p1", str(selected))]}),
                ),
                PlannedCall(
                    [BIN, "pane", "list", "--workspace", "w9"],
                    stdout=success({"panes": [pane("w9:p1", str(selected))]}),
                ),
                PlannedCall(
                    [BIN, "workspace", "focus", "w2a"],
                    stdout=success({}),
                ),
            ]
            projects.activate_project(selected, HerdrClient(BIN, FakeRunner(calls)))

    def test_older_pane_in_second_tab_does_not_override_first_tab(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success({"workspaces": [workspace("w1", 1)]}),
                    ),
                    PlannedCall(
                        [BIN, "pane", "list", "--workspace", "w1"],
                        stdout=success(
                            {
                                "panes": [
                                    {**pane("w1:p9", directory), "tab_id": "w1:t1"},
                                    {**pane("w1:p2", "/other"), "tab_id": "w1:t2"},
                                ]
                            }
                        ),
                    ),
                    PlannedCall([BIN, "workspace", "focus", "w1"], stdout=success({})),
                ]
            )
            self.assertEqual(
                projects.activate_project(project, HerdrClient(BIN, runner)), "focused"
            )
            runner.assert_done()

    def test_lowest_public_pane_number_supplies_workspace_root(self):
        with tempfile.TemporaryDirectory() as directory:
            selected = Path(directory)
            other = selected / "other"
            other.mkdir()
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success({"workspaces": [workspace("w1", 1)]}),
                    ),
                    PlannedCall(
                        [BIN, "pane", "list", "--workspace", "w1"],
                        stdout=success(
                            {
                                "panes": [
                                    pane("w1:p8", str(other)),
                                    pane("w1:p2", str(selected)),
                                ]
                            }
                        ),
                    ),
                    PlannedCall([BIN, "workspace", "focus", "w1"], stdout=success({})),
                ]
            )
            self.assertEqual(
                projects.activate_project(selected, HerdrClient(BIN, runner)), "focused"
            )

    def test_alphabetic_public_pane_ids_use_herdr_bijective_order(self):
        with tempfile.TemporaryDirectory() as directory:
            selected = Path(directory)
            other = selected / "other"
            other.mkdir()
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success({"workspaces": [workspace("w1", 1)]}),
                    ),
                    PlannedCall(
                        [BIN, "pane", "list", "--workspace", "w1"],
                        stdout=success(
                            {
                                "panes": [
                                    pane("w1:pG", str(other)),
                                    pane("w1:p9", str(selected)),
                                ]
                            }
                        ),
                    ),
                    PlannedCall([BIN, "workspace", "focus", "w1"], stdout=success({})),
                ]
            )
            self.assertEqual(
                projects.activate_project(selected, HerdrClient(BIN, runner)), "focused"
            )
            self.assertEqual(projects._pane_number("w1:p10"), 64)

    def test_invalid_public_pane_id_fails_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success({"workspaces": [workspace("w1", 1)]}),
                    ),
                    PlannedCall(
                        [BIN, "pane", "list", "--workspace", "w1"],
                        stdout=success({"panes": [pane("w1:pI", str(directory))]}),
                    ),
                ]
            )
            with self.assertRaisesRegex(projects.ProjectError, "invalid pane id"):
                projects.activate_project(Path(directory), HerdrClient(BIN, runner))
            runner.assert_done()

    def test_label_match_does_not_cause_reuse_and_create_uses_exact_argv_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected = root / "evil $(touch PWNED); project"
            selected.mkdir()
            different = root / "different"
            different.mkdir()
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success(
                            {"workspaces": [workspace("w1", 1, selected.name)]}
                        ),
                    ),
                    PlannedCall(
                        [BIN, "pane", "list", "--workspace", "w1"],
                        stdout=success({"panes": [pane("w1:p1", str(different))]}),
                    ),
                    PlannedCall(
                        [BIN, "workspace", "create", "--cwd", str(selected), "--focus"],
                        stdout=success({}),
                    ),
                ]
            )
            action = projects.activate_project(selected, HerdrClient(BIN, runner))
            self.assertEqual(action, "created")
            self.assertFalse((root / "PWNED").exists())
            self.assertEqual(runner.seen[-1][0][-2], str(selected))

    def test_lookup_happens_after_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            selected = Path(directory) / "chosen"
            selected.mkdir()
            fzf_argv = [
                "fzf",
                "--read0",
                "--print0",
                "--no-multi",
                "--delimiter=\t",
                "--nth=1..",
                "--with-nth=2..",
                "--accept-nth=1",
                "--layout=reverse",
                "--border=none",
                "--height=100%",
                "--prompt=Projects> ",
            ]
            runner = FakeRunner(
                [
                    PlannedCall(fzf_argv, stdout=b"0\0"),
                    PlannedCall(
                        [BIN, "workspace", "list"], stdout=success({"workspaces": []})
                    ),
                    PlannedCall(
                        [BIN, "workspace", "create", "--cwd", str(selected), "--focus"],
                        stdout=success({}),
                    ),
                ]
            )
            choice = projects.pick_project([selected], runner)
            projects.activate_project(choice, HerdrClient(BIN, runner))
            self.assertEqual(runner.seen[0][0][0], "fzf")
            self.assertEqual(runner.seen[1][0], [BIN, "workspace", "list"])

    def test_lookup_error_never_creates_or_focuses(self):
        with tempfile.TemporaryDirectory() as directory:
            selected = Path(directory)
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"], returncode=1, stderr=b"offline"
                    )
                ]
            )
            with self.assertRaisesRegex(HerdrError, "offline"):
                projects.activate_project(selected, HerdrClient(BIN, runner))
            self.assertEqual(len(runner.seen), 1)

    def test_missing_root_pane_cwd_fails_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = FakeRunner(
                [
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success({"workspaces": [workspace("w1", 1)]}),
                    ),
                    PlannedCall(
                        [BIN, "pane", "list", "--workspace", "w1"],
                        stdout=success({"panes": [pane("w1:p1", None)]}),
                    ),
                ]
            )
            with self.assertRaisesRegex(projects.ProjectError, "has no cwd"):
                projects.activate_project(Path(directory), HerdrClient(BIN, runner))
            runner.assert_done()


if __name__ == "__main__":
    unittest.main()
