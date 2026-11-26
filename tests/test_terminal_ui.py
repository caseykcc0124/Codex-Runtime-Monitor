import unittest
from terminal_ui import render, choose_session, bar

class TestTerminalUI(unittest.TestCase):
    def test_empty(self):
        frame = render({}, height=100)
        self.assertIn("No codex", frame)
        self.assertIn("Waiting for Codex", frame)
        self.assertIn("OTLP: off", frame)

    def test_select_and_render(self):
        old = {"id":"old", "turn_open":False}
        active = {"id":"active", "turn_open":True, "event_age_s":2,
                  "state":"Local Execution", "ratios":{"Local Execution":100},
                  "seconds":{"Local Execution":10}, "tokens":{"input_tokens":1234}}
        self.assertIs(choose_session([old,active]), active)
        self.assertIs(choose_session([old,active],"ol"), old)
        self.assertIsNone(choose_session([old,active],"bad"))
        frame = render({"sessions":[old,active]},height=100)
        self.assertIn("1,234",frame)
        self.assertIn("100%",frame)
        self.assertIn("Local Execution",frame)
        self.assertNotIn("SECRET", frame)

    def test_width_height(self):
        frame = render({},width=30,height=4)
        self.assertLessEqual(len(frame.splitlines()),4)
        self.assertTrue(all(len(line)<=30 for line in frame.splitlines()))
        self.assertEqual(bar(None,3),"???")
        self.assertEqual(bar(50,10),"#####.....")

    def test_otel_separation(self):
        row={"id":"one","state":"Unknown"}
        frame=render({"sessions":[row],"telemetry":[
            {"session_id":"one","duration_ms":125,"event":"codex.api_request"},
            {"session_id":None,"duration_ms":500,"event":"codex.api_request"}]},
            otel=True,height=100)
        self.assertIn("matching 1 | unassigned 1",frame)
        self.assertIn("125ms",frame)
        self.assertIn("500ms",frame)
