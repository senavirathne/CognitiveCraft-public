"""Player commands and inference observation. No generalized input is drawn here."""
import json
import unittest
from ek.transport import project
from ek07 import PUBLIC, gather


class HarvestControls(unittest.TestCase):
    def test_explicit_material_and_original_area(self):
        self.assertEqual(gather("ada",PUBLIC),
                         "/aivillage kernel gather-log ada spruce_log 1 6 201 5 7 201 5 9 201 7")

    def test_observer_keeps_the_proposed_order_without_correction(self):
        options = list("abcdef")
        shape = {"prepare":{"items":{"enum":options}}}
        body = {"properties":{"loop":{"properties":{"body":{"properties":shape}}}}}
        request = {"format":{"properties":{"capability":{"enum":["cognitivecraft:deliver_logs"]},"body":body}}}
        steps = {"prepare":["b","a"],"wait":{"primitive":"f","count":24},"finish":["b","e","d","c"]}
        def capture():
            proposal = {"loop":{"count":{"param":"amount"},"body":steps},"result":{"param":"amount"}}
            response = {"message":{"content":json.dumps({"body":proposal})}}
            return project(json.dumps(request).encode(),json.dumps(response).encode(),200)
        observation = capture()
        self.assertEqual(observation["prepare"],["b","a"])
        self.assertEqual(observation["finish"],["b","e","d","c"])
        self.assertEqual(observation["observe"],"f")
        self.assertEqual(observation["repeats"],24)
        steps["finish"].reverse()
        self.assertNotEqual(capture()["proposalSha256"],observation["proposalSha256"])
