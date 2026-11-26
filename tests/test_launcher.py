from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import launcher


class LauncherTest(unittest.TestCase):
    def test_pick_data_root_creates_writable_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = launcher.pick_data_root(Path(tmp))
            self.assertEqual(root, Path(tmp) / "data")
            self.assertTrue(root.is_dir())
            probe = root / "probe.txt"
            probe.write_text("ok", encoding="utf-8")
            self.assertEqual(probe.read_text(encoding="utf-8"), "ok")

    def test_pick_port_returns_usable_port(self):
        port = launcher.pick_port(8765)
        self.assertGreater(port, 0)
        self.assertLess(port, 65536)

    def test_console_alive_false_for_unused_port(self):
        self.assertFalse(launcher.console_alive(1))
        self.assertFalse(launcher.console_alive(0))

    def test_read_running_port_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(launcher.read_running_port(Path(tmp)))


if __name__ == "__main__":
    unittest.main()
