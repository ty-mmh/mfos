"""Check the fixed host's reservation boundaries and replay diagnostics."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def events(rows, kind):
    return [row for row in rows if row["type"] == kind]


@unittest.skipUnless(__name__ == "__main__", "CTest supplies the built mfos-a1 executable")
class ReservationErrors(unittest.TestCase):
    def setUp(self):
        self.script = json.loads(Path(__file__).with_name("reservation.json").read_bytes())
        self.turns = self.script["turns"]
        self.probe = self.script["reservation"]

    def invoke(self, *args, ok=True):
        result = subprocess.run([EXE, *args], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0 if ok else 1, (args, result))
        if not ok:
            self.assertNotIn(b" OK ", result.stdout)
        return result.stdout

    def record(self, ok=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        scenario = Path(tmp.name) / "scenario.json"
        self.directory = Path(tmp.name) / "run"
        scenario.write_text(json.dumps(self.script), encoding="utf-8")
        self.invoke("run", scenario, self.directory, ok=ok)
        if ok:
            self.log = self.directory / "events.jsonl"
            return [json.loads(line) for line in self.log.read_bytes().splitlines()]

    def test_opt_in(self):
        del self.script["reservation"]
        rows = self.record()
        self.assertFalse(events(rows, "reservation_checked"))
        self.assertEqual(events(rows, "operation_result")[0]["decision"], "denied")
        self.assertEqual(rows[-1]["counts"]["operations_executed"], 0)

    def test_rejected_operations(self):
        reserve = self.turns[0]["reply"]["operation"]
        cancel = json.dumps({"name": "cancel", "arguments": {"id": "R"}})
        for index, operation, reason, count in ((0, reserve, "never_created", 0), (1, cancel, "due", 1)):
            self.turns[0]["reply"].update(operation=reserve, end="normal")
            wrong = json.loads(operation)
            wrong["arguments"]["id"] = "other"
            for raw, end, parse in ((operation[:-1], "normal", "invalid"),
                                    (json.dumps(wrong), "normal", "valid"),
                                    (operation, "token_limit", "skipped"),
                                    (operation, "inference_error", "skipped"),
                                    (operation, "host_stop", "skipped")):
                with self.subTest(turn=index, parse=parse, end=end):
                    self.turns[index]["reply"].update(operation=raw, end=end)
                    rows = self.record()
                    result = events(rows, "operation_result")[index]
                    self.assertEqual((result["parse"], result["decision"], result["executed"]),
                                     (parse, "denied", False))
                    self.assertEqual(events(rows, "activation_ended")[index]["reservation_action"], "unchanged")
                    self.assertEqual([r["reason"] for r in events(rows, "reservation_checked")], [reason])
                    self.assertEqual(rows[-1]["counts"]["reservation_fires"], count)
                    self.assertEqual(rows[-1]["counts"]["operations_executed"], count)

    def test_invalid_due(self):
        request = json.loads(self.turns[0]["reply"]["operation"])
        check = self.probe["check_ms"]
        for due in (check - 1, float(check), 2**64 - 1):
            with self.subTest(due=due):
                request["arguments"]["due_ms"] = due
                self.turns[0]["reply"]["operation"] = json.dumps(request)
                rows = self.record()
                self.assertEqual(events(rows, "operation_result")[0]["decision"], "denied")
                self.assertEqual(events(rows, "reservation_checked")[0]["reason"], "never_created")

    def test_invalid_probe(self):
        for change in ({"check_ms": self.turns[1]["at_ms"]}, {"check_ms": self.script["until_ms"] + 1},
                       {"history_phrase": ""}, {"fail_assembly": True}):
            with self.subTest(change=change):
                self.script["reservation"] = dict(self.probe, **change)
                self.record(ok=False)

    def test_user_after_interrupted_fire(self):
        self.probe["reply"]["end"] = "token_limit"
        self.turns.append({"at_ms": self.script["until_ms"], "text": "after",
                           "reply": {"text": "last", "end": "normal"}})
        rows = self.record()
        fire, last = events(rows, "activation_ended")[-2:]
        self.assertEqual((fire["reason"], fire["answered"]), ("token_limit", False))
        self.assertEqual(fire["reservation"]["state"], "fired")
        self.assertEqual(last["reservation"], fire["reservation"])
        self.assertEqual(rows[-1]["counts"]["reservation_fires"], 1)
        inputs = events(rows, "input_submitted")
        self.assertEqual(inputs[-1]["messages"][:-1], inputs[-2]["messages"])
        self.assertEqual(events(rows, "output_generated")[-1]["message"]["text"], "last")

    def test_operation_without_body(self):
        self.turns[0]["reply"]["text"] = " "
        rows = self.record()
        first = events(rows, "activation_ended")[0]
        self.assertEqual(first["reservation_action"], "created")
        self.assertFalse(first["answered"] or first["user_retained"])
        self.assertEqual(events(rows, "input_submitted")[1]["messages"], [{"message_id": "u2", "position": 0}])
        self.assertEqual(rows[-1]["counts"]["reservation_fires"], 1)

    def test_replay(self):
        del self.turns[0]["reply"]["operation"]
        rows = self.record()
        manifest = self.directory / "run.json"
        run = json.loads(manifest.read_bytes())
        current = run["build"]["sources_sha256"]
        recorded = "0" * 64
        run["build"]["sources_sha256"] = recorded
        manifest.write_text(json.dumps(run), encoding="utf-8")
        output = self.invoke("replay", self.directory)
        for digest in (current, recorded):
            self.assertIn(digest.encode(), output)
        self.assertIn(b"sources_match=false", output)

        check, = events(rows, "reservation_checked")
        self.assertEqual(check["reason"], "never_created")
        check["reason"] = "cancelled"
        for invalid in (rows, [r for r in rows if r is not check]):
            self.log.write_text("".join(json.dumps(r) + "\n" for r in invalid), encoding="utf-8")
            self.invoke("replay", self.directory, ok=False)


if __name__ == "__main__":
    EXE = sys.argv.pop(1)
    unittest.main()
