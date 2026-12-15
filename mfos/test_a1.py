"""Exercise the fixed host and its on-disk replay through the public executable."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HOUR = 3_600_000
OPERATION = json.dumps({"name": "lookup_observation", "arguments": {"id": "A"}})


def turn(at_ms=0, end="normal", operation=None):
    reply = {"text": "21:15", "end": end}
    if operation is not None:
        reply["operation"] = operation
    return {"at_ms": at_ms, "text": "開始時刻は？", "reply": reply}


def history_item(mid, origin, **extra):
    return {"id": mid, "role": "assistant", "author": "fixture", "created_ms": 0,
            "text": "同じ文面", "origin": origin, **extra}


@unittest.skipUnless(__name__ == "__main__", "CTest supplies the built mfos-a1 executable")
class HostTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scenario = self.root / "scenario.json"
        self.index = 0

    def invoke(self, *args, ok=True):
        result = subprocess.run([EXE, *args], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0 if ok else 1, (args, result))
        if not ok:
            self.assertNotIn(b" OK ", result.stdout)

    def record(self, *turns, history=(), ok=True):
        self.index += 1
        self.directory = self.root / str(self.index)
        script = {"history": list(history), "turns": list(turns), "until_ms": HOUR}
        self.scenario.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
        self.invoke("run", self.scenario, self.directory, ok=ok)
        if not ok:
            return
        self.log = self.directory / "events.jsonl"
        before = self.log.read_bytes()
        self.scenario.unlink()
        self.invoke("replay", self.directory)
        self.assertEqual(self.log.read_bytes(), before)
        run = json.loads((self.directory / "run.json").read_bytes())
        self.assertEqual(run["schema_version"], 1)
        self.assertEqual(run["scenario"], script)
        self.rows = [json.loads(line) for line in before.splitlines()]
        for i, event in enumerate(self.rows, 1):
            self.assertEqual((event["seq"], event["event_id"]), (i, f"e{i}"))
            self.assertTrue(event["source"])
            for key in ("run_id", "session_id"):
                self.assertTrue(run[key])
                self.assertEqual(event[key], run[key])
        self.assertEqual(self.rows[0]["type"], "session_started")
        self.assertEqual(self.rows[0]["at_ms"], 0)
        self.assertEqual(self.rows[-1]["type"], "session_ended")
        self.assertEqual(self.rows[-1]["at_ms"], HOUR)
        self.assertEqual(self.rows[-1]["performance_ms"], "unknown")
        self.counts = self.rows[-1]["counts"]
        self.assertEqual(self.counts["operations_executed"], 0)
        self.assertEqual(self.counts["model_generations"], 0)

    def events(self, kind):
        return [row for row in self.rows if row["type"] == kind]

    def only(self, kind):
        rows = self.events(kind)
        self.assertEqual(len(rows), 1, kind)
        return rows[0]

    def test_idle(self):
        self.record()
        self.assertEqual(len(self.rows), 2)
        for key in ("received", "activations", "backend_calls", "answered", "fixed_outputs"):
            self.assertEqual(self.counts[key], 0, key)

    def test_normal(self):
        self.record(turn())
        self.assertEqual([e["type"] for e in self.rows], [
            "session_started", "input_received", "activation_started", "input_assembled",
            "input_submitted", "input_evaluated", "output_generated", "generation_ended",
            "operation_result", "activation_ended", "session_ended"])
        for key in ("received", "activations", "backend_calls", "answered", "fixed_outputs"):
            self.assertEqual(self.counts[key], 1, key)
        request = self.only("input_received")
        self.assertEqual(request["message"]["text"], turn()["text"])
        for row in self.rows[2:-1]:
            self.assertEqual(row["at_ms"], 0)
            self.assertEqual(row["request_id"], request["event_id"])
            self.assertEqual(row["activation_id"], self.only("activation_started")["activation_id"])
        self.assertEqual(self.only("input_evaluated")["status"], "not_applicable")
        self.assertEqual(self.only("output_generated")["message"]["origin"], "fixed")
        self.assertEqual(self.only("generation_ended")["reason"], "normal")
        op = self.only("operation_result")
        self.assertEqual((op["requested"], op["parse"], op["decision"], op["executed"]),
                         (False, "absent", "none", False))
        end = self.only("activation_ended")
        self.assertTrue(end["backend_called"] and end["presented"] and end["answered"])
        self.scenario.write_text('{"history":[],"turns":[],"until_ms":0}', encoding="utf-8")
        self.invoke("run", self.scenario, self.directory, ok=False)
        self.assertEqual([json.loads(line) for line in self.log.read_bytes().splitlines()], self.rows)

    def test_assembly(self):
        self.record({"at_ms": 1, "text": "test", "fail_assembly": True})
        self.assertEqual([e["type"] for e in self.rows], [
            "session_started", "input_received", "activation_started", "input_assembly_failed",
            "activation_ended", "session_ended"])
        self.assertEqual(self.counts["received"], 1)
        end = self.only("activation_ended")
        self.assertEqual(end["reason"], "assembly_error")
        for key in ("backend_called", "presented", "answered"):
            self.assertFalse(end[key], key)
        for key in ("backend_calls", "answered", "fixed_outputs"):
            self.assertEqual(self.counts[key], 0, key)

    def test_malformed(self):
        for raw, expected in ((OPERATION[:-1], "invalid"), (OPERATION + " junk", "invalid"),
                              (OPERATION + "\0junk", "invalid"), ('{"name":"other",' + OPERATION[1:], "invalid"),
                              ("{}", "invalid"), (OPERATION, "valid")):
            with self.subTest(raw=raw):
                self.record(turn(operation=raw))
                self.assertEqual(self.only("generation_ended")["reason"], "normal")
                op = self.only("operation_result")
                self.assertEqual((op["requested"], op["parse"], op["decision"], op["executed"]),
                                 (True, expected, "denied", False))

    def test_stops(self):
        for reason in ("token_limit", "host_stop", "inference_error"):
            with self.subTest(reason=reason):
                self.record(turn(end=reason, operation=OPERATION))
                self.assertEqual(self.only("generation_ended")["reason"], reason)
                self.assertEqual(self.only("activation_ended")["reason"], reason)
                self.assertEqual(self.counts["activations"], 1)
                self.assertEqual(self.counts["backend_calls"], 1)
                self.assertEqual(self.counts["answered"], 0)
                op = self.only("operation_result")
                self.assertEqual((op["parse"], op["executed"]), ("skipped", False))

        # A later explicit request starts cleanly after a failure and a partial output.
        failed = {"at_ms": 0, "text": "first", "fail_assembly": True}
        self.record(failed, turn(1, end="host_stop"), turn(2))
        self.assertEqual([e["reason"] for e in self.events("activation_ended")],
                         ["assembly_error", "host_stop", "normal"])
        self.assertEqual(self.counts["backend_calls"], 2)
        self.assertEqual(self.counts["answered"], 1)
        last = self.events("input_received")[-1]["message"]["id"]
        self.assertEqual(self.events("input_submitted")[-1]["messages"], [{"message_id": last, "position": 0}])

    def test_provenance(self):
        history = [history_item("old", "model"), history_item("copy", "synthetic")]
        self.record(turn(1), history=history)
        self.assertEqual([e["message"] for e in self.events("history_imported")], history)
        presented = self.only("input_submitted")["messages"]
        self.assertEqual([m["message_id"] for m in presented[:2]], ["old", "copy"])
        history.append(history_item("edited", "replacement", replaces="old"))
        self.record(turn(1), turn(2), history=history)
        self.assertEqual([e["message"] for e in self.events("history_imported")], history)
        for item in history:
            self.assertEqual(self.counts["imported_by_origin"][item["origin"]], 1)
        self.assertEqual(self.counts["fixed_outputs"], 2)
        first, second = self.events("input_submitted")
        self.assertNotEqual(first["activation_id"], second["activation_id"])
        users = [e["message"]["id"] for e in self.events("input_received")]
        assistant = self.events("output_generated")[0]["message"]["id"]
        ids = ["edited", "copy", users[0]]
        for event, expected in ((first, ids), (second, ids + [assistant, users[1]])):
            self.assertEqual([(m["position"], m["message_id"]) for m in event["messages"]],
                             list(enumerate(expected)))

        # Reuse a previously recorded pair, including its original IDs.
        self.record(turn())
        pair = [self.only(kind)["message"] for kind in ("input_received", "output_generated")]
        self.record(turn(), history=pair)
        ids = [m["message_id"] for m in self.only("input_submitted")["messages"]]
        self.assertEqual(ids[:2], [m["id"] for m in pair])
        self.assertEqual(len(set(ids + [self.only("output_generated")["message"]["id"]])), 4)
        self.assertEqual(self.counts["fixed_outputs"], 1)
        self.assertEqual(self.counts["imported_by_origin"]["fixed"], 1)

    def test_corruption(self):
        def rewrite(rows):
            self.log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

        self.record()
        rewrite(self.rows[:-1])
        self.invoke("replay", self.directory, ok=False)
        self.record(turn(), turn(10))
        original = self.log.read_bytes()
        for invalid in (original + b"{}\n", original + b"{", original.replace(b"\n", b"\0junk\n", 1),
                        original.replace(b"{", b'{"seq":999,', 1)):
            self.log.write_bytes(invalid)
            self.invoke("replay", self.directory, ok=False)
        rewrite(self.rows)
        self.invoke("replay", self.directory)
        rewrite([r for r in self.rows if r["type"] != "generation_ended"])
        self.invoke("replay", self.directory, ok=False)
        first_id = self.events("activation_started")[0]["activation_id"]
        for kind, field, value in (("activation_started", "activation_id", first_id),
                                   ("input_submitted", "request_id", "e9999"),
                                   ("generation_ended", "reason", "token_limit"),
                                   ("operation_result", "executed", True)):
            with self.subTest(field=field):
                row = self.events(kind)[-1]
                saved = row[field]
                row[field] = value
                rewrite(self.rows)
                self.invoke("replay", self.directory, ok=False)
                row[field] = saved
        rewrite(self.rows)
        manifest = self.directory / "run.json"
        data = json.loads(manifest.read_bytes())
        data["build"] = {}
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.invoke("replay", self.directory, ok=False)

    def test_invalid(self):
        self.record(turn(-1), ok=False)
        self.record(turn(2**64 - 1), ok=False)
        self.record(turn(2), turn(1), ok=False)
        self.record(turn(HOUR + 1), ok=False)
        self.record(turn(end="typo"), ok=False)
        self.record(history=[history_item("x", "model", created_ms=2**64 - 1)], ok=False)
        self.record(history=[history_item("x", "replacement", replaces="missing")], ok=False)
        self.record(history=[history_item("x", "model"), history_item("x", "synthetic")], ok=False)


if __name__ == "__main__":
    EXE, CASE = sys.argv[1:]
    unittest.main(argv=[sys.argv[0], "HostTest.test_" + CASE])
