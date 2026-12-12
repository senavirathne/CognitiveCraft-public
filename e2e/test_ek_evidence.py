"""Fault-injection checks for the independent EK oracle only."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import ek_evidence as evidence


class CustodyTests(unittest.TestCase):
    def setUp(self):
        stack = {"slot":0, "item":"minecraft:wheat", "count":1, "patch":"{}"}
        self.rows = []
        for i in range(4):
            self.rows.append({"gameTick":5+i, "players":{p:{"survival":True,"slots":[]} for p in "ab"},
                "actors":[{"uuid":"v","alive":True,"pos":[6,201,6],"slots":[dict(stack)] if i == 2 else []},
                          {"uuid":"other","alive":True,"slots":[]}],
                "containerSlots":{"9,201,7":[dict(stack, count=1+int(i == 3))]},
                "crops":{"6,201,6":"Block{minecraft:air}" if i else "Block{minecraft:wheat}[age=7]"},
                "drops":[dict(stack, owner="v", pos=[6.5,201.3,6.5], uuid="drop", networkId=7)] if i==1 else []})
        self.events = [{"kind":"item-state","time":5,"data":self.rows[1]["drops"][0].copy()},
                       {"kind":"entity-remove","time":6,"data":{"networkIds":[7]}}]

    def verify(self):
        return evidence.reconcile(self.rows,self.events,actor="v",principals=["a","b"],
                                  source=[6,201,6], destination=[9,201,7])

    def test_credits_only_one_despite_prefill(self):
        self.assertEqual(1, self.verify()["credited"])

    def test_no_delivery_to_full_chest_requires_reconciled_carry(self):
        self.rows.pop()
        for row in self.rows:
            row["containerSlots"]["9,201,7"] = [
                {"item":"minecraft:melon_slice","slot":i,"count":1,"patch":"{}"} for i in range(27)]
        def verify():
            return evidence.reconcile(self.rows,self.events,actor="v",principals=["a","b"],
                                      source=[6,201,6],destination=[9,201,7],full=True)
        self.assertEqual(0, verify()["credited"])
        self.rows[1]["containerSlots"]["9,201,7"][0]["count"] = 2
        with self.assertRaises(ValueError): verify()
        self.rows[1]["containerSlots"]["9,201,7"][0]["count"] = 1
        self.rows[2]["actors"][0]["slots"] = []
        with self.assertRaises(ValueError): verify()

    def test_prefill_and_foreign_credit_rejected(self):
        self.rows[-1]["containerSlots"]["9,201,7"][0]["count"] = 1
        with self.assertRaises(ValueError): self.verify()
        self.rows[-1]["containerSlots"]["9,201,7"][0]["count"] = 3
        with self.assertRaises(ValueError): self.verify()

    def test_rejects_wrong_owner_or_missed_carrier(self):
        self.rows[1]["drops"][0]["owner"] = "other"
        with self.assertRaises(ValueError): self.verify()
        self.rows[1]["drops"][0]["owner"] = "v"
        self.rows[2]["actors"][0]["slots"] = []
        with self.assertRaises(ValueError): self.verify()

    def test_rejects_duplicate_packet_id_and_wrong_stack(self):
        self.events[0]["data"]["uuid"] = "unrelated"
        with self.assertRaises(ValueError): self.verify()
        self.events[0]["data"]["uuid"] = "drop"
        self.rows[2]["actors"][0]["slots"][0]["patch"] = "{custom}"
        with self.assertRaises(ValueError): self.verify()

    def test_rejects_unsampled_tick_or_missing_removal(self):
        self.rows[-1]["gameTick"] += 1
        with self.assertRaises(ValueError): self.verify()
        self.rows[-1]["gameTick"] -= 1
        self.events.pop()
        with self.assertRaises(ValueError): self.verify()

    def test_held_item_cannot_be_substituted(self):
        self.rows[2]["players"]["b"]["slots"] = copy.deepcopy(self.rows[2]["actors"][0]["slots"])
        with self.assertRaises(ValueError): self.verify()


class RepositoryTests(unittest.TestCase):
    def test_historical_reader_rejects_corrupt_body_or_pin(self):
        # Old fixture used solely for offline codec regression, never installed.
        with TemporaryDirectory() as directory, ZipFile(Path(__file__).parent/"environment/known-skill.zip") as fixture:
            for name in fixture.namelist():
                if name.startswith("game/world/data/cognitivecraft/skills/v1/"):
                    fixture.extract(name,directory)
            world = Path(directory)/"game/world"
            result = evidence.inventory(world)
            self.assertEqual(1,result["count"])
            ident = next(iter(result["bodies"]))
            self.assertEqual([ident],result["bodies"][ident]["closure"])
            root = world/"data/cognitivecraft/skills/v1"
            path = root/"bodies"/(ident+".json")
            original = path.read_bytes()
            path.write_bytes(original+b" ")
            with self.assertRaises(ValueError): evidence.inventory(world)
            path.write_bytes(original)
            manifest = json.loads((root/"manifest.json").read_bytes())
            manifest.pop("checksum")
            manifest["entries"][0]["pinned"].append(manifest["entries"][0]["ref"])
            manifest["checksum"] = evidence.sha(evidence.canonical(manifest))
            (root/"manifest.json").write_bytes(evidence.canonical(manifest))
            with self.assertRaises(ValueError): evidence.inventory(world)


class TrafficTests(unittest.TestCase):
    START = '21 1234.5 execve("/opt/java/openjdk/bin/java", ["java"], 0x0) = 0\n'
    STOP = '21 1234.6 +++ exited with 0 +++\n'
    FAILED = '22 1234.5 connect(12, {sa_family=AF_INET6, sin6_port=htons(11434)}, 28) = -1 ECONNREFUSED\n'

    def test_stopped_service_cannot_mask_connection_attempt(self):
        check = evidence.connections(self.START+self.STOP,fresh=False)
        self.assertEqual(0,check["connectAttempts"])
        with self.assertRaises(ValueError):
            evidence.connections(self.START+self.FAILED+self.STOP,fresh=False)
        self.assertEqual(1,evidence.connections(self.START+self.FAILED+self.STOP,fresh=True)["connectAttempts"])

    def test_missing_trace_or_child_invocation_fails(self):
        for bad in ("",self.START,self.STOP,self.START+self.START+self.STOP):
            with self.assertRaises(ValueError):
                evidence.connections(bad,fresh=False)
