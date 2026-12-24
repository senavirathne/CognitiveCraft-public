"""Player commands and inference observation. No generalized input is drawn here."""
import json
import unittest
from ek.transport import project
from ek07 import PUBLIC, after_tick, gather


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

    def test_menu_boundary_excludes_stale_snapshot_after_acknowledgement(self):
        from unittest.mock import Mock
        h=Mock()
        h.snapshot.side_effect=[{"tick":20,"time":900},{"tick":25,"time":1100}]
        def wait(read, reason):
            self.assertIsNone(read())
            return read()
        h.wait.side_effect=wait
        self.assertEqual(after_tick(h,20),1100)

    def test_rejected_delivery_order_and_retry_remain_distinct_witnesses(self):
        # Both attempts at the first hosted spruce lesson proposed transfer
        # before pickup. A repair can change the response but repeat that error.
        options = ["approach", "break", "observe", "pickup", "move", "transfer"]
        items = {"prepare": {"items": {"enum": options}}}
        loop = {"body": {"properties": items}}
        body = {"properties": {"loop": {"properties": loop}}}
        props = {"capability": {"enum": ["cognitivecraft:deliver_logs"]}, "body": body}
        wire = json.dumps({"format": {"properties": props}}).encode()
        rejected = ["transfer", "move", "pickup", "observe"]
        steps = {"prepare": options[:2], "wait": {"primitive": "observe", "count": 20},
                 "finish": rejected}
        proposal = {"loop": {"count": {"param": "amount"}, "body": steps}, "result": {"param": "amount"}}

        def capture(indent):
            content = json.dumps({"body": proposal}, indent=indent)
            return project(wire, json.dumps({"message": {"content": content}}).encode(), 200)

        first, retry = capture(None), capture(2)
        self.assertEqual(first["finish"], rejected)
        self.assertEqual(retry["finish"], rejected)
        self.assertNotEqual(first["proposalSha256"], retry["proposalSha256"])
        self.assertNotEqual(first["outputSha256"], retry["outputSha256"])
