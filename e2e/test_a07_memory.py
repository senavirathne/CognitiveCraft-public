"""Keep A07 setup within the fixed native budget and leave other profiles alone."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).parent/"parallel_a"), *sys.path]):
    from lifecycle_connected import LifecycleHarness
    from recovery_native import HarvestHarness


class LifecycleMemory(unittest.TestCase):
    def options(self, profile):
        def base(h, root):
            h.env = {}
            h.a10_profile = profile
        with patch.object(HarvestHarness, "__init__", base):
            return LifecycleHarness(None).env["A06_NATIVE_JAVA_TOOL_OPTIONS"].split()

    def test_earlier_collection_and_page_return_only_on_the_lifecycle_profile(self):
        inherited = self.options("A06")
        self.assertIn("-XX:+UseZGC", inherited)
        self.assertIn("-XX:ConcGCThreads=1", inherited)
        self.assertTrue(any(v.startswith("-Xlog:gc*,safepoint:") for v in inherited))
        self.assertEqual(self.options("A07"), inherited + [
            "-XX:ZAllocationSpikeTolerance=4", "-XX:ZUncommitDelay=1"])
        for profile in ("A08", "A09", None):
            self.assertEqual(self.options(profile), inherited)
