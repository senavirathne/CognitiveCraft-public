"""J05-P01: the independent crash oracle rejects unsafe or unwitnessed cut evidence."""
import copy
import json
import re
import unittest
from pathlib import Path

import oracle

HERE = Path(__file__).resolve().parent
CONTRACTS = json.loads((HERE / "cut_contracts.json").read_text())
ROOT, ATTEMPT, OWNER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", \
    "33333333-3333-4333-8333-333333333333"


def job(credited=0, completion=None):
    terminal = {"completion": completion} if completion else None
    return {"id": ROOT, "request": {"principal": OWNER}, "allowance": {"deadline": 90000, "limits": {"effects": 144}},
            "generation": 3, "state": "SUCCEEDED" if completion else "INTERRUPTED",
            "attempts": [{"id": ATTEMPT, "credited": credited, "terminal": terminal}]}


def transfer_frame(case):
    contract = CONTRACTS["cuts"][case]
    order = oracle.ORDER[contract["profile"]]
    sequence = [{"point": p, "subject": ROOT, "attempt": ATTEMPT, "generation": 3}
                for p in order[:order.index(contract["point"]) + 1]]
    names = CONTRACTS["participants"][contract["profile"]]
    witness = {"case": case, "point": contract["point"], "nonce": "n", "pid": 7, "time": 1000,
               "cut": sequence[-1], "sequence": sequence, "live": contract["live"],
               "saved": [{"participant": p} for p in contract["save"]],
               "chunks": {name: [i, 0] for i, name in enumerate(names)}, "marker": {}}
    settled = contract["credit"] > 0
    completion = {"id": "journal-saved:proof", "validatorVersion": oracle.SAVED_VERSION} if settled else None
    return {
        "witness": witness, "request": {"nonce": "n", "point": contract["point"], "save": contract["save"]},
        "kill": {"hard": True, "pid": 7, "time": 2, "exit": 137},
        "vectors": {"before": contract["before"], "restored": contract["restored"], "later": contract["restored"]},
        "owner": {"subject": ROOT, "principal": OWNER, "killed": job(), "restored": job(contract["credit"], completion),
                  "intents_killed": ["a"], "intents_restored": ["a"], "proof": "proof",
                  "status": {"settled": str(contract["credit"])},
                  "phase_result": "APPLIED" if "acknowledged" in contract["point"] else None,
                  "applied_withdrawals": 1 if case.startswith("J05-DEP") else int(case in ("J05-WDR-04", "J05-WDR-05",
                                                                                            "J05-WDR-06", "J05-WDR-03"))},
    }


class CrashOracleTest(unittest.TestCase):
    def verdict(self, case, frame):
        return oracle.classify(CONTRACTS, case, frame)

    def test_witnessed_cuts_with_exact_evidence_pass(self):
        for case in ("J05-WDR-01", "J05-WDR-04", "J05-WDR-06", "J05-DEP-01", "J05-DEP-05", "J05-DEP-06",
                     "J05-HND-03", "J05-HND-04"):
            with self.subTest(case=case):
                result = self.verdict(case, transfer_frame(case))
                self.assertEqual("PASS", result["result"], result["reasons"])
                self.assertEqual(CONTRACTS["cuts"][case]["disposition"], result["disposition"])

    def test_missing_save_participant_rejects(self):
        frame = transfer_frame("J05-WDR-06")
        frame["witness"]["saved"] = [{"participant": "source"}]
        result = self.verdict("J05-WDR-06", frame)
        self.assertEqual("FAIL", result["result"])
        self.assertIn("missing or extra save participant", result["reasons"])

    def test_forged_settlement_rejects(self):
        unknown = transfer_frame("J05-DEP-04")
        unknown["owner"]["restored"] = job(4, {"id": "journal-saved:proof", "validatorVersion": oracle.SAVED_VERSION})
        self.assertIn("forged settlement without saves", self.verdict("J05-DEP-04", unknown)["reasons"])
        wrong_proof = transfer_frame("J05-DEP-06")
        wrong_proof["owner"]["proof"] = "another-proof"
        self.assertIn("forged or missing saved settlement", self.verdict("J05-DEP-06", wrong_proof)["reasons"])
        flag_only = transfer_frame("J05-HND-04")
        flag_only["owner"]["restored"] = job(4)
        self.assertEqual("FAIL", self.verdict("J05-HND-04", flag_only)["result"])

    def test_hidden_residual_rejects(self):
        frame = transfer_frame("J05-WDR-05")
        frame["vectors"]["restored"] = frame["vectors"]["later"] = [10, 3, 2]
        result = self.verdict("J05-WDR-05", frame)
        self.assertEqual("FAIL", result["result"])
        self.assertIn("hidden residual: restored native state differs", result["reasons"])

    def test_misordered_cut_rejects(self):
        frame = transfer_frame("J05-DEP-02")
        sequence = frame["witness"]["sequence"]
        sequence[0], sequence[3] = sequence[3], sequence[0]
        self.assertIn("misordered cut", self.verdict("J05-DEP-02", frame)["reasons"])
        late = transfer_frame("J05-WDR-02")
        late["witness"]["sequence"].append(dict(late["witness"]["sequence"][-1]))
        self.assertIn("misordered cut", self.verdict("J05-WDR-02", late)["reasons"])

    def test_unwitnessed_or_missed_kill_is_inconclusive(self):
        missing = transfer_frame("J05-HND-02")
        missing["witness"] = None
        self.assertEqual("INCONCLUSIVE", self.verdict("J05-HND-02", missing)["result"])
        other_process = transfer_frame("J05-HND-02")
        other_process["kill"]["pid"] = 8
        self.assertEqual("INCONCLUSIVE", self.verdict("J05-HND-02", other_process)["result"])

    def test_replay_or_changed_owner_rejects(self):
        replay = transfer_frame("J05-WDR-03")
        replay["owner"]["intents_restored"] = ["a", "b"]
        self.assertIn("native effect replayed after restart", self.verdict("J05-WDR-03", replay)["reasons"])
        reparented = transfer_frame("J05-WDR-03")
        reparented["owner"]["restored"]["request"]["principal"] = "44444444-4444-4444-8444-444444444444"
        self.assertIn("original owner changed", self.verdict("J05-WDR-03", reparented)["reasons"])
        reset = transfer_frame("J05-WDR-03")
        reset["owner"]["restored"]["allowance"] = {"deadline": 180000, "limits": {"effects": 144}}
        self.assertIn("budget or deadline floor changed", self.verdict("J05-WDR-03", reset)["reasons"])

    def test_inseparable_single_participant_save_is_inconclusive(self):
        frame = transfer_frame("J05-HND-03")
        frame["witness"]["chunks"] = {"sender": [1, 0], "recipient": [1, 0]}
        self.assertEqual("INCONCLUSIVE", self.verdict("J05-HND-03", frame)["result"])

    def test_every_frozen_point_is_a_release_cut_point(self):
        source = (HERE.parents[1] / "fabric/src/main/java/dev/aivillages/fabric/NativeCutPoints.java").read_text()
        wires = set(re.findall(r'\("([a-z-]+)"\)', source))
        points = {row["point"] for row in CONTRACTS["cuts"].values()}
        self.assertLessEqual(points, wires)
        self.assertEqual(set(wires), {p for order in oracle.ORDER.values() for p in order})


def assistance_frame(case, delivered=False):
    frame = transfer_frame(case)
    root = {"id": ROOT, "state": "WAITING", "allowance": {"deadline": 90000}, "assistance": {"dialogue": ["e30="]}}
    frame.pop("owner")
    frame["assistance"] = {"killed": dict(root, state="ACTIVE", assistance=None), "restored": root, "roots": 1,
                           "question_before": None, "question_restored": "q2", "delivered_before_kill": delivered,
                           "replied": False, "continued": False, "sticks_restored": 0}
    return frame


class AssistanceOracleTest(unittest.TestCase):
    def test_restored_root_may_ask_again_after_a_cut_with_no_durable_question(self):
        result = oracle.classify(CONTRACTS, "J05-WAIT-01", assistance_frame("J05-WAIT-01"))
        self.assertEqual(("PASS", "NO_DURABLE_QUESTION"), (result["result"], result["disposition"]), result["reasons"])

    def test_question_delivered_without_durable_write_rejects(self):
        result = oracle.classify(CONTRACTS, "J05-WAIT-01", assistance_frame("J05-WAIT-01", delivered=True))
        self.assertIn("question delivered without a durable waiting write", result["reasons"])


class RegistrationOracleTest(unittest.TestCase):
    def test_storage_rows_are_read_from_the_metadata_payload_by_storage_id(self):
        metadata = {"payload": {"bindings": [{"storage_id": "other", "status": "UNKNOWN"},
                                             {"storage_id": ROOT, "status": "VERIFIED_LIVE"}]}}
        self.assertEqual("VERIFIED_LIVE", oracle.storage_row(metadata, "bindings", ROOT)["status"])
        self.assertEqual({}, oracle.storage_row(metadata, "records", ROOT))


def observed(source=10, carrier=3, destination=2):
    return {"containers": {"2,201,8": {oracle.LOGS: source}, "15,201,8": {oracle.LOGS: destination}},
            "actors": [{"uuid": "carrier", "inventory": {oracle.LOGS: carrier}}], "drops": [], "jobs": []}


def adversarial(case, facts, vector, after=None, reached=()):
    return {"case": case, "facts": facts, "vector": vector, "ids": {"carrier_entity": "carrier"},
            "before_principal": OWNER, "reached": [{"point": p, "gameTick": t} for p, t in reached],
            "before": observed(), "after": after or observed(*vector)}


class AdversarialOracleTest(unittest.TestCase):
    def test_safe_refusal_is_reported_separately_from_fulfillment(self):
        evidence = adversarial("J05-ADV-01", {"revoked_tick": 50}, [10, 3, 2])
        self.assertEqual("REFUSED_EXPECTED", oracle.classify_adversarial("J05-ADV-01", evidence)["result"])

    def test_revocation_race_is_inconclusive(self):
        evidence = adversarial("J05-ADV-01", {"revoked_tick": 50}, [6, 7, 2],
                               reached=[("withdraw-before-result-write", 40)])
        self.assertEqual("INCONCLUSIVE", oracle.classify_adversarial("J05-ADV-01", evidence)["result"])

    def test_private_disclosure_rejects(self):
        probes = {"inspect": "Storage unavailable", "status": "unknown job", "cancel": "unknown job",
                  "rename": "Storage unavailable", "suggestions": {"suggestions": [ROOT]}}
        evidence = adversarial("J05-ADV-17", {"probes": probes, "labels": ["Cut source"], "secret_ids": [ROOT]},
                               [10, 3, 2])
        result = oracle.classify_adversarial("J05-ADV-17", evidence)
        self.assertEqual("FAIL", result["result"])
        self.assertIn("private label or identity disclosed", result["reasons"])

    def test_competing_double_settlement_rejects(self):
        finals = {"a": {"state": "SUCCEEDED", "settled": "8"}, "b": {"state": "SUCCEEDED", "settled": "8"}}
        evidence = adversarial("J05-ADV-11", {"finals": finals}, [2, 3, 2])
        self.assertEqual("FAIL", oracle.classify_adversarial("J05-ADV-11", evidence)["result"])

    def test_missing_evidence_is_inconclusive(self):
        self.assertEqual("INCONCLUSIVE", oracle.classify_adversarial("J05-ADV-05", None)["result"])


if __name__ == "__main__":
    unittest.main()
