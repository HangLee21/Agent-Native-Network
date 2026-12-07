import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tools.mobile_gateway.control_guard import ControlGuard, ControlBusy

class RecoveryGate(unittest.TestCase):
    def test_any_recovery_marker_blocks_control(self):
        with tempfile.TemporaryDirectory() as root:
            gate = Path(root) / "recovery-in-progress"
            gate.write_text('{"state":"released"}', encoding="utf-8")
            self.assertTrue(ControlGuard(root).busy())
            with self.assertRaises(ControlBusy):
                ControlGuard(root).acquire()

    def test_unresolved_demo_blocks_control(self):
        with tempfile.TemporaryDirectory() as root:
            evidence = Path(root) / "evidence"
            evidence.mkdir()
            (evidence / ".demo-unresolved").write_text("{}", encoding="utf-8")
            with self.assertRaises(ControlBusy):
                ControlGuard(root).acquire()

    def test_filesystem_error_blocks_control(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(Path, "lstat", side_effect=PermissionError("denied")):
                with self.assertRaises(ControlBusy):
                    ControlGuard(root).acquire()

    def test_dangling_symlink_blocks_control(self):
        with tempfile.TemporaryDirectory() as root:
            gate = Path(root) / "recovery-in-progress"
            try:
                gate.symlink_to(Path(root) / "missing")
            except OSError:
                self.skipTest("symlink unavailable")
            with self.assertRaises(ControlBusy):
                ControlGuard(root).acquire()

    def test_fresh_install_allows_control(self):
        with tempfile.TemporaryDirectory() as root:
            guard = ControlGuard(root)
            guard.acquire()
            guard.release()

if __name__ == "__main__":
    unittest.main()
