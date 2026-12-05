import tempfile
import unittest
from pathlib import Path
from unittest import mock

import full_conversation_client as client  # puts e2e/ on sys.path


class Harness:
    """Fresh frames one tick apart; the job turns terminal at a chosen tick."""
    def __init__(self, root, terminal_at):
        self.root, self.tick, self.terminal_at = root, 100, terminal_at

    def snapshot(self):
        self.tick += 1
        return {"gameTick": self.tick}

    def wait(self, condition, reason, timeout=None):
        return condition()

    def job(self, job_id):
        return {"state": "SUCCEEDED" if self.tick >= self.terminal_at else "RUNNING"}


class MotionCaptureTest(unittest.TestCase):
    def test_keeps_a_frame_taken_after_the_job_finished(self):
        # J06 attempt 5: the last kept frame was one tick before the native arrival.
        with tempfile.TemporaryDirectory() as root, mock.patch.object(client.suite, "atomic"):
            h = Harness(Path(root), terminal_at=110)
            frames = client.motion(h, "S11/approach.json", 600, original="job")
        terminal = next(f["gameTick"] for f in frames if f["gameTick"] >= 110)
        self.assertGreater(frames[-1]["gameTick"], terminal)


if __name__ == "__main__":
    unittest.main()
