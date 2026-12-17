"""Regression coverage for IPv4 addresses in nested event identifiers."""
import unittest

import test_export_session_log as export_tests


class CompoundIdTests(unittest.TestCase):
    setUp = export_tests.ExportTests.setUp
    invoke = export_tests.ExportTests.invoke
    run_cli = export_tests.ExportTests.run_cli
    assert_report = export_tests.ExportTests.assert_report

    def event(self, slot_id):
        return {
            "event": "countermeasure_applied", "testSessionId": "s-1",
            "testerSlot": "tester-01", "gameVersion": "1.2.3",
            "tUtc": "2026-12-12T10:00:00.000Z", "runSeed": 7,
            "contentVersion": "c1", "stageId": "stage1",
            "slots": [{"slotId": slot_id, "variationId": "welded_gap"}],
            "conditions": [{"id": "countermeasure.welded_gap_v1",
                            "params": {"slotId": slot_id}}],
        }

    def test_nested_addresses_block_export_and_check_without_disclosure(self):
        address = "192.0.2.1"
        for prefix in ("slot", "slot1", "slot_", "slot-1", "slot-", "slot.", "", "a-"):
            for location in ("slots", "conditions"):
                for check in (False, True):
                    with self.subTest(prefix=prefix, location=location, check=check):
                        event = self.event("slot.safe")
                        if location == "slots":
                            event["slots"][0]["slotId"] = prefix + "." + address
                        else:
                            event["conditions"][0]["params"]["slotId"] = prefix + "." + address
                        result = self.invoke(export_tests.jsonl([event]), check=check)
                        self.assert_report(result, 1, {"ipv4": 1} if prefix else {"invalid_value": 1})
                        self.assertNotIn(address.encode(), result.stdout + result.stderr)
                        self.assertFalse(self.output.exists())

    def test_clean_compound_ids_remain_readable(self):
        for value in ("slot.safe", "slot-1.256.0.0.1", "slot.1.2.3.4.5"):
            for location in ("slots", "conditions"):
                with self.subTest(value=value, location=location):
                    event = self.event("slot.safe")
                    if location == "slots":
                        event["slots"][0]["slotId"] = value
                    else:
                        event["conditions"][0]["params"]["slotId"] = value
                    report = self.assert_report(self.invoke(export_tests.jsonl([event])), 0)
                    self.assertEqual(export_tests.records(self.output.read_text(encoding="ascii")), [event])
                    self.assert_report(self.run_cli(self.output, "--check", "--labels", self.labels),
                                       0, report["output"])



if __name__ == "__main__":
    unittest.main()
