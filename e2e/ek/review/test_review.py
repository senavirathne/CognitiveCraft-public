"""Synthetic reviewer tests. Never call the real population or obtain draw entropy."""
import copy
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import oracle as o
import review as r


class Selection(unittest.TestCase):
    @staticmethod
    def toys(excluded=frozenset()):
        return r.population(["a", "b"], ["c", "d", "e", "f"], "base", ("red", "blue"), excluded)

    def test_complete_enumeration_and_exclusions(self):
        toys = self.toys()
        self.assertEqual(len(set(map(o.canonical, toys))), 192)
        self.assertEqual(len(set(map(r.ask_id, toys))), 48)
        for selected in toys:
            self.assertEqual({selected["source"], selected["reuse"]["source"]}, {"a", "b"})
            self.assertEqual({s[k][1] for s in (selected, selected["reuse"]) for k in ("left", "right")},
                             {"c", "d", "e", "f"})
            self.assertEqual(selected["left"][0], selected["reuse"]["right"][0])
        omitted = r.ask_id(toys[0])
        self.assertTrue(all(omitted not in (r.ask_id(i), r.ask_id(i["reuse"])) for i in self.toys({omitted})))
        with self.assertRaises(o.Violation):
            self.toys(set(map(r.ask_id, toys)))

    def test_extra_stores_preserve_all_prior_bindings_and_freshness(self):
        eligible = ["c", "d", "e", "f", "g", "h"]
        choices = r.population(["a", "b"], eligible, "base", ("red", "blue"), frozenset())
        self.assertEqual(len(choices), 2880)
        self.assertTrue(set(map(o.canonical, self.toys())).issubset(set(map(o.canonical, choices))))
        excluded = set(map(r.ask_id, self.toys()))
        for case in r.population(["a", "b"], eligible, "base", ("red", "blue"), excluded):
            self.assertEqual(len({row[key][1] for row in (case, case["reuse"]) for key in ("left", "right")}), 4)
            self.assertFalse({r.ask_id(case), r.ask_id(case["reuse"])} & excluded)

    def test_uniform_rejection_and_domain_separation(self):
        with patch.object(r.hmac, "digest", side_effect=[b"\xff"*32, bytes(32)]) as mock:
            self.assertEqual(r.pick(["x", "y", "z"], bytes(32), b"synthetic"), "x")
            self.assertEqual(mock.call_count, 2)
        options = self.toys()
        synthetic = o.sha(b"test fixture")
        a, b = r.choose(options, synthetic, bytes(32), bytes(range(32)))
        self.assertEqual((a, None), r.choose(options, synthetic, bytes(32)))
        self.assertTrue({r.ask_id(a), r.ask_id(a["reuse"])}.isdisjoint({r.ask_id(b), r.ask_id(b["reuse"])}))

    def test_review_history_preflight_rejects_a_mixed_commit_before_selection(self):
        review = "e2e/ek/review/review.py"
        with patch.object(r.secrets, "token_bytes") as entropy:
            for paths in (review + "\n.github/workflows/ci.yml", "e2e/ek/lineage.py\n" + review):
                with patch.object(r, "git", side_effect=["plan", paths]):
                    with self.assertRaisesRegex(o.Violation, "separate reviewer commit"):
                        r.reviewer_commit("candidate")
            with patch.object(r, "git", return_value="candidate"):
                with self.assertRaises(o.Violation):
                    r.reviewer_commit("candidate")
            with patch.object(r, "git", side_effect=["plan", review, "", ""]) as git:
                self.assertEqual(r.reviewer_commit("candidate"), "plan")
                git.assert_any_call("merge-base", "--is-ancestor", r.PREDECESSOR, "plan")
                git.assert_any_call("merge-base", "--is-ancestor", "plan", "candidate")
            entropy.assert_not_called()

    def test_prerequisite_error_cannot_draw(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(r.secrets, "token_bytes") as entropy:
            root = Path(tmp)
            with patch.object(r, "vault", return_value=root / "private"), patch.object(
                    r, "software", side_effect=o.Violation("unfrozen")):
                with self.assertRaisesRegex(o.Violation, "unfrozen"):
                    r.draw(root)
                entropy.assert_not_called()
                with self.assertRaises(FileExistsError):
                    r.draw(root)

    def test_invalid_acquired_journal_stops_before_population_or_entropy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(r, "vault", return_value=root / "private"), patch.object(
                    r, "software", return_value=({}, {})), patch.object(r, "Capture") as capture, patch.object(
                    r, "pool") as population, patch.object(r.secrets, "token_bytes") as entropy:
                capture.return_value.prerequisites.side_effect = o.Violation("invalid saved participant log")
                with self.assertRaisesRegex(o.Violation, "participant log"):
                    r.draw(root)
                population.assert_not_called()
                entropy.assert_not_called()
                self.assertEqual(list((root / "review").iterdir()), [])
                self.assertEqual(list((root / "private").iterdir()), [])

    def test_private_opening_and_tamper_detection_on_toy_universe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sink = io.BytesIO()
            with patch.object(r, "vault", return_value=root / "private"), patch.object(
                    r, "software", return_value=({}, {})), patch.object(r, "Capture") as capture, patch.object(
                    r, "pool", return_value=self.toys()), patch.object(r, "immutable_prefix", return_value={}), patch.object(
                    r.sys, "stdout") as output, patch.object(
                    r.secrets, "token_bytes", side_effect=[bytes(32), bytes(range(32))]):
                capture.return_value.prerequisites.return_value = {}
                output.buffer = sink
                r.draw(root)
                report = {}
                _, selected = r.open_selection(root, report)
                self.assertEqual(o.decode(sink.getvalue()), selected)
                self.assertNotIn(bytes(range(32)).hex().encode(), o.canonical(report))
                self.assertNotIn("opening", o.read(root / "review/commitment.json"))
                (root / "review/freeze.json").write_bytes(b"{}\n")
                with self.assertRaises(o.Violation):
                    r.open_selection(root, {})


class Native(unittest.TestCase):
    def setUp(self):
        self.people = {"players": {o.A: "p", o.B: "q"}, "entities": {o.A: "x", o.B: "y"}}
        self.stores = [[10, 3, -8], [11, 3, -8], [12, 3, -8]]

    def test_saved_chests_across_chunk_and_region_boundaries(self):
        expected = {"15,201,0": [], "16,201,0": o.stack(o.LOG, 1), "19,201,0": [], "-1,201,512": []}
        def region(file, x, z):
            self.assertEqual(file.name, f"r.{x//32}.{z//32}.mca")
            boxes = [{"id": "minecraft:chest", "x": a, "y": 201, "z": b}
                     for a,b in ((15,0), (16,0), (19,0), (-1,512)) if (a//16,b//16) == (x,z)]
            if x == 1:
                boxes[0]["Items"] = [{"id": o.LOG, "Slot": 0, "count": 1}]
            return {"xPos": x, "zPos": z, "block_entities": boxes}

        with tempfile.TemporaryDirectory() as name, patch.object(o, "native_chunk", side_effect=region) as chunks:
            result = o.saved(Path(name), expected, {})
            self.assertEqual(result["chests"], o.sha(o.canonical(expected)))
            self.assertEqual(chunks.call_count, 3)
            with self.assertRaisesRegex(o.Violation, "stock disagreement"):
                o.saved(Path(name), {**expected, "16,201,0": []}, {})
            with self.assertRaisesRegex(o.Violation, "stock disagreement"):
                o.saved(Path(name), {**expected, "17,201,0": []}, {})

    def test_misplaced_and_duplicate_saved_chests_are_rejected(self):
        box = {"id": "minecraft:chest", "x": 16, "y": 201, "z": 0}
        for boxes in ([dict(box, x=15), box], [box, box], [dict(box, LootTable="x")]):
            chunk = {"xPos": 1, "zPos": 0, "block_entities": boxes}
            with patch.object(o, "native_chunk", return_value=chunk), self.assertRaises(o.Violation):
                o.saved(Path("."), {"16,201,0": []}, {})

    def samples(self, product):
        result = []
        for index, (boxes, actor) in enumerate(o.phases(self.stores, [o.BOARD, product], 1)):
            result.append({"gameTick": index, "time": index * 50, "drops": [],
                           "players": {p: {"slots": [], "survival": True} for p in "pq"},
                           "actors": [{"uuid": uid, "slots": actor if uid == "x" else [], "alive": True,
                                       "pos": [11, 3, -8]} for uid in "xy"],
                           "containerSlots": {**boxes, "unrelated": []}})
        return copy.deepcopy(result)

    def reconcile(self, samples, product=o.STICK):
        return o.reconcile(samples, self.people, "x", self.stores, o.phases(self.stores, [o.BOARD, product], 1))

    def test_surplus_and_full_consumption(self):
        for product, leftover in ((o.STICK, 2), (o.TABLE, 0)):
            changes = self.reconcile(self.samples(product), product)
            self.assertEqual(len(changes), 7)
            self.assertEqual(changes[-1]["stores"][o.key(self.stores[1])], o.stack(o.BOARD, leftover))

    def test_missing_tick_substitution_and_hidden_work(self):
        for fault in ("ticks", "drop", "other", "opaque", "teleport", "same_outcome", "reserve", "mode"):
            samples = self.samples(o.STICK)
            if fault == "ticks":
                samples.pop(3)
            if fault == "drop":
                samples[1]["drops"] = [{"item": o.BOARD}]
            if fault == "other":
                samples[2]["actors"][1]["slots"] = o.stack(o.BOARD, 1)
            if fault == "opaque":
                samples[3]["containerSlots"][o.key(self.stores[1])][0]["patch"] = "{extra}"
            if fault == "teleport":
                samples[6]["actors"][0]["pos"][0] = 200
            if fault == "same_outcome":
                samples[3]["containerSlots"] = samples[4]["containerSlots"]
            if fault == "reserve":
                samples[-1]["containerSlots"]["unrelated"] = o.stack(o.LOG, 1)
            if fault == "mode":
                samples[4]["players"]["p"]["survival"] = False
            with self.assertRaises(o.Violation, msg=fault):
                self.reconcile(samples)

    def test_empty_stable_and_repeated_batches(self):
        states = o.phases(self.stores[:2], [o.BOARD], 2, batches=2)
        self.assertEqual(states[-1][0][o.key(self.stores[1])], o.stack(o.BOARD, 8))
        self.assertEqual(len(states), 7)
        samples = self.samples(o.TABLE)
        samples.insert(2, copy.deepcopy(samples[1]))
        for i, row in enumerate(samples):
            row["gameTick"] = i
        self.assertEqual(len(self.reconcile(samples, o.TABLE)), 7)
        with self.assertRaises(o.Violation):
            self.reconcile([])

    def test_packets_need_real_store_and_frame(self):
        pos = self.stores[0]
        chest = {o.key(pos): o.stack(o.BOARD, 4)}
        slots = [{"item": o.BOARD, "count": 4}] + [{"item": "minecraft:air", "count": 0}] * 62
        events = [{"kind": "action", "data": {"action": "open", "pos": pos}},
                  {"kind": "menu-content", "time": 1, "data": {"menu": 2, "slots": slots}},
                  {"kind": "screenshot", "data": {"name": "test"}},
                  {"kind": "action", "data": {"action": "close-menu"}}]
        self.assertEqual(o.menus(events, chest)[o.key(pos)]["packet"], 1)
        for i in range(len(events)):
            with self.assertRaises(o.Violation):
                o.menus(events[:i] + events[i+1:], chest)
        slots[0]["count"] += 1
        with self.assertRaises(o.Violation):
            o.menus(events, chest)


class Verdict(unittest.TestCase):
    def test_only_the_drawn_case_decides(self):
        drawn = {"id": "W01-BLIND", "status": "PASS"}
        outside = {"id": "E2E-CONN-001", "status": "NOT_EXECUTED", "reason": "Outside selected profile"}
        self.assertTrue(r.runner_passed([drawn, outside]))
        for results in ([], [outside], [{**drawn, "status": "FAIL"}], [drawn, drawn],
                        [{**drawn, "status": "NOT_EXECUTED", "reason": "Not reached after earlier failure"}],
                        [drawn, {**outside, "status": "FAIL"}],
                        [drawn, {**outside, "reason": "Not reached after earlier failure"}]):
            self.assertFalse(r.runner_passed(results), msg=results)


class Provenance(unittest.TestCase):
    def test_aliases_depend_on_pins_and_both_material_roles(self):
        def digest(value):
            return o.sha(o.canonical(value))
        leaves = {o.BOARD: {"sha256": "b"*64}, o.TABLE: {"sha256": "a"*64}}
        offers = [digest({"choice": "m0", "consumes": o.BOARD, "requires": 4, "produces": o.TABLE, "yield": 1}),
                  digest({"choice": "m1", "consumes": o.LOG, "requires": 1, "produces": o.BOARD, "yield": 4})]
        goals = digest([{"product": o.BOARD, "units": 4, "store": "destination"},
                        {"product": o.TABLE, "units": 1, "store": "other"}])
        calls = [{"choice": "m1", "from": "source", "to": "destination"},
                 {"choice": "m0", "from": "destination", "to": "other"}]
        response = {"methods": offers, "goals": goals, "status": 200, "calls": calls}
        entry = {"pinned": list(leaves.values())}
        nodes = [{"op": "call", "kind": "skill", "ref": ref, "args": {"actor": {"param": "actor"},
                  "source": {"param": call["from"]}, "destination": {"param": call["to"]}, "amount": {"int": made}}}
                 for ref, call, made in zip(leaves.values(), calls, (4, 1), strict=True)]
        ir = {"dependencies": list(leaves.values()), "body": nodes + [{"op": "result", "value": {"param": "amount"}}]}
        self.assertEqual(o.graph(response, entry, ir, leaves, o.TABLE), ["b"*64, "a"*64])
        for fault in ("order", "goals", "substitution", "missing", "amount", "from"):
            wire, body = copy.deepcopy(response), copy.deepcopy(ir)
            if fault == "order":
                wire["calls"].reverse()
            if fault == "goals":
                wire["goals"] = "0"*64
            if fault == "substitution":
                wire["methods"].reverse()
            if fault == "missing":
                body["dependencies"].pop()
            if fault == "amount":
                body["body"][1]["args"]["amount"]["int"] = 4
            if fault == "from":
                body["body"][1]["args"]["source"]["param"] = "source"
            with self.assertRaises(o.Violation, msg=fault):
                o.graph(wire, entry, body, leaves, o.TABLE)

    def test_corrupt_records_and_incomplete_captures(self):
        with tempfile.TemporaryDirectory() as tmp:
            world = Path(tmp)
            path = world / "data/cognitivecraft/jobs/v1/state.jsonl"
            path.parent.mkdir(parents=True)
            body = b'{"kind":"job","schema":1}\n'
            header = o.canonical({"schema": 1, "records": 1, "sha256": o.sha(body)}) + b"\n"
            path.write_bytes(header + body)
            self.assertEqual(o.records(world, "jobs"), [{"kind": "job", "schema": 1}])
            path.write_bytes(header + body[:-1])
            with self.assertRaises(o.Violation):
                o.records(world, "jobs")
            with self.assertRaises(o.Violation):
                list(o.rows(path))
            with self.assertRaises(o.Violation):
                o.decode(b'{"id":1,"id":2}')

    def test_resource_journal_and_access_envelopes_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            world = Path(tmp)

            def check(name, version, rows, count=None, checksum=None):
                path = world / "data/cognitivecraft" / name / "v1/state.jsonl"
                path.parent.mkdir(parents=True, exist_ok=True)
                body = b"".join(o.canonical(row) + b"\n" for row in rows)
                header = {"schema": version, "records": len(rows) if count is None else count,
                          "sha256": checksum or o.sha(body)}
                path.write_bytes(o.canonical(header) + b"\n" + body)
                return o.records(world, name)

            old = {"kind": "job", "schema": 1}
            resource = {"kind": "job", "schema": 2, "attempts": [{"resourceReceipts": []}]}
            grant = {"kind": "grant"}
            for rows in ([resource], [old, resource]):
                self.assertEqual(check("jobs", 2, rows), rows)
            self.assertEqual(check("knowledge-access", 1, [grant]), [grant])
            for case in (("jobs", 1, [resource]), ("jobs", 2, [old]), ("jobs", 2, [grant]),
                         ("jobs", 1, [dict(resource, schema=1)]), ("jobs", 3, [resource]),
                         ("jobs", 2, [resource], 2), ("jobs", 2, [resource], 1, "0"*64),
                         ("knowledge-access", 2, [grant])):
                with self.assertRaises(o.Violation, msg=case):
                    check(*case)

    def test_resolved_attempt_inherits_deadline_and_stricter_execution_limits(self):
        root = {"allowance": {"deadline": 100, "maxima": o.RESEARCH_MAXIMA},
                "usage": {"ELAPSED_TICKS": 1800, "COMMITTED_EFFECTS": 64}}
        known = {"allowance": {"deadline": 100, "maxima": o.EXECUTION_MAXIMA}, "usage": root["usage"]}
        o.check_allowance(root, known, False)
        acquired = dict(root, usage={"TRIALS": 1, "COMMITTED_EFFECTS": 18})
        o.check_allowance(acquired, acquired, True)
        for fault in ("deadline", "widen", "root", "ticks", "effects", "usage", "call", "generation"):
            job, attempt = copy.deepcopy(root), copy.deepcopy(known)
            if fault == "deadline":
                attempt["allowance"]["deadline"] += 1
            if fault == "widen":
                attempt["allowance"] = job["allowance"]
            if fault == "root":
                job["allowance"]["maxima"]["ELAPSED_TICKS"] += 1
            if fault == "usage":
                attempt["usage"]["COMMITTED_EFFECTS"] -= 1
            if fault in ("ticks", "effects", "call", "generation"):
                key = {"ticks": "ELAPSED_TICKS", "effects": "COMMITTED_EFFECTS",
                       "call": "CALLS", "generation": "CANDIDATES"}[fault]
                job["usage"][key] = attempt["usage"][key] = o.EXECUTION_MAXIMA.get(key, 0) + 1
            with self.assertRaises(o.Violation, msg=fault):
                o.check_allowance(job, attempt, False)


class Address(unittest.TestCase):
    def test_transaction_and_address_must_match(self):
        from address import wire
        query = {"kind":"suggestion-request","data":{"transaction":1,"text":"/aivillage kernel learned Test "}}
        reply = {"kind":"suggestion-response","data":{"transaction":1,"values":["public"]}}
        stale = {"kind":"suggestion-response","data":{"transaction":0,"values":["secret"]}}
        self.assertEqual(wire([query,stale,reply], "Test"), [["public"]])
        for events in ([query,stale], [query,reply,reply], [query,query,reply]):
            with self.assertRaises(ValueError):
                wire(events, "Test")
        with self.assertRaises(o.Violation):
            wire([query,reply], "Other")

    def test_recycled_transaction_is_scoped_to_each_request(self):
        from address import wire

        def ask(name):
            return {"kind": "suggestion-request",
                    "data": {"transaction": 0, "text": "aivillage kernel learned " + name + " "}}

        def answer(values):
            return {"kind": "suggestion-response", "data": {"transaction": 0, "values": values}}

        query, reply = ask("Neighbor"), answer(["shared"])
        foreign, empty = ask("Other"), answer([])
        stream = [query, reply, foreign, empty, query, empty]
        self.assertEqual(wire(stream, "Neighbor"), [["shared"], []])
        self.assertEqual(wire(stream, "Other"), [[]])
        for malformed in ([query, foreign, empty], [query, reply, empty, query, empty],
                          [query, reply, query], [reply, query, empty]):
            with self.assertRaises(ValueError):
                wire(malformed, "Neighbor")
