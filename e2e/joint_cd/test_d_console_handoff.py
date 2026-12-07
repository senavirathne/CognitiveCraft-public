"""D's console handoff waits through a partially written acknowledgement (J06 attempt-16 D11)."""
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "parallel_d"


def client_runner():
    sys.modules.pop("common", None)
    sys.path.insert(0, str(D))
    try:
        spec = importlib.util.spec_from_file_location("parallel_d_client_runner", D / "client_runner.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(D))


class ConsoleHandoffTest(unittest.TestCase):
    def test_a_partially_written_acknowledgement_is_not_yet_an_answer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "server").mkdir()
            ack = root / "server/control-ack.json"
            ack.write_text("")  # the frozen launcher's in-place write, caught half done
            client = client_runner().DStorageObservationClient(root, {})

            def launcher():
                time.sleep(.3)
                nonce = json.loads((root / "server/control.json").read_text())["id"]
                ack.write_text(json.dumps({"id": nonce, "sent": True}))

            threading.Thread(target=launcher).start()
            client.console(["say handoff"])


if __name__ == "__main__":
    unittest.main()
