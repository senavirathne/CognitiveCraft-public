#!/usr/bin/env python3
"""Verify the pinned prerequisites for the J00 composition gate."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LOCK = HERE / "integration-lock.json"
STAGES = {"A10", "B08", "I00", "C08", "D11"}
RECEIPT_DIGEST = "12806d86a83f59584ea8d66d7288e7456ab734813b8d8cae79c712235dac68f2"
CONTRACT = "e1e97de64c8c8934d51b47bba143a1fccb49e9fedb8882380fc5cdd3fe008cb3"
SCHEMA = "99901b31634957fa8d1c3ebeaa668a5ab4297139a98a015bde81f7e5b89c6589"
CI = "5d687fc1502a583336383785ec136eeab0c1c9e7fd9aae681f0cda2ad62825bc"
J00 = HERE / "j01-predecessor.json"
J04_PIN = {
    "stage": "J04",
    "gate_status": "OWNED_GATES_PASS",
    "source_sha": "56167d669839fdb4eebe6bee1d43f2af78bd45b9",
    "tree_sha": "63a650cf415e7af68d0957ea90ceb1f41b07444a",
    "jar_sha256": "fbbe9c578be7ead97e3a939976b49d735e49872b1b6ea8a7ca448c26a8acbb8a",
    "docs_sha": "4e3fae867448a72fd6a78001b04309f2769971c2",
    "docs_tree": "d1acf4eefad9c4fbc9b61baddf4544a23adae48d",
    "docs_report_sha": "16eff03da311929e49964e8e2f6b4a9e02f4edfa",
    "docs_input_sha": "c400ed90cf429b513e2179cec87f51db871bd68e",
    "workflow_run": 47057811068,
    "attempt": 1,
    "artifact_id": 15697593781,
    "artifact_sha256": "a9dae68dbc1cca36cd0582abbb0392c7d461b51373f8f408be5372f12e55b327",
    "regression_artifact_id": 15697034951,
    "regression_artifact_sha256": "a83e1788245b32f83daeccb6b1f32fc146472fd2e89af4afeb4194272bdda128",
    "receipt_sha256": "41b746551823a541a0b27a841c3d79cb80ebfcb51444f69b69130a016cafe430"
}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def git(*arguments, root=ROOT):
    return subprocess.check_output(["git", "-C", str(root), *arguments])


def text(*arguments, root=ROOT):
    return git(*arguments, root=root).decode("utf-8").strip()


def is_ancestor(base, head, root=ROOT):
    return subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", base, head],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def pins(lock, contract_directory):
    require(lock["status"] == "VERIFIED_PREREQUISITES", "The required handoffs are unqualified.")
    required = lock["required"]
    require(set(required) == STAGES, "An exact A10/B08/I00/C08/D11 prerequisite is missing.")
    canonical = json.dumps(required, sort_keys=True, separators=(",", ":")).encode()
    require(digest(canonical) == RECEIPT_DIGEST, "A frozen handoff, production JAR or acceptance receipt differs.")
    require(lock["integration_base_sha"] == required["I00"]["source_sha"]
            and lock["integration_docs_base_sha"] == required["I00"]["docs_sha"], "The I00 base differs.")
    require(lock["source_base_B"] == required["B08"]["source_sha"]
            and lock["docs_base_B"] == required["B08"]["docs_sha"], "The B08 base differs.")
    require(lock["merge_order"] == ["qualified-I00", "C08", "D11", "J00-adapters"],
            "The approved merge order differs.")
    require(lock["contract_version"] == "cc.cd/1.0.0"
            and lock["contract_manifest_sha256"] == CONTRACT
            and digest((contract_directory / "SHA256SUMS.json").read_bytes()) == CONTRACT,
            "The frozen contract manifest differs.")
    require(lock["schema_sha256"] == SCHEMA
            and digest((contract_directory / "contract.schema.json").read_bytes()) == SCHEMA,
            "The frozen contract schema differs.")
    manifest = read(contract_directory / "SHA256SUMS.json")
    for relative, expected in manifest["files"].items():
        path = contract_directory / relative
        require(path.is_file() and not path.is_symlink() and digest(path.read_bytes()) == expected,
                "A frozen contract file differs: " + relative)
    require(lock["ci_manifest_sha256"] == CI, "The frozen CI trigger manifest differs.")
    return required


def validate(lock_path=LOCK, root=ROOT):
    lock = read(lock_path)
    required = pins(lock, HERE / "contracts")
    for stage, row in required.items():
        require(text("rev-parse", row["source_sha"] + "^{tree}", root=root) == row["tree_sha"],
                stage + " source tree differs.")
    for base, tip in (("A10", "I00"), ("B08", "I00"), ("B08", "C08"), ("B08", "D11")):
        require(is_ancestor(required[base]["source_sha"], required[tip]["source_sha"], root),
                base + " is missing from " + tip + " ancestry.")
    require(is_ancestor(lock["integration_base_sha"], "HEAD", root), "J00 does not descend from exact I00.")
    return lock


def validate_j01(root=ROOT):
    pin = read(J00)
    require(pin["stage"] == "J00" and pin["gate_status"] == "OWNED_GATES_PASS"
            and pin["source_sha"] == "c111e3a241cfb81c31f68eeb127aeb3ad0a97ed3"
            and text("rev-parse", pin["source_sha"] + "^{tree}", root=root) == pin["tree_sha"]
            and is_ancestor(pin["source_sha"], "HEAD", root)
            and pin["docs_sha"] == "5bda847495d21755a49d3a493dcb80b18eedd096",
            "The exact qualified J00 source/tree/documentation handoff is required.")
    return pin


def validate_j02(root=ROOT):
    pin = read(HERE / "j02-predecessor.json")
    require(pin["stage"] == "J01" and pin["gate_status"] == "OWNED_GATES_PASS"
            and pin["source_sha"] == "13e9cf253729127926598c1de9be7d6860b21fd0"
            and pin["docs_sha"] == "e8b3cf6e0a21eb9da48784ed9e50f0f3eeefa13d"
            and pin["jar_sha256"] == "47035779cbda5a236ba130634972b50129ec77b6bdf609ea2103115b5cacf015"
            and text("rev-parse", pin["source_sha"] + "^{tree}", root=root) == pin["tree_sha"]
            and is_ancestor(pin["source_sha"], "HEAD", root), "The exact qualified J01 handoff is required.")
    return pin



def validate_j03(root=ROOT):
    pin = read(HERE / "j03-predecessor.json")
    require(pin["stage"] == "J02" and pin["gate_status"] == "OWNED_GATES_PASS"
            and pin["source_sha"] == "03f3b70283012720da19c1ac3cd60c5f1656eb02"
            and pin["docs_sha"] == "df9f817e80a20627a5127e6b4f89f1db3abf78a6"
            and pin["docs_tree"] == "1cafa15823049fd69ae88ae5658ec65ee85ea038"
            and pin["jar_sha256"] == "d2388bc38eae543ae6f6aa5b66537c630587d5adfce110b61e27664ba4982761"
            and text("rev-parse", pin["source_sha"] + "^{tree}", root=root) == pin["tree_sha"] == "ee5cd1476ba6674ce682106799e9b63931c6a978"
            and is_ancestor(pin["source_sha"], "HEAD", root), "Exact qualified J02 handoff required.")
    return pin


def validate_j04(root=ROOT):
    pin = read(HERE / "j04-predecessor.json")
    require(pin["stage"] == "J03" and pin["gate_status"] == "OWNED_GATES_PASS"
            and pin["source_sha"] == "da7779eff7616212495fcc3b8475adfdcdb51933"
            and pin["tree_sha"] == "cd3c97016647b0cc9ca7d2f900524947cea614d5"
            and pin["jar_sha256"] == "39f622ed9387c13b1db85cc5a4dfce4a24dd049bbbf57f8c7974201fe21b76d2"
            and pin["docs_sha"] == "c8da70df32d35ae927ed325b4ed77096133eff06"
            and pin["receipt_sha256"] == "9adfc3f538bf280de201d279b40deb9850c1e582cff0546b4fc39b1529b7ecab"
            and text("rev-parse", pin["source_sha"] + "^{tree}", root=root) == pin["tree_sha"]
            and is_ancestor(pin["source_sha"], "HEAD", root), "Exact qualified J03 handoff required.")
    return pin


def validate_j05(root=ROOT):
    pin = read(HERE / "j05-predecessor.json")
    require(pin == J04_PIN
            and text("rev-parse", pin["source_sha"] + "^{tree}", root=root) == pin["tree_sha"]
            and is_ancestor(pin["source_sha"], "HEAD", root), "Exact qualified J04 handoff required.")
    return pin


J05_PIN = {
    "stage": "J05",
    "gate_status": "OWNED_GATES_PASS",
    "source_sha": "d414ad4378767498be6f775edc0ec01858936f58",
    "tree_sha": "5ad8b59571f97fd6cda3db4e08b65d595357001a",
    "jar_sha256": "c558d65333731bbd1951df9f650e2473516583352b42bf00b9a258547f7445c4",
    "fixture_sha256": "378867ec5216c0bbb0530bf1feeff5c6829901239600727cf7bc6af6f4ac6dc3",
    "docs_sha": "5250e56b36c392e5ae64b9cbb4d4e89ad5175b42",
    "docs_report_sha": "c0c9c078157b02e1c3ee0269226ad8818f489f51",
    "docs_input_sha": "dc74baf52c960871cfd72153edb85b4b9abacbac",
    "workflow_run": None,
    "attempt": None,
    "execution": "LOCAL_DOCKER",
    "receipt_sha256": "40a2c2fc8e02c935dae825e6a7cb690688cb6bdbe6c396710c4caea58a60c6ab"
}


def validate_j06(root=ROOT):
    pin = read(HERE / "j06-predecessor.json")
    require(pin == J05_PIN
            and text("rev-parse", pin["source_sha"] + "^{tree}", root=root) == pin["tree_sha"]
            and is_ancestor(pin["source_sha"], "HEAD", root), "Exact qualified J05 handoff required.")
    return pin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=LOCK)
    parser.add_argument("--stage", required=True, choices=("J00", "J01", "J02", "J03", "J04", "J05", "J06"))
    parser.add_argument("--require-qualified-a10-i00-c08-d11", action="store_true")
    args = parser.parse_args()
    lock_path = LOCK if args.lock == Path("integration-lock.json") else args.lock
    validate(lock_path)
    if args.stage == "J06":
        print("Verified the qualified J05 handoff", validate_j06()["source_sha"])
    if args.stage == "J05":
        print("Verified the qualified J04 handoff", validate_j05()["source_sha"])
    if args.stage == "J04":
        print("Verified the qualified J03 handoff", validate_j04()["source_sha"])
    if args.stage == "J03":
        print("Verified the qualified J02 handoff", validate_j03()["source_sha"])
    if args.stage == "J02":
        print("Verified the qualified J01 handoff", validate_j02()["source_sha"])
    if args.stage == "J01":
        print("Verified the qualified J00 handoff", validate_j01()["source_sha"])
    print("Verified frozen A10, B08, I00, C08 and D11 pins for " + args.stage + ".")


if __name__ == "__main__":
    main()
