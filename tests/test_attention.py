from __future__ import annotations

import unittest
from unittest import mock

from support import FakeRunner, PlannedCall, load_module, success

attention = load_module("attention_picker", "attention/picker.py")
# Loading the picker bootstraps the sibling shared/ import path.
from herdr_api import HerdrClient, HerdrError  # noqa: E402

BIN = "/safe/herdr"


def agent(
    pane_id: str,
    status: str,
    *,
    workspace_id: str | None = None,
    tab_id: str | None = None,
    name: str = "agent",
    title: str = "task",
    cwd: str = "/work",
) -> dict:
    workspace_id = workspace_id or pane_id.split(":")[0]
    tab_id = tab_id or f"{workspace_id}:t1"
    return {
        "pane_id": pane_id,
        "workspace_id": workspace_id,
        "tab_id": tab_id,
        "agent_status": status,
        "name": name,
        "title": title,
        "cwd": cwd,
    }


class PredicateAndDisplayTests(unittest.TestCase):
    def test_all_detected_agents_are_included_regardless_of_status(self):
        entries = [
            agent("w1:p1", "blocked"),
            agent("w1:p2", "done"),
            agent("w1:p3", "working"),
            agent("w1:p4", "idle"),
            agent("w1:p5", "unknown"),
            agent("w1:p6", "future-status"),
            agent("w1:p7", ""),
            agent("w1:p8", "unused"),
        ]
        del entries[-1]["agent_status"]
        targets = attention.attention_targets(entries)
        self.assertEqual(
            [item.pane_id for item in targets],
            ["w1:p1", "w1:p2", "w1:p3", "w1:p4", "w1:p5", "w1:p6", "w1:p7", "w1:p8"],
        )

    def test_duplicate_agent_names_remain_distinct_by_pane(self):
        entries = [
            agent("w2:p2", "done", name="same"),
            agent("w1:p8", "blocked", name="same"),
        ]
        snapshot = attention.labeled_snapshot(entries)
        self.assertEqual(len(snapshot), 2)
        self.assertEqual({item.target.pane_id for item in snapshot}, {"w1:p8", "w2:p2"})

    def test_render_identifies_destination_and_useful_context(self):
        snapshot = attention.labeled_snapshot(
            [
                agent(
                    "w3:p4",
                    "blocked",
                    tab_id="w3:t2",
                    name="reviewer",
                    title="Fix bug",
                    cwd="/tmp/project",
                )
            ],
            [{"workspace_id": "w3", "label": "Real workspace"}],
        )
        output = attention.render(snapshot)
        for value in ("WORKSPACE", "Real workspace", "reviewer", "Fix bug", "│", " a "):
            self.assertIn(value, output)
        for value in ("w=w3", "t=w3:t2", "p=w3:p4", "cwd=", "/tmp/project", "blocked"):
            self.assertNotIn(value, output)

    def test_render_omits_server_status(self):
        snapshot = attention.labeled_snapshot([agent("w1:p1", "blocked")])
        for output in (
            attention.render(snapshot),
            attention.paged_render(snapshot, page=0, page_size=10, width=200),
        ):
            self.assertIn(" a ", output)
            self.assertNotIn("blocked", output.lower())

    def test_render_strips_terminal_control_characters(self):
        snapshot = attention.labeled_snapshot(
            [agent("w1:p1", "done", title="bad\x1b[31m title", cwd="/x\ny")]
        )
        output = attention.render(snapshot)
        self.assertNotIn("\x1b", output)
        self.assertNotIn("/x\ny", output)

    def test_empty_snapshot_is_empty_and_never_mutates(self):
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"],
                    stdout=success({"type": "agent_list", "agents": []}),
                )
            ]
        )
        client = HerdrClient(BIN, runner)
        self.assertEqual(attention.labeled_snapshot(client.agents()), [])
        runner.assert_done()


class WorkspaceAndLayoutTests(unittest.TestCase):
    def test_workspace_mapping_is_by_exact_id_not_order_or_cwd(self):
        snapshot = attention.labeled_snapshot(
            [
                agent(
                    "opaque pane",
                    "idle",
                    workspace_id="opaque workspace",
                    cwd="/wrong/folder",
                )
            ],
            [
                {"workspace_id": "other", "label": "Wrong"},
                {"workspace_id": "opaque workspace", "label": "True workspace"},
            ],
        )
        self.assertEqual(snapshot[0].target.workspace, "True workspace")
        self.assertNotIn("folder", attention.render(snapshot))

    def test_missing_or_blank_workspace_metadata_uses_readable_fallback(self):
        entries = [
            agent("w1:p1", "idle", cwd="/tmp/repository/"),
            agent("w1:p2", "working", cwd="/tmp/different"),
            agent("w2:p1", "", cwd=""),
            agent("w3:p1", "", cwd="/"),
        ]
        snapshot = attention.labeled_snapshot(
            entries,
            [
                {"workspace_id": "w1", "label": " "},
                {"workspace_id": "w2", "label": None},
                {"label": "no ID"},
            ],
        )
        self.assertEqual(
            [item.target.workspace for item in snapshot],
            ["repository", "repository", "w2", "w3"],
        )

    def test_metadata_failures_preserve_every_agent_and_freshness(self):
        entries = [
            agent(f"w1:p{i}", status)
            for i, status in enumerate(
                ("idle", "working", "blocked", "done", "unknown", "future", "")
            )
        ]
        del entries[-1]["agent_status"]
        failures = [
            (1, b"", b"unavailable"),
            (0, b"invalid json", b""),
            (0, success({"workspaces": ["invalid row"]}), b""),
        ]
        for returncode, stdout, stderr in failures:
            with self.subTest(failure=(returncode, stdout)):
                runner = FakeRunner(
                    [
                        PlannedCall(
                            [BIN, "agent", "list"], stdout=success({"agents": entries})
                        ),
                        PlannedCall(
                            [BIN, "workspace", "list"], returncode, stdout, stderr
                        ),
                        PlannedCall(
                            [BIN, "worktree", "list", "--workspace", "w1"], returncode=1
                        ),
                        PlannedCall(
                            [BIN, "agent", "list"],
                            stdout=success({"agents": entries[:1]}),
                        ),
                        PlannedCall(
                            [BIN, "workspace", "list"],
                            stdout=success({"workspaces": []}),
                        ),
                        PlannedCall(
                            [BIN, "worktree", "list", "--workspace", "w1"], returncode=1
                        ),
                    ]
                )
                client = HerdrClient(BIN, runner)
                self.assertEqual(len(attention.fresh_snapshot(client)), len(entries))
                self.assertEqual(len(attention.fresh_snapshot(client)), 1)
                runner.assert_done()
        client = mock.Mock()
        client.agents.return_value = entries
        client.workspaces.side_effect = OSError("metadata unavailable")
        client.worktree_list.side_effect = OSError("metadata unavailable")
        self.assertEqual(len(attention.fresh_snapshot(client)), len(entries))

    def test_duplicate_workspace_labels_keep_minimal_distinguishing_suffix(self):
        entries = [
            agent("paneA", "idle", workspace_id="opaque-A"),
            agent("paneB", "idle", workspace_id="opaque-B"),
        ]
        metadata = [
            {"workspace_id": row["workspace_id"], "label": "Repository"}
            for row in entries
        ]
        snapshot = attention.labeled_snapshot(entries, metadata)
        self.assertEqual(
            [item.target.workspace_suffix for item in snapshot], ["A", "B"]
        )
        output = attention.render(snapshot, width=40)
        self.assertIn("Reposito… · A", output)
        self.assertIn("Reposito… · B", output)
        self.assertNotIn("opaque-", output)

    def test_long_workspace_labels_remain_distinct_after_clipping(self):
        entries = [
            agent("paneA", "idle", workspace_id="workspace-A"),
            agent("paneB", "idle", workspace_id="workspace-B"),
        ]
        snapshot = attention.labeled_snapshot(
            entries,
            [
                {
                    "workspace_id": "workspace-A",
                    "label": "herdr-extensions-feature-one",
                },
                {
                    "workspace_id": "workspace-B",
                    "label": "herdr-extensions-feature-two",
                },
            ],
        )
        output = attention.render(snapshot, width=100)
        self.assertIn("herdr-extensions-f… · A", output)
        self.assertIn("herdr-extensions-f… · B", output)
        self.assertEqual([item.target.pane_id for item in snapshot], ["paneA", "paneB"])
        # Disambiguation is global even when the collision is on another page.
        self.assertIn(" · B", attention.paged_render(snapshot, 1, 1, 100))

    def test_long_tasks_remain_distinct_after_clipping(self):
        snapshot = attention.labeled_snapshot(
            [
                agent(
                    "opaque-pane-A",
                    "idle",
                    workspace_id="w1",
                    name="Pi",
                    title="Implement the same long task one",
                ),
                agent(
                    "opaque-pane-B",
                    "working",
                    workspace_id="w1",
                    name="Pi",
                    title="Implement the same long task two",
                ),
            ]
        )
        output = attention.render(snapshot, width=46)
        self.assertIn("pane A", output)
        self.assertIn("pane B", output)
        self.assertNotIn("opaque-pane", output)
        self.assertNotIn("pane A", attention.render(snapshot, width=100))
        self.assertIn("pane B", attention.paged_render(snapshot, 1, 1, 46))
        self.assertTrue(
            all(attention._cell_width(line) <= 46 for line in output.splitlines())
        )

    def test_missing_title_falls_back_to_agent_without_repetition(self):
        entry = agent("w1:p1", "idle", name="", title="")
        entry["display_agent"] = "Claude"
        snapshot = attention.labeled_snapshot([entry])
        output = attention.render(snapshot)
        self.assertEqual(output.count("Claude"), 1)
        self.assertNotIn("title=", output)
        self.assertNotIn("Agent ·", output)
        entry["title"] = "Claude"
        self.assertEqual(
            attention.render(attention.labeled_snapshot([entry])).count("Claude"), 1
        )

    def test_only_identical_rows_get_short_opaque_disambiguators(self):
        entries = [
            agent("opaque !A", "idle", workspace_id="w1", tab_id="tab !X"),
            agent("opaque !B", "done", workspace_id="w1", tab_id="tab !X"),
            agent("opaque !C", "working", workspace_id="w1", title="Different task"),
        ]
        output = attention.render(attention.labeled_snapshot(entries))
        self.assertIn("pane A", output)
        self.assertIn("pane B", output)
        self.assertNotIn("pane C", output)
        self.assertNotIn("opaque", output)
        entries[1]["tab_id"] = "tab !Y"
        output = attention.render(attention.labeled_snapshot(entries))
        self.assertIn("tab X", output)
        self.assertIn("tab Y", output)

    def test_group_context_is_not_repeated_except_page_continuation(self):
        snapshot = attention.labeled_snapshot(
            [agent(f"w1:p{i}", "idle", title=f"Task {i}") for i in range(5)],
            [{"workspace_id": "w1", "label": "Repository"}],
        )
        for page in range(3):
            output = attention.paged_render(snapshot, page, 2, 80)
            self.assertEqual(output.count("Repository"), 1)
            self.assertLessEqual(len(output.splitlines()), 9)
            self.assertIn("Repository", output.splitlines()[4])

    def test_row_budgets_and_optional_group_spacing(self):
        snapshot = attention.labeled_snapshot(
            [agent(f"w{i}:p1", "idle", title=f"Task {i}") for i in range(30)]
        )
        for height in range(1, 30):
            size = attention._page_size(height)
            for page in range((len(snapshot) + size - 1) // size):
                output = attention.paged_render(
                    snapshot, page, size, 100, height=height
                )
                self.assertLessEqual(len(output.splitlines()), height)
                visible = snapshot[page * size : (page + 1) * size]
                for item in visible:
                    self.assertIn(f" {item.label} ", output)
        tight = attention.paged_render(snapshot[:2], 0, 2, 100, height=9).splitlines()
        roomy = attention.paged_render(snapshot[:2], 0, 2, 100, height=10).splitlines()
        self.assertEqual(len(tight), 9)
        self.assertEqual(len(roomy), 10)
        self.assertEqual(roomy[6].strip(), "│")

    def test_unicode_narrow_output_and_style_clipping(self):
        import re

        ansi = re.compile(r"\x1b\[[0-9;]*m")
        entry = agent(
            "w1:p1",
            "idle",
            name="Pi\x07\x1b]52;bad\x07",
            title="日本語 e\u0301 ♥\ufe0f 🐟\n\r\t\u202e title",
        )
        snapshot = attention.labeled_snapshot(
            [entry], [{"workspace_id": "w1", "label": "作業\x1b[31m"}]
        )
        with mock.patch.dict(attention.os.environ, {}, clear=True):
            for width in range(1, 101):
                plain = attention.paged_render(snapshot, 0, 1, width)
                colored = attention.paged_render(snapshot, 0, 1, width, color=True)
                self.assertEqual(ansi.sub("", colored), plain)
                self.assertNotIn("\x1b", plain)
                self.assertFalse(any(char in plain for char in "\x07\r\t\u202e"))
                self.assertTrue(
                    all(
                        attention._cell_width(line) <= width
                        for line in plain.splitlines()
                    )
                )
            colored = attention.render(snapshot, color=True)
            self.assertIn("\x1b[1;36;7m a \x1b[0m", colored)
            self.assertIn("\x1b[1m", colored)
            self.assertIn("\x1b[2m", colored)
        with mock.patch.dict(attention.os.environ, {"NO_COLOR": ""}):
            self.assertNotIn("\x1b", attention.render(snapshot, color=True))
        self.assertEqual(attention._clip_cells("♥\ufe0fX", 1), "")
        self.assertEqual(attention._clip_cells("♥\ufe0fX", 2), "♥\ufe0f")
        self.assertEqual(attention._clip_cells("\u0301x", 1), "x")

    def test_expanded_labels_select_globally_after_paging_and_backspace(self):
        self.assertTrue(attention.LABEL_ALPHABET.startswith("asdfghjkl"))
        snapshot = attention.labeled_snapshot(
            [agent(f"w1:p{i}", "idle") for i in range(50)]
        )
        selected = snapshot[-1]
        frames = []
        keys = iter(["\t", selected.label[0], "\x7f", *selected.label])
        result = attention.select_snapshot(
            snapshot, lambda: next(keys, ""), frames.append, page_size=3, width=70
        )
        self.assertEqual(result, (selected.label, "selected"))
        self.assertNotIn(f" {selected.label} ", frames[-1])
        self.assertEqual(len(frames), 2)


class WorktreeDisplayTests(unittest.TestCase):
    def test_shared_agent_cwd_does_not_merge_distinct_source_checkouts(self):
        entries = [
            agent(f"w{i}:p{pane}", "idle", cwd="/shared/tools")
            for i in (1, 2)
            for pane in (1, 2)
        ]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"], stdout=success({"workspaces": []})
                ),
                *[
                    PlannedCall(
                        [BIN, "worktree", "list", "--workspace", f"w{i}"],
                        stdout=success(
                            {
                                "source": {
                                    "source_workspace_id": f"w{i}",
                                    "source_checkout_path": path,
                                },
                                "worktrees": [{"path": path, "branch": branch}],
                            }
                        ),
                    )
                    for i, path, branch in (
                        (1, "/repo-main", "main"),
                        (2, "/repo-release", "release"),
                    )
                ],
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()  # One lookup per workspace, not per agent or shared cwd.
        self.assertEqual(
            [item.target.worktree for item in snapshot],
            ["main", "main", "release", "release"],
        )

    def test_shared_cwd_matching_returned_path_does_not_identify_workspace_checkout(
        self,
    ):
        entries = [agent(f"w{i}:p1", "idle", cwd="/repo-main") for i in (1, 2)]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"], stdout=success({"workspaces": []})
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w1"],
                    stdout=success(
                        {
                            "worktrees": [
                                {
                                    "path": "/repo-main",
                                    "branch": "main",
                                    "open_workspace_id": "w1",
                                }
                            ]
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w2"],
                    stdout=success(
                        {
                            "source": {
                                "source_workspace_id": "w2",
                                "source_checkout_path": "/repo-release",
                            },
                            "worktrees": [
                                {"path": "/repo-release", "branch": "release"}
                            ],
                        }
                    ),
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual(
            [item.target.worktree for item in snapshot], ["main", "release"]
        )

    def test_shared_agent_cwd_failure_does_not_suppress_other_workspace_success(self):
        entries = [
            agent(f"w{i}:p{pane}", "idle", cwd="/shared/tools")
            for i in (1, 2)
            for pane in (1, 2)
        ]
        for failure in (
            PlannedCall([BIN, "worktree", "list", "--workspace", "w1"], returncode=1),
            PlannedCall(
                [BIN, "worktree", "list", "--workspace", "w1"],
                stdout=success({"worktrees": []}),
            ),
        ):
            with self.subTest(failure=failure):
                runner = FakeRunner(
                    [
                        PlannedCall(
                            [BIN, "agent", "list"], stdout=success({"agents": entries})
                        ),
                        PlannedCall(
                            [BIN, "workspace", "list"],
                            stdout=success({"workspaces": []}),
                        ),
                        failure,
                        PlannedCall(
                            [BIN, "worktree", "list", "--workspace", "w2"],
                            stdout=success(
                                {
                                    "source": {
                                        "source_workspace_id": "w2",
                                        "source_checkout_path": "/repo-release",
                                    },
                                    "worktrees": [
                                        {"path": "/repo-release", "branch": "release"}
                                    ],
                                }
                            ),
                        ),
                    ]
                )
                snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
                runner.assert_done()
                self.assertEqual(
                    [item.target.worktree for item in snapshot],
                    ["", "", "release", "release"],
                )

    def test_ordinary_checkout_without_worktree_metadata_uses_source_per_workspace(
        self,
    ):
        # Installed-Herdr UAT shape: workspace list omits worktree on Git roots,
        # and the sole row names w1 even though the query was for w2.
        root = "/synthetic/herdr-extensions"
        entries = [
            agent(f"w{workspace}:p{pane}", "working", cwd=root)
            for workspace in (2, 3, 4)
            for pane in (1, 2)
        ]
        workspaces = [
            {
                "workspace_id": f"w{i}",
                "label": "herdr-extensions",
                "number": i,
                "pane_count": 2,
                "tab_count": 1,
            }
            for i in range(1, 5)
        ]
        response = {
            "type": "worktree_list",
            "source": {
                "repo_key": root + "/.git",
                "repo_name": "herdr-extensions",
                "repo_root": root,
                "source_checkout_path": root,
                "source_workspace_id": "w2",
            },
            "worktrees": [
                {
                    "branch": "main",
                    "is_bare": False,
                    "is_detached": False,
                    "is_linked_worktree": False,
                    "is_prunable": False,
                    "label": "herdr-extensions",
                    "open_workspace_id": "w1",
                    "path": root,
                }
            ],
        }
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success({"workspaces": workspaces}),
                ),
                *[
                    PlannedCall(
                        [BIN, "worktree", "list", "--workspace", f"w{i}"],
                        stdout=success(
                            {
                                **response,
                                "source": {
                                    **response["source"],
                                    "source_workspace_id": f"w{i}",
                                },
                            }
                        ),
                    )
                    for i in (2, 3, 4)
                ],
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()  # No w1 probe; one read per workspace, not per agent.
        self.assertEqual([item.target.worktree for item in snapshot], ["main"] * 6)
        self.assertEqual(
            [item.target.pane_id for item in snapshot],
            [row["pane_id"] for row in entries],
        )
        for page in range(6):
            output = attention.paged_render(snapshot, page, 1, 100)
            self.assertIn("main", output.splitlines()[5].split("│")[0])

    def test_source_checkout_not_cwd_or_open_workspace_is_authoritative(self):
        entries = [agent("w2:p1", "idle", cwd="/other-checkout")]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"], stdout=success({"workspaces": []})
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w2"],
                    stdout=success(
                        {
                            "source": {
                                "source_workspace_id": "w2",
                                "source_checkout_path": "/actual-root",
                            },
                            "worktrees": [
                                {
                                    "path": "/other-checkout",
                                    "branch": "wrong-cwd",
                                    "open_workspace_id": "other",
                                },
                                {
                                    "path": "/actual-root-extra",
                                    "branch": "wrong-prefix",
                                },
                                {
                                    "path": "/actual-root",
                                    "branch": "main",
                                    "open_workspace_id": "w1",
                                },
                            ],
                        }
                    ),
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual(snapshot[0].target.worktree, "main")

    def test_only_authoritative_checkout_metadata_and_returned_ids_share_results(self):
        entries = [
            agent("w2:p1", "idle", cwd="/repo/subdir"),
            agent("w3:p1", "idle", cwd="/repo/subdir"),
            agent("w4:p1", "idle", cwd="/linked"),
            agent("w5:p1", "idle", cwd="/unknown"),
            agent("w6:p1", "idle", cwd="/repo/subdir/nested"),
            agent("w7:p1", "idle", cwd="/repo-extra"),
        ]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success(
                        {
                            "workspaces": [
                                {
                                    "workspace_id": "w4",
                                    "worktree": {"checkout_path": "/linked"},
                                }
                            ]
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w2"],
                    stdout=success(
                        {
                            "source": {
                                "source_checkout_path": "/repo",
                                "source_workspace_id": "w2",
                            },
                            "worktrees": [
                                {
                                    "path": "/repo",
                                    "branch": "main",
                                    "open_workspace_id": "w1",
                                },
                                {"path": "/linked", "branch": "feature"},
                                {
                                    "path": "/detached",
                                    "branch": None,
                                    "label": "detached-tree",
                                    "is_detached": True,
                                    "open_workspace_id": "w5",
                                },
                            ],
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w3"], returncode=1
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w6"], returncode=1
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w7"], returncode=1
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual(
            [item.target.worktree for item in snapshot],
            ["main", "", "feature", "detached-tree", "", ""],
        )

    def test_no_metadata_failures_preserve_all_agents_and_probe_once_per_workspace(
        self,
    ):
        entries = [
            agent(f"w{i}:p{pane}", status, cwd="/same-checkout")
            for i, status in enumerate(
                ("idle", "working", "blocked", "done", "unknown", "future", "")
            )
            for pane in (1, 2)
        ]
        del entries[-1]["agent_status"]
        failures = [
            (1, b"", b"not a repository"),
            (0, b"invalid JSON", b""),
            (0, success({"worktrees": [None]}), b""),
            (0, success({"source": [], "worktrees": []}), b""),
            (
                0,
                success({"source": {"source_checkout_path": []}, "worktrees": []}),
                b"",
            ),
            (0, success({"worktrees": []}), b""),
        ]
        for returncode, stdout, stderr in failures:
            with self.subTest(response=stdout):
                runner = FakeRunner(
                    [
                        PlannedCall(
                            [BIN, "agent", "list"], stdout=success({"agents": entries})
                        ),
                        PlannedCall(
                            [BIN, "workspace", "list"],
                            stdout=success({"workspaces": []}),
                        ),
                        *[
                            PlannedCall(
                                [BIN, "worktree", "list", "--workspace", f"w{i}"],
                                returncode,
                                stdout,
                                stderr,
                            )
                            for i in range(7)
                        ],
                    ]
                )
                snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
                runner.assert_done()
                self.assertEqual(len(snapshot), len(entries))
                self.assertEqual(
                    [item.target.worktree for item in snapshot], [""] * len(entries)
                )
        client = mock.Mock()
        client.agents.return_value = entries
        client.workspaces.return_value = []
        client.worktree_list.side_effect = OSError("unavailable")
        self.assertEqual(len(attention.fresh_snapshot(client)), len(entries))
        self.assertEqual(
            client.worktree_list.call_args_list, [mock.call(f"w{i}") for i in range(7)]
        )

    def test_mixed_agent_cwds_and_wrong_source_id_do_not_invent_checkout_identity(self):
        entries = [
            agent("w1:p1", "idle", cwd="/repo"),
            agent("w1:p2", "idle", cwd="/other"),
            agent("w2:p1", "idle", cwd="/repo/subdir"),
        ]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"], stdout=success({"workspaces": []})
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w1"],
                    stdout=success(
                        {
                            "source": {
                                "source_workspace_id": "wrong-id",
                                "source_checkout_path": "/repo",
                            },
                            "worktrees": [
                                {
                                    "path": "/repo",
                                    "branch": "main",
                                    "open_workspace_id": "w1-extra",
                                }
                            ],
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w2"], returncode=1
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual([item.target.worktree for item in snapshot], ["", "", ""])

    def test_known_repo_metadata_wins_over_shared_agent_cwd(self):
        entries = [agent(f"w{i}:p1", "idle", cwd="/same-cwd") for i in range(1, 4)]
        workspaces = [
            {
                "workspace_id": "w2",
                "worktree": {
                    "repo_key": "A",
                    "repo_root": "/repo-A",
                    "checkout_path": "/repo-A",
                },
            },
            {
                "workspace_id": "w3",
                "worktree": {"repo_root": "/repo-A", "checkout_path": "/linked-A"},
            },
        ]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success({"workspaces": workspaces}),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w2"],
                    stdout=success(
                        {
                            "source": {
                                "source_workspace_id": "w2",
                                "source_checkout_path": "/repo-A",
                            },
                            "worktrees": [
                                {"path": "/repo-A", "branch": "main"},
                                {"path": "/linked-A", "branch": "topic"},
                            ],
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w1"],
                    stdout=success(
                        {
                            "source": {
                                "source_workspace_id": "w1",
                                "source_checkout_path": "/repo-B",
                            },
                            "worktrees": [{"path": "/repo-B", "branch": "other"}],
                        }
                    ),
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual(
            [item.target.worktree for item in snapshot], ["other", "main", "topic"]
        )

    def test_source_checkout_requires_exact_row_even_if_workspace_id_matches(self):
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"],
                    stdout=success({"agents": [agent("w1:p1", "idle")]}),
                ),
                PlannedCall(
                    [BIN, "workspace", "list"], stdout=success({"workspaces": []})
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w1"],
                    stdout=success(
                        {
                            "source": {"source_checkout_path": "/repo"},
                            "worktrees": [
                                {
                                    "path": "/repo-extra",
                                    "branch": "wrong",
                                    "open_workspace_id": "w1",
                                }
                            ],
                        }
                    ),
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual(snapshot[0].target.worktree, "")

    def test_failed_checkout_only_metadata_is_deduplicated(self):
        entries = [agent(f"w{i}:p1", "idle", cwd=f"/different-{i}") for i in (1, 2)]
        workspaces = [
            {"workspace_id": f"w{i}", "worktree": {"checkout_path": "/repo"}}
            for i in (1, 2)
        ]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success({"workspaces": workspaces}),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w1"], returncode=1
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual([item.target.worktree for item in snapshot], ["repo", "repo"])

    def test_no_metadata_discovery_and_failures_are_fresh_each_invocation(self):
        entries = [agent("w1:p1", "idle", cwd=""), agent("w2:p1", "working", cwd="")]
        calls = []
        for branch in ("main", "next"):
            calls.extend(
                [
                    PlannedCall(
                        [BIN, "agent", "list"], stdout=success({"agents": entries})
                    ),
                    PlannedCall(
                        [BIN, "workspace", "list"], stdout=success({"workspaces": []})
                    ),
                    PlannedCall(
                        [BIN, "worktree", "list", "--workspace", "w1"],
                        stdout=success(
                            {
                                "source": {
                                    "source_workspace_id": "w1",
                                    "source_checkout_path": "/repo",
                                },
                                "worktrees": [
                                    {"path": "/repo", "branch": branch, "label": "repo"}
                                ],
                            }
                        ),
                    ),
                    PlannedCall(
                        [BIN, "worktree", "list", "--workspace", "w2"], returncode=1
                    ),
                ]
            )
        runner = FakeRunner(calls)
        client = HerdrClient(BIN, runner)
        before, after = (
            attention.fresh_snapshot(client),
            attention.fresh_snapshot(client),
        )
        runner.assert_done()
        self.assertEqual([item.target.worktree for item in before], ["main", ""])
        self.assertEqual([item.target.worktree for item in after], ["next", ""])
        self.assertEqual(
            [item.label for item in before], [item.label for item in after]
        )

    def test_checkout_fallback_and_narrow_worktree_context(self):
        entries = [agent(f"w1:p{i}", "idle", title=f"Task {i}") for i in range(3)]
        snapshot = attention.labeled_snapshot(
            entries,
            [
                {
                    "workspace_id": "w1",
                    "label": "Repo",
                    "worktree": {
                        "checkout_path": "/absolute/private/topic/",
                        "branch": "unsupported-field",
                    },
                }
            ],
        )
        for page in range(3):
            output = attention.paged_render(snapshot, page, 1, 14)
            self.assertIn("Repo / topic", output)
            self.assertNotIn("unsupported-field", output)
            self.assertNotIn("private", output)
            self.assertTrue(
                all(attention._cell_width(line) <= 14 for line in output.splitlines())
            )
        output = attention.render(snapshot)
        self.assertEqual(output.count("topic"), 1)

    def test_failed_worktree_lookup_preserves_all_agents_and_checkout_fallback(self):
        entries = [
            agent(f"w{i % 2}:p{i}", status)
            for i, status in enumerate(
                ("idle", "working", "blocked", "done", "unknown", "future", "")
            )
        ]
        del entries[-1]["agent_status"]
        workspaces = [
            {
                "workspace_id": f"w{i}",
                "label": f"Repo {i}",
                "worktree": {
                    "repo_key": "same-repo",
                    "checkout_path": f"/private/checkout-{i}",
                },
            }
            for i in range(2)
        ]
        for returncode, stdout, stderr in (
            (1, b"", b"unavailable"),
            (0, b"invalid JSON", b""),
            (0, success({"worktrees": [None]}), b""),
            (0, success({"worktrees": {}}), b""),
            (0, success({"worktrees": []}), b""),
            (
                0,
                success(
                    {
                        "worktrees": [
                            {"path": "/private/checkout-0", "label": [], "branch": 12}
                        ]
                    }
                ),
                b"",
            ),
            (
                0,
                success(
                    {
                        "worktrees": [
                            {"path": "/private/checkout-0-extra", "label": "Wrong"}
                        ]
                    }
                ),
                b"",
            ),
        ):
            with self.subTest(response=(returncode, stdout)):
                runner = FakeRunner(
                    [
                        PlannedCall(
                            [BIN, "agent", "list"], stdout=success({"agents": entries})
                        ),
                        PlannedCall(
                            [BIN, "workspace", "list"],
                            stdout=success({"workspaces": workspaces}),
                        ),
                        PlannedCall(
                            [BIN, "worktree", "list", "--workspace", "w0"],
                            returncode,
                            stdout,
                            stderr,
                        ),
                    ]
                )
                snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
                runner.assert_done()
                self.assertEqual(
                    {item.target.pane_id for item in snapshot},
                    {row["pane_id"] for row in entries},
                )
                output = attention.render(snapshot)
                for expected in ("checkout-0", "checkout-1"):
                    self.assertIn(expected, output)
                self.assertNotIn("Wrong", output)
                self.assertNotIn("/private", output)
        client = mock.Mock()
        client.agents.return_value = entries
        client.workspaces.return_value = workspaces
        client.worktree_list.side_effect = OSError("unavailable")
        self.assertEqual(len(attention.fresh_snapshot(client)), len(entries))
        client.worktree_list.assert_called_once_with("w0")

    def test_missing_repo_or_worktree_metadata_probes_only_agent_workspaces(self):
        workspaces = [
            {"workspace_id": "w0", "worktree": {"checkout_path": "/some/topic"}},
            {"workspace_id": "w1", "worktree": None},
            {"workspace_id": "w2", "worktree": "invalid"},
            {"workspace_id": "w3", "worktree": {"repo_key": [], "repo_root": 3}},
            {"workspace_id": "unrelated", "worktree": {"repo_key": "known"}},
        ]
        entries = [agent(f"w{i}:p1", "idle") for i in range(4)]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success({"workspaces": workspaces}),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w0"], returncode=1
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w1"], returncode=1
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w2"], returncode=1
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w3"], returncode=1
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual(len(snapshot), 4)
        self.assertEqual(
            [item.target.worktree for item in snapshot], ["topic", "", "", ""]
        )

    def test_each_repo_is_looked_up_once_per_fresh_snapshot(self):
        entries = [agent(f"w{i}:p1", "idle") for i in range(3)]
        workspaces = [
            {
                "workspace_id": f"w{i}",
                "worktree": {
                    "repo_root": "/repo-A" if i < 2 else "/repo-B",
                    "checkout_path": f"/tree-{i}",
                },
            }
            for i in range(3)
        ]
        calls = []
        for revision in ("before", "after"):
            calls.extend(
                [
                    PlannedCall(
                        [BIN, "agent", "list"], stdout=success({"agents": entries})
                    ),
                    PlannedCall(
                        [BIN, "workspace", "list"],
                        stdout=success({"workspaces": workspaces}),
                    ),
                    PlannedCall(
                        [BIN, "worktree", "list", "--workspace", "w0"],
                        stdout=success(
                            {
                                "worktrees": [
                                    {"path": "/tree-0", "label": revision},
                                    {
                                        "path": "/tree-1",
                                        "label": "detached-tree",
                                        "branch": None,
                                        "is_detached": True,
                                    },
                                ]
                            }
                        ),
                    ),
                    PlannedCall(
                        [BIN, "worktree", "list", "--workspace", "w2"],
                        stdout=success(
                            {"worktrees": [{"path": "/tree-2", "label": "other"}]}
                        ),
                    ),
                ]
            )
        runner = FakeRunner(calls)
        client = HerdrClient(BIN, runner)
        before = attention.fresh_snapshot(client)
        after = attention.fresh_snapshot(client)
        runner.assert_done()
        self.assertEqual(
            [item.target.worktree for item in before],
            ["before", "detached-tree", "other"],
        )
        self.assertEqual(
            [item.target.worktree for item in after],
            ["after", "detached-tree", "other"],
        )
        self.assertEqual(
            [item.label for item in before], [item.label for item in after]
        )

    def test_worktree_control_unicode_and_width_safety(self):
        import re

        ansi = re.compile(r"\x1b\[[0-9;]*m")
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"],
                    stdout=success({"agents": [agent("w1:p1", "idle")]}),
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success(
                        {
                            "workspaces": [
                                {
                                    "workspace_id": "w1",
                                    "label": "Repo",
                                    "worktree": {"repo_key": "repo"},
                                }
                            ]
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "w1"],
                    stdout=success(
                        {
                            "worktrees": [
                                {
                                    "open_workspace_id": "w1",
                                    "label": "日本語 e\u0301 🐟\x1b[31m\n\r\t\u202e",
                                }
                            ]
                        }
                    ),
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        with mock.patch.dict(attention.os.environ, {}, clear=True):
            for width in range(1, 101):
                output = attention.paged_render(snapshot, 0, 1, width)
                colored = attention.paged_render(snapshot, 0, 1, width, color=True)
                self.assertEqual(ansi.sub("", colored), output)
                self.assertFalse(any(char in output for char in "\x1b\r\t\u202e"))
                self.assertTrue(
                    all(
                        attention._cell_width(line) <= width
                        for line in output.splitlines()
                    )
                )

    def test_worktree_lookup_is_repo_scoped_exact_and_repeated_on_continuation(self):
        workspace_id = "workspace ;$(no-shell) A"
        entries = [
            agent("paneA", "idle", workspace_id=workspace_id),
            agent("paneB", "working", workspace_id=workspace_id),
            agent("paneC", "unknown", workspace_id="workspace-B"),
        ]
        workspaces = [
            {
                "workspace_id": workspace_id,
                "label": "Repository",
                "worktree": {
                    "repo_key": "repo-1",
                    "checkout_path": "/checkouts/feature-a",
                },
            },
            {
                "workspace_id": "workspace-B",
                "label": "Other",
                "worktree": {
                    "repo_key": "repo-1",
                    "checkout_path": "/checkouts/feature-b",
                },
            },
            {"workspace_id": "no-agents", "worktree": {"repo_key": "unused-repo"}},
        ]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": entries})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success({"workspaces": workspaces}),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", workspace_id],
                    stdout=success(
                        {
                            "worktrees": [
                                {
                                    "path": "/not-a-match",
                                    "label": "Wrong",
                                    "open_workspace_id": workspace_id + "x",
                                },
                                {
                                    "path": "/checkouts/feature-a",
                                    "label": "feature/auth",
                                    "branch": "auth",
                                },
                                {
                                    "path": "/different/path",
                                    "label": "",
                                    "branch": "fix/sidebar",
                                    "open_workspace_id": "workspace-B",
                                },
                            ]
                        }
                    ),
                ),
            ]
        )
        snapshot = attention.fresh_snapshot(HerdrClient(BIN, runner))
        runner.assert_done()
        self.assertEqual(
            [item.target.pane_id for item in snapshot], ["paneA", "paneB", "paneC"]
        )
        for page in (0, 1):
            output = attention.paged_render(snapshot, page, 1, 100)
            self.assertIn("Repository", output.splitlines()[4].split("│")[0])
            self.assertIn("auth", output.splitlines()[5].split("│")[0])
            self.assertNotIn("feature/auth", output)
            self.assertNotIn("/checkouts/", output)
            self.assertNotIn("Wrong", output)
        self.assertIn("fix/sidebar", attention.paged_render(snapshot, 2, 1, 100))


class LabelTests(unittest.TestCase):
    def test_one_character_labels_when_population_fits(self):
        result = attention.labels(len(attention.LABEL_ALPHABET))
        self.assertEqual(len(result), len(attention.LABEL_ALPHABET))
        self.assertTrue(all(len(label) == 1 for label in result))
        self.assertEqual(len(set(result)), len(result))

    def test_multi_character_labels_are_fixed_width_unique_and_prefix_free(self):
        result = attention.labels(len(attention.LABEL_ALPHABET) + 7)
        self.assertTrue(all(len(label) == 2 for label in result))
        self.assertEqual(len(set(result)), len(result))
        self.assertFalse(
            any(
                left != right and right.startswith(left)
                for left in result
                for right in result
            )
        )

    def test_read_label_handles_partial_unknown_and_escape(self):
        keys = iter(["1", "2"])
        self.assertEqual(
            attention.read_label(["11", "12"], lambda: next(keys, "")),
            ("12", "selected"),
        )

        partial = iter(["1"])
        self.assertEqual(
            attention.read_label(["11", "12"], lambda: next(partial, "")),
            (None, "partial"),
        )

        unknown = iter(["x"])
        self.assertEqual(
            attention.read_label(["11", "12"], lambda: next(unknown, "")),
            (None, "unknown"),
        )

        escape = iter(["\x1b"])
        self.assertEqual(
            attention.read_label(["1"], lambda: next(escape, "")), (None, "cancelled")
        )

    def test_raw_frames_use_crlf_and_cell_aware_clipping(self):
        frame = attention._raw_frame("one\ntwo")
        self.assertNotIn("\n", frame.replace("\r\n", ""))
        self.assertEqual(attention._clip_cells("日本語", 5), "日本")
        self.assertEqual(attention._clip_cells("e\u0301x", 1), "e\u0301")

    def test_paged_picker_bounds_rows_and_tabs_to_hidden_targets(self):
        snapshot = attention.labeled_snapshot(
            [agent(f"w1:p{index + 1}", "done") for index in range(5)]
        )
        redraws = []
        keys = iter(["\t", snapshot[2].label])
        selected = attention.select_snapshot(
            snapshot,
            lambda: next(keys, ""),
            redraws.append,
            page_size=2,
            width=40,
        )
        self.assertEqual(selected, (snapshot[2].label, "selected"))
        self.assertEqual(len(redraws), 2)
        self.assertIn("1/3", redraws[0])
        self.assertIn("2/3", redraws[1])
        self.assertNotIn(f" {snapshot[2].label} ", redraws[0])
        self.assertIn(f" {snapshot[2].label} ", redraws[1])
        self.assertTrue(
            all(len(line) <= 40 for frame in redraws for line in frame.splitlines())
        )


class SnapshotAndFocusTests(unittest.TestCase):
    def test_main_reads_workspace_metadata_and_focuses_without_changing_argv(self):
        entry = agent(
            "opaque ;pane", "idle", workspace_id="exact workspace", tab_id="exact tab"
        )
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"], stdout=success({"agents": [entry]})
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success(
                        {
                            "workspaces": [
                                {
                                    "workspace_id": "exact workspace",
                                    "label": "Named workspace",
                                }
                            ]
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "exact workspace"],
                    returncode=1,
                ),
                PlannedCall(
                    [BIN, "agent", "get", "opaque ;pane"],
                    stdout=success({"agent": entry}),
                ),
                PlannedCall(
                    [BIN, "agent", "focus", "opaque ;pane"], stdout=success({})
                ),
            ]
        )

        def choose(snapshot):
            self.assertEqual(snapshot[0].target.workspace, "Named workspace")
            return snapshot[0].label, "selected"

        with (
            mock.patch.object(attention, "SubprocessRunner", return_value=runner),
            mock.patch.object(attention, "required_herdr_bin", return_value=BIN),
            mock.patch.object(attention, "_tty_snapshot_selection", side_effect=choose),
        ):
            self.assertEqual(attention.main(), 0)
        runner.assert_done()

    def test_snapshot_target_is_stable_when_source_objects_change(self):
        source = agent("w1:p3", "done", name="before")
        snapshot = attention.labeled_snapshot([source])
        source["pane_id"] = "w9:p9"
        source["name"] = "after"
        self.assertEqual(snapshot[0].target.pane_id, "w1:p3")
        self.assertEqual(snapshot[0].target.agent, "before")

    def test_exact_identity_is_revalidated_then_exact_pane_is_focused(self):
        selected = attention.attention_targets(
            [agent("w2:p7", "done", tab_id="w2:t3")]
        )[0]
        current = agent("w2:p7", "idle", tab_id="w2:t3", name="changed-name")
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "get", "w2:p7"],
                    stdout=success({"type": "agent_get", "agent": current}),
                ),
                PlannedCall(
                    [BIN, "agent", "focus", "w2:p7"],
                    stdout=success({"type": "agent_focus"}),
                ),
            ]
        )
        self.assertTrue(
            attention.focus_if_unchanged(selected, HerdrClient(BIN, runner))
        )
        runner.assert_done()

    def test_changed_pane_workspace_or_tab_is_not_focused(self):
        selected = attention.attention_targets([agent("w1:p2", "blocked")])[0]
        for field in ("pane_id", "workspace_id", "tab_id"):
            with self.subTest(field=field):
                changed = agent("w1:p2", "blocked")
                changed[field] = "different-opaque-id"
                runner = FakeRunner(
                    [
                        PlannedCall(
                            [BIN, "agent", "get", "w1:p2"],
                            stdout=success({"agent": changed}),
                        )
                    ]
                )
                self.assertFalse(
                    attention.focus_if_unchanged(selected, HerdrClient(BIN, runner))
                )
                runner.assert_done()

    def test_disappeared_target_is_safe_and_never_focuses(self):
        selected = attention.attention_targets([agent("w1:p2", "done")])[0]
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "get", "w1:p2"],
                    returncode=1,
                    stderr=b"agent not found",
                )
            ]
        )
        with self.assertRaisesRegex(HerdrError, "agent not found"):
            attention.focus_if_unchanged(selected, HerdrClient(BIN, runner))
        runner.assert_done()

    def test_fresh_list_snapshot_precedes_get_and_focus(self):
        pane_id = "opaque pane;$(no-shell)/'雪"
        listed = agent(
            pane_id, "idle", workspace_id="opaque workspace", tab_id="opaque tab"
        )
        runner = FakeRunner(
            [
                PlannedCall(
                    [BIN, "agent", "list"],
                    stdout=success({"type": "agent_list", "agents": [listed]}),
                ),
                PlannedCall(
                    [BIN, "workspace", "list"],
                    stdout=success(
                        {
                            "workspaces": [
                                {
                                    "workspace_id": "opaque workspace",
                                    "label": "Workspace",
                                }
                            ]
                        }
                    ),
                ),
                PlannedCall(
                    [BIN, "worktree", "list", "--workspace", "opaque workspace"],
                    returncode=1,
                ),
                PlannedCall(
                    [BIN, "agent", "get", pane_id],
                    stdout=success({"type": "agent_get", "agent": listed}),
                ),
                PlannedCall(
                    [BIN, "agent", "focus", pane_id],
                    stdout=success({}),
                ),
            ]
        )
        client = HerdrClient(BIN, runner)
        snapshot = attention.fresh_snapshot(client)
        chosen, outcome = attention.read_label(
            [snapshot[0].label], iter([snapshot[0].label]).__next__
        )
        self.assertEqual(outcome, "selected")
        target = next(item.target for item in snapshot if item.label == chosen)
        self.assertTrue(attention.focus_if_unchanged(target, client))
        runner.assert_done()


if __name__ == "__main__":
    unittest.main()
