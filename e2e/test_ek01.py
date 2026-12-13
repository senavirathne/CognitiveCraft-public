"""Public regression and synthetic transport checks. No player outcome is inferred here."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import UUID
import unittest
from unittest.mock import patch

import ek01

from ek.transport import project, link
from ek00 import traffic
from ek_evidence import canonical, sha
from ek01 import A, B, STICK, assert_visible, changed_pack, gateway_trace, public_example, request


class Ingress(unittest.TestCase):
    def test_role_bindings_have_no_method_identifier_or_order_selector(self):
        self.assertEqual("/aivillage kernel procedure actor stick 1 2 3 oak_planks 4 5 6 from 7 8 9",
                         request("actor", [7,8,9], ("stick", [1,2,3]), ("oak_planks", [4,5,6])))

    def test_public_baseline_requires_both_players_and_individual_commands(self):
        tree = ["make-planks", "make-sticks"]
        for other in (tree[:1], tree + ["inference"], tree + ["enroll"]):
            with self.assertRaisesRegex(AssertionError, "individual outcomes"):
                assert_visible({A:tree + ["procedure"], B:other})
        with self.assertRaisesRegex(AssertionError, "no bounded procedure"):
            assert_visible({A:tree + ["procedure"], B:tree})
        assert_visible({p:tree + ["procedure"] for p in (A, B)})

    def test_predecessor_observation_is_saved_before_failure(self):
        class Previous:
            citizens = {A:"actor"}
            def client_snapshot(self, player):
                return {"tree":{"kernel":["make-planks", "make-sticks"]}}
            def command(self, player, text, pattern):
                return "Incorrect argument for command"
            def quiet(self, n):
                self.tick += n
            def snapshot(self):
                return {"players":{A:{"runs":{}}}, "gameTick":self.tick, "containerSlots":{},
                        "generationCalls":self.tick if self.changed else 0}

        with TemporaryDirectory() as tmp:
            h = Previous()
            h.root = Path(tmp)
            h.tick, h.changed = 1, False
            with self.assertRaisesRegex(AssertionError, "no bounded procedure"):
                public_example(h)
            record = json.loads((h.root/"cases/W01-INGRESS/request.json").read_text())
            self.assertEqual([0,0], record["calls"])
            h.changed = True
            with self.assertRaisesRegex(AssertionError, "changed the world"):
                public_example(h)


class AssignmentContract(unittest.TestCase):
    def test_only_a_disjoint_rebinding_of_the_same_goals_is_allowed(self):
        # Synthetic coordinates outside the arena. Do not sample the reviewer's population.
        sources = [[80, 70, 60], [90, 70, 60]]
        outputs = [[n, 70, 65] for n in (82, 84, 92, 94)]
        fake = {"source":sources[0], "left":["stick", outputs[0]], "right":["oak_planks", outputs[1]],
                "reuse":{"source":sources[1], "right":["stick", outputs[2]], "left":["oak_planks", outputs[3]]}}
        with patch.multiple(ek01, SOURCES=sources, DESTINATIONS=outputs):
            first, second = ek01.read_assignment(fake)
            self.assertEqual(first.product, second.product)
            self.assertEqual(outputs[2], second.roles[STICK])
            for override in ({"method":"m0"}, {"right":["m0", outputs[2]]},
                             {"left":["oak_planks", outputs[0]]}, {"source":sources[0]},
                             {"source":[90.0, 70, 60]}, {"source":outputs[0]},
                             {"left":["stick", outputs[2]], "right":["oak_planks", outputs[3]]},
                             {"right":["crafting_table", outputs[2]]}):
                with self.subTest(override=override), self.assertRaises(AssertionError):
                    ek01.read_assignment({**fake, "reuse":{**fake["reuse"], **override}})

    def test_default_single_item_yield_in_native_codec_is_preserved_on_the_original(self):
        original = {ek01.TABLE:{"result":{"id":ek01.TABLE}}, "pack":{"pack_format":1}}
        with TemporaryDirectory() as tmp:
            changed_pack(Path(tmp), original, ek01.TABLE)
            target = Path(tmp)/"datapacks/ek-compatibility/data/minecraft/recipe/crafting_table.json"
            self.assertEqual({"id":ek01.TABLE, "count":2}, json.loads(target.read_bytes())["result"])
            self.assertNotIn("count", original[ek01.TABLE]["result"])


class PublicControls(unittest.TestCase):
    def test_recipe_copy_changes_only_the_declared_yield(self):
        original = {STICK:{"pattern":["X","X"],"result":{"id":STICK,"count":4}},
                    "pack":{"description":"compatibility fixture","pack_format":1}}
        sealed = copy.deepcopy(original)
        with TemporaryDirectory() as tmp:
            world = Path(tmp)
            changed_pack(world, original)
            self.assertEqual(sealed, original)
            sealed[STICK]["result"]["count"] = 3
            root = world/"datapacks/ek-compatibility"
            self.assertEqual(sealed[STICK], json.loads((root/"data/minecraft/recipe/stick.json").read_bytes()))
            self.assertEqual({"pack":original["pack"]}, json.loads((root/"pack.mcmeta").read_bytes()))
            with self.assertRaisesRegex(AssertionError, "prior recipe"):
                changed_pack(world, original)

    def test_failed_direct_connection_to_the_provider_also_disqualifies_reuse(self):
        with TemporaryDirectory() as tmp:
            h = SimpleNamespace(root=Path(tmp), topology="compose", env={"EK_INFERENCE_PORT":"11435"},
                                compose=lambda *_: SimpleNamespace(stdout="", stderr=""))
            server = h.root/"server"
            server.mkdir()
            (server/"observations.jsonl").write_text('{"pid":21,"time":1234550}\n')
            (server/"connections-21.log").write_text(
                '21 1234.5 execve("/opt/java/openjdk/bin/java", ["java"], 0x0) = 0\n'
                '22 1234.6 connect(1, {sin_port=htons(11435)}, 28) = -1 ECONNREFUSED\n'
                '21 1234.7 +++ exited with 0 +++\n')
            with self.assertRaisesRegex(AssertionError, "direct access"):
                traffic(h, "replay", family="W01-PUBLIC")

    def test_gateway_trace_binds_each_receipt_to_the_run_method_and_time(self):
        expected = ["a"*64, "b"*64]
        rows, log = [], []
        for i, stage in enumerate(["WITHDRAW", "CRAFT", "DEPOSIT"] * 2):
            rid = str(UUID(int=i+1))
            rows.append({"receiptId":rid, "runId":"trial", "stage":stage})
            log.append(f"PROCEDURE_EFFECT run=trial method={expected[i//3]} receipt={rid} stage={stage} tick={i}")
        with TemporaryDirectory() as tmp:
            h = SimpleNamespace(root=Path(tmp), family="public", server_log=lambda: "\n".join(lines))
            path = h.root/"cases/public/learn.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"view":{"resourceReceipts":rows}}))
            lines = list(log)
            self.assertEqual("trial", gateway_trace(h, "learn", expected)["run"])
            for lines in (log[1:], log + log[:1],
                          [log[0].replace(expected[0], expected[1]), *log[1:]],
                          [log[0].replace("trial", "other"), *log[1:]],
                          [log[0].replace("tick=0", "tick=9"), *log[1:]]):
                with self.assertRaises(AssertionError):
                    gateway_trace(h, "learn", expected)


class ProviderEvidence(unittest.TestCase):
    def setUp(self):
        methods = [{"choice":"m0"}, {"choice":"m1"}]
        prompt = {"request":"private input ignored", "goals":[], "methods":methods}
        self.sent = canonical({"messages":[{"content": json.dumps(prompt)}],
                               "format":{"properties":{"calls":{}}}})
        self.calls = [{"choice":"m1", "from":"source", "to":"other"},
                      {"choice":"m0", "from":"other", "to":"destination"}]
        self.reply = canonical({"message":{"content":json.dumps({"calls":self.calls})}, "private":"hidden"})
        self.refs = [{"sha256":c*64} for c in "ab"]
        self.ir = {"dependencies":self.refs, "body":[{"op":"call", "kind":"skill", "ref":ref,
                    "args":{"source":{"param":call["from"]}, "destination":{"param":call["to"]}}}
                    for call, ref in zip(self.calls, reversed(self.refs))] + [{"op":"result","value":{"param":"amount"}}]}

    def test_only_redacted_proposal_and_digests_survive(self):
        row = project(self.sent, self.reply, 200)
        self.assertEqual(sha(self.reply), row["outputSha256"])
        self.assertNotIn(b"private", canonical(row))
        self.assertNotIn(b"hidden", canonical(row))
        self.assertEqual(self.calls, row["calls"])
        self.assertEqual(["b"*64, "a"*64], link(row, self.ir, {"a"*64,"b"*64})["selected"])

    def test_reordered_rebound_or_substituted_body_cannot_match(self):
        row = project(self.sent, self.reply, 200)
        for mutation in ("order", "from", "pin", "missing"):
            ir = copy.deepcopy(self.ir)
            if mutation == "order":
                ir["body"][:2] = ir["body"][1::-1]
            if mutation == "from":
                ir["body"][1]["args"]["source"]["param"] = "source"
            if mutation == "pin":
                ir["body"][1]["ref"]["sha256"] = "f"*64
            if mutation == "missing":
                ir["dependencies"].pop()
            with self.assertRaises(ValueError, msg=mutation):
                link(row, ir, {"a"*64,"b"*64})

    def test_malformed_or_injected_response_retains_only_a_digest(self):
        for value in ["broken", '{"calls":[],"calls":[]}', "{}", json.dumps({"calls":self.calls, "extra":"private"}),
                      json.dumps({"calls":[self.calls[0], dict(self.calls[1], choice="private")]})]:
            raw = canonical({"message":{"content":value}})
            row = project(self.sent, raw, 200)
            self.assertNotIn(b"private", canonical(row))
            self.assertNotIn("calls", row)
            self.assertEqual(sha(raw), row["outputSha256"])
            with self.assertRaises(ValueError):
                link(row, self.ir, {"a"*64,"b"*64})
