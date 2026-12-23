"""The changed-bread control must leave the lesson citizen out of Baker's work."""
import unittest
from unittest.mock import Mock, patch

import ek06


class SetupComplete(Exception):
    pass


class LegacySetup(unittest.TestCase):
    def test_restore_only_the_idle_citizen_before_enrollment(self):
        h = Mock(entities={ek06.A: "original-farmer"})
        h.wait.side_effect = SetupComplete
        with patch("ek06.probes"), patch("ek06.installed_copy", return_value={"grids": [{"count": 2}]}):
            with self.assertRaises(SetupComplete):
                ek06.changed_legacy(h, None, {ek06.BREAD: {}})
        self.assertFalse(h.actions_active)
        h.command.assert_not_called()
        h.console.assert_called_once()
        batch = h.console.call_args.args[0]
        self.assertEqual([s for s in batch if s.startswith("tp ") and "PlayerB" not in s],
                         ["tp original-farmer 2.5 201 2.5"])
        gate = "setblock 2 201 4 minecraft:oak_fence_gate[facing=south,open=false]"
        self.assertLess(batch.index(gate), batch.index("tp original-farmer 2.5 201 2.5"))
        self.assertIn("setblock 10 201 7 minecraft:crafting_table", batch)
        self.assertEqual(sum(s.endswith("minecraft:wheat[age=7]") for s in batch), 32)
