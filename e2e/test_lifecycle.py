"""Regression for a second native chunk unload during player return."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from lifecycle import wait_for_reload


def citizen(generation, tick, event, actor="original"):
    return {"actor": actor, "owner": "owner", "displayName": "Ada",
            "availability": "LOADED" if event == "LOAD" else "UNLOADED",
            "lifecycle": {"tick": tick, "event": event, "generation": generation,
                          "source": "CHUNK_UNLOAD" if event == "UNLOAD" else "ENTITY_LOAD",
                          "acknowledged": 7}}


class ReloadTest(unittest.TestCase):
    def replay(self, *rows):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "server").mkdir()
            with (root / "server/observations.jsonl").open("w") as stream:
                for row in rows:
                    sample = {"gameTick": row["lifecycle"]["tick"] + 1,
                              "knownPlayers": {"A": {"lifecycle": {"id": row}}}}
                    stream.write(json.dumps(sample) + "\n")
            harness = SimpleNamespace(root=root, wait=lambda check, reason, timeout: check())
            return wait_for_reload(harness, "A", "id", citizen(3, 1, "LOAD"), citizen(3, 2, "UNLOAD"))

    def test_single_and_repeated_native_cycles(self):
        self.assertEqual(self.replay(citizen(4, 3, "LOAD")), citizen(4, 3, "LOAD"))
        extra = citizen(4, 3, "UNLOAD")
        self.assertEqual(self.replay(extra, extra, citizen(5, 4, "LOAD")), citizen(5, 4, "LOAD"))

    def test_unexplained_jump_or_changed_entity_fails(self):
        for rows in [(citizen(5, 4, "LOAD"),), (citizen(4, 3, "LOAD", "other"),),
                     (citizen(4, 3, "MISSING"), citizen(5, 4, "LOAD"))]:
            with self.assertRaises(AssertionError):
                self.replay(*rows)
