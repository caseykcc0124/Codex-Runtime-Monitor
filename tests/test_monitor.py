import json
from pathlib import Path
import tempfile
import unittest

from monitor import Session, Tail, Monitor, otlp_events

def record(t, event, **p):
    return {"timestamp":f"2026-01-01T00:00:{t:02d}Z",
            "type":"event_msg","payload":{"type":event,**p}}

class TestMonitor(unittest.TestCase):
    def test_parallel_and_tokens(self):
        s=Session("test")
        for event in [
            record(0,"task_started"),record(2,"exec_command_begin",call_id="a",command=["pytest"]),
            record(3,"mcp_tool_call_begin",call_id="b"),
            record(5,"exec_command_end",call_id="a"),
            record(7,"mcp_tool_call_end",call_id="b"),
            record(8,"token_count",info={"total_token_usage":{"input_tokens":100,"output_tokens":20,"reasoning_output_tokens":5,"total_tokens":120}}),
            record(9,"task_complete")]:
            s.feed(event)
        x=s.snapshot(s.last)
        self.assertEqual(x["seconds"]["Local Execution"],3)
        self.assertEqual(x["seconds"]["Tool Waiting"],2)
        self.assertEqual(x["seconds"]["API Waiting (estimated)"],4)
        self.assertEqual(x["tokens"]["total_tokens"],120)
        self.assertEqual(x["state"],"Idle")
        self.assertNotIn("pytest",json.dumps(x))
        self.assertAlmostEqual(sum(x["ratios"].values()),100,places=0)

    def test_stale_and_repeat(self):
        s=Session("test")
        for event in [record(0,"task_started"),
                      record(1,"exec_command_begin",call_id="a",command=["pytest"]),
                      record(2,"exec_command_end",call_id="a"),
                      record(3,"exec_command_begin",call_id="b",command=["pytest"])]:
            s.feed(event)
        x=s.snapshot(s.last+500)
        self.assertEqual(x["state"],"Unknown")
        self.assertEqual(x["repeat_tests"],1)
        self.assertLess(sum(x["seconds"].values()),125)

    def test_partial_and_rotation(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"test.jsonl"
            p.write_bytes(b'{"x":1')
            t=Tail(p);out=[]
            t.poll(lambda x:out.append(json.loads(x)))
            self.assertEqual(out,[])
            with p.open("ab") as f:f.write(b'}\n')
            t.poll(lambda x:out.append(json.loads(x)))
            self.assertEqual(out,[{"x":1}])
            p.write_bytes(b'{}\n')
            t.poll(lambda x:out.append(json.loads(x)),out.clear)
            self.assertEqual(out,[{}])

    def test_otlp_privacy(self):
        doc={"resourceLogs":[{"scopeLogs":[{"logRecords":[{
            "timeUnixNano":"1000000000","attributes":[
                {"key":"event.name","value":{"stringValue":"codex.api_request"}},
                {"key":"duration_ms","value":{"intValue":"250"}},
                {"key":"attempt","value":{"intValue":"2"}},
                {"key":"output","value":{"stringValue":"SECRET"}}]}]}]}]}
        rows=list(otlp_events(doc))
        self.assertEqual(rows[0]["duration_ms"],250)
        self.assertEqual(rows[0]["attempt"],2)
        self.assertNotIn("SECRET",json.dumps(rows))

    def test_scan(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"sessions";p.mkdir()
            path=p/"rollout-test.jsonl"
            path.write_text(json.dumps(record(0,"task_started"))+"\n")
            m=Monitor(Path(d))
            m.scan()
            self.assertEqual(len(m.snapshot_data["sessions"]),1)
            self.assertEqual(m.snapshot_data["sessions"][0]["last_state"],"API Waiting (estimated)")

if __name__=="__main__":
    unittest.main()
