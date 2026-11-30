from copy import deepcopy
from pathlib import Path
import shutil
import tempfile
import unittest

from prerequisites import HERE, LOCK, pins, read


class IntegrationLockTest(unittest.TestCase):
    def setUp(self):
        self.lock = read(LOCK)
        self.contract = HERE / "contracts"

    def test_exact_qualified_inputs_pass(self):
        self.assertEqual(set(pins(self.lock, self.contract)), {"A10", "B08", "I00", "C08", "D11"})

    def test_every_missing_handoff_is_rejected(self):
        for stage in self.lock["required"]:
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "prerequisite is missing"):
                foreign = deepcopy(self.lock)
                del foreign["required"][stage]
                pins(foreign, self.contract)

    def test_unqualified_or_foreign_jar_is_rejected(self):
        for stage in self.lock["required"]:
            for field, value in (("gate_status", "OWNED_GATES_PASS"), ("jar_sha256", "f" * 64)):
                with self.subTest(stage=stage, field=field), self.assertRaisesRegex(ValueError, "frozen handoff"):
                    foreign = deepcopy(self.lock)
                    foreign["required"][stage][field] = value
                    pins(foreign, self.contract)

    def test_wrong_i00_base_is_rejected(self):
        self.lock["integration_base_sha"] = self.lock["source_base_B"]
        with self.assertRaisesRegex(ValueError, "I00 base"):
            pins(self.lock, self.contract)

    def test_contract_drift_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            shutil.copytree(self.contract, directory, dirs_exist_ok=True)
            (directory / "contract.schema.json").write_text("{}\n")
            with self.assertRaisesRegex(ValueError, "contract schema"):
                pins(self.lock, directory)
            (directory / "contract.schema.json").write_bytes((self.contract / "contract.schema.json").read_bytes())
            (directory / "fixtures/positive-StageManifest.json").write_text("{}\n")
            with self.assertRaisesRegex(ValueError, "frozen contract file"):
                pins(self.lock, directory)
