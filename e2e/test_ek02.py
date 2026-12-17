import unittest
from ek02 import assert_discovery


class Discovery(unittest.TestCase):
    def test_predecessor_and_disagreement(self):
        record = dict(commands=["procedure", "chat"], suggestions=[], reply="Hello.")
        with self.assertRaisesRegex(AssertionError, "No contextual"):
            assert_discovery(record, "work", True)
        record["commands"].append("learned")
        assert_discovery(record, "work", False)
        record["suggestions"].append("work")
        with self.assertRaisesRegex(AssertionError, "Clarification"):
            assert_discovery(record, "work", True)
        record["reply"] = "Learned work"
        assert_discovery(record, "work", True)
        with self.assertRaisesRegex(AssertionError, "Unexpected"):
            assert_discovery(record, "work", False)
