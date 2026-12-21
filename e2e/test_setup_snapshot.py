"""Delivery of a console request and publication of a server observation are separate events."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from suite import Harness, atomic, read


def handoff(root, snapshots, *, active=False):
    h = Harness.__new__(Harness)
    h.root = root
    h.family = "W03-PUBLIC"
    (root/"ek-custody").touch()
    h.actions_active = active
    h.event = Mock()
    h.snapshot = Mock(side_effect=snapshots)
    calls = []
    operators = root/"server/game/ops.json"
    atomic(operators, [{"name":"PlayerA"}, {"name":"PlayerB"}])

    def wait(check, reason, timeout=40):
        calls.append(timeout)
        if len(calls) == 1:
            sent = read(root/"server/control.json")
            atomic(root/"server/control-ack.json", {"id":sent["id"], "sent":True})
        for attempt in range(6):
            if attempt:
                atomic(operators, [])
            try:
                value = check()
            except StopIteration:
                break
            if value:
                return value
        raise TimeoutError(reason)

    h.wait = wait
    with patch("suite.time.time_ns", return_value=1797887940391000000):
        h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    return h, calls


class SetupSnapshotTest(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def test_only_first_fresh_frame_matters_even_if_stock_is_wrong(self):
        stale = {"time":1797887939957, "gameTick":1085, "containerSlots":{}}
        queued = {"time":1797887940267, "gameTick":1090, "containerSlots":{"a":[]}}
        invalid = {"time":1797887940516, "gameTick":1095, "containerSlots":{"a":[1]}}
        h, waits = handoff(self.root, [stale, queued, invalid])
        self.assertEqual(3, h.snapshot.call_count)
        self.assertTrue(all(0 < timeout <= 40 for timeout in waits))
        self.assertEqual("setup-observation", h.event.call_args.args[0])
        self.assertEqual(1095, h.event.call_args.args[1]["gameTick"])

    def test_missing_post_handoff_snapshot_fails_setup(self):
        with self.assertRaises(TimeoutError):
            handoff(self.root, [None, {"time":1797887940391, "gameTick":1090}])

    def test_live_permission_change_keeps_original_observation_window(self):
        h, waits = handoff(self.root, [], active=True)
        h.snapshot.assert_not_called()
        self.assertEqual(1, len(waits))
