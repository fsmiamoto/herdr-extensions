"""Exercise Attention's actual raw-TTY rendering/input; never start/call Herdr."""

from __future__ import annotations

import errno
import json
import os
import re
import select
import struct
import subprocess
import sys
import time
import unittest

from support import ROOT


@unittest.skipUnless(os.name == "posix", "raw Attention input requires a Unix PTY")
class AttentionPtyTests(unittest.TestCase):
    def drive(self, *, cancel: bool, columns: int):
        import fcntl
        import pty
        import termios

        master, slave = pty.openpty()
        process = None
        output = bytearray()
        try:
            fcntl.ioctl(
                slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, columns, 0, 0)
            )
            code = r"""
import json, sys, termios
sys.path.insert(0, sys.argv[1])
import picker
entries = [dict(pane_id=f"opaque pane {i}", workspace_id="opaque workspace",
                tab_id="opaque tab", name="Claude", title=f"Task {i}", agent_status="idle")
           for i in range(40)]
snapshot = picker.labeled_snapshot(entries, [{"workspace_id": "opaque workspace", "label": "Repository",
                                            "worktree": {"checkout_path": "/synthetic/feature-auth"}}])
before = termios.tcgetattr(sys.stdin.fileno())
result = picker._tty_snapshot_selection(snapshot)
after = termios.tcgetattr(sys.stdin.fileno())
# macOS sets the transient PENDIN flag when restoring canonical mode.
for state in (before, after):
    state[3] &= ~getattr(termios, "PENDIN", 0)
restored = after == before
print("RESULT=" + json.dumps([result, restored]), flush=True)
"""
            # Herdr popup dimensions must win over stale parent-shell variables.
            env = dict(
                os.environ,
                TERM="xterm-256color",
                PYTHONIOENCODING="utf-8",
                COLUMNS="200",
                LINES="50",
            )
            env.pop("NO_COLOR", None)
            process = subprocess.Popen(
                [sys.executable, "-c", code, str(ROOT / "attention")],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                env=env,
            )
            os.close(slave)
            slave = -1

            def wait_for(needle: bytes):
                deadline = time.monotonic() + 8
                while needle not in output:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self.fail(
                            f"PTY timeout waiting for {needle!r}: {bytes(output)!r}"
                        )
                    readable, _, _ = select.select([master], [], [], remaining)
                    if not readable:
                        continue
                    try:
                        chunk = os.read(master, 65536)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        chunk = b""
                    if not chunk:
                        self.fail(
                            f"PTY closed waiting for {needle!r}: {bytes(output)!r}"
                        )
                    output.extend(chunk)

            wait_for(b"Esc")
            self.assertIn(b"Repository", output)
            self.assertIn(b"feature-auth", output)
            self.assertIn(b"\x1b[1;36;7m aa \x1b[0m", output)
            self.assertNotIn(b"agent_status", output)
            if cancel:
                os.write(master, b"\x1b")
            else:
                os.write(master, b"\t")
                wait_for(b"2/5")
                # A hidden, globally valid two-character label, including backspace.
                os.write(master, b"a\x7fas")
            wait_for(b"RESULT=")
            wait_for(b"]\r\n")
            process.wait(timeout=5)
            self.assertEqual(process.returncode, 0)
            decoded = bytes(output).decode("utf-8")
            result = json.loads(decoded.split("RESULT=", 1)[1].strip())
            expected = [None, "cancelled"] if cancel else ["as", "selected"]
            self.assertEqual(result, [expected, True])
            # Clear/home and style escapes are complete; all frame LFs use CRLF.
            frames = decoded.split("RESULT=", 1)[0]
            self.assertNotIn("\n", frames.replace("\r\n", ""))
            plain = re.sub(r"\x1b\[[0-9;]*[mJH]", "", frames)
            self.assertNotIn("\x1b", plain)
            for frame in frames.split("\x1b[2J\x1b[H")[1:]:
                self.assertLessEqual(len(frame.splitlines()), 23)
                self.assertEqual(frame.count("Repository"), 1)
                self.assertEqual(frame.count("feature-auth"), 1)
            self.assertTrue(all(len(line) <= columns for line in plain.splitlines()))
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            os.close(master)
            if slave >= 0:
                os.close(slave)

    def test_real_tty_page_expanded_label_and_restore(self):
        self.drive(cancel=False, columns=100)

    def test_real_tty_narrow_escape_and_restore(self):
        self.drive(cancel=True, columns=40)


if __name__ == "__main__":
    unittest.main()
