"""Local, read-only Codex runtime monitor. Python 3.10+."""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psutil

TOKEN_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens",
              "reasoning_output_tokens", "total_tokens")
STATES = ("API Waiting (estimated)", "Local Execution", "Tool Waiting",
          "Agent Coordination", "Context Compaction", "Blocked", "Unknown", "Idle")
TOOLS = {"exec_command": "Local Execution", "patch_apply": "Local Execution",
         "mcp_tool_call": "Tool Waiting", "web_search": "Tool Waiting",
         "dynamic_tool_call": "Tool Waiting", "collab_agent_spawn": "Agent Coordination",
         "collab_agent_interaction": "Agent Coordination",
         "collab_waiting": "Agent Coordination", "collab_close": "Agent Coordination",
         "collab_resume": "Agent Coordination"}
START = {"task_started", "turn_started"}
END = {"task_complete", "turn_complete", "turn_completed", "turn_aborted"}
UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
MAX_BODY = 8 * 1024 * 1024
TELEMETRY = {"codex.api_request", "codex.websocket_request", "codex.websocket_connect",
             "codex.sse_event", "codex.tool_result", "codex.websocket_event"}
SAFE_EVENT = set(START | END) | {"token_count", "token_usage_record", "session_meta",
              "context_compacted", "compacted", "context_compaction_begin",
              "context_compaction_end", "exec_approval_request", "apply_patch_approval_request",
              "tool_approval_response", "error", "stream_error", "function_call",
              "function_call_output", "custom_tool_call", "custom_tool_call_output",
              "reasoning", "turn_context", "item_started", "item_completed"}
SAFE_EVENT |= {k + s for k in TOOLS for s in ("_begin", "_end")}
SAFE_EVENT |= set(TELEMETRY)

def number(x):
    try:
        v = float(x)
        return v if math.isfinite(v) and v >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None

def timestamp(x):
    try:
        return dt.datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, AttributeError, OSError):
        return None

def sid(x):
    return x.lower() if isinstance(x, str) and UUID.fullmatch(x) else None

def mapping(x):
    return x if isinstance(x, dict) else {}

class Tail:
    """Incremental binary reader; never consumes a partial JSON line."""
    def __init__(self, path):
        self.path, self.offset, self.identity = path, 0, None
        self.discard = False
        self.errors = 0

    def poll(self, consume, reset=lambda: None, budget=4 * 1024 * 1024):
        try:
            with self.path.open("rb") as f:
                st = os.fstat(f.fileno())
                ident = (st.st_dev, st.st_ino)
                if self.identity is not None and (ident != self.identity or st.st_size < self.offset):
                    self.offset, self.discard = 0, False
                    reset()
                self.identity = ident
                f.seek(self.offset)
                used = 0
                while used < budget:
                    line = f.readline(1024 * 1024 + 1)
                    if not line:
                        break
                    if not line.endswith(b"\n"):
                        if len(line) > 1024 * 1024 or self.discard:
                            self.discard = True
                            self.offset = f.tell()
                            used += len(line)
                            self.errors += 1
                        break
                    self.offset = f.tell()
                    used += len(line)
                    if self.discard or len(line) > 1024 * 1024:
                        self.discard = False
                        self.errors += 1
                        continue
                    try:
                        consume(line)
                    except (ValueError, TypeError, UnicodeError, AttributeError, OverflowError):
                        self.errors += 1
        except OSError:
            self.errors += 1

class Session:
    def __init__(self, session_id):
        self.id = session_id
        self.first = self.last = self.since = None
        self.turn = False
        self.turn_id = None
        self.pending = {}
        self.wait = "Unknown"
        self.state = "Unknown"
        self.tokens = {}
        self.model = None
        self.totals = collections.Counter()
        self.timeline = collections.deque(maxlen=200)
        self.events = collections.deque(maxlen=35)
        self.calls = collections.Counter()
        self.fingerprints = collections.OrderedDict()
        self.repeats = self.repeat_tests = 0
        self.last_token = None
        self.compactions = 0
        self.salt = os.urandom(16)

    def state_now(self):
        if not self.turn:
            return "Idle"
        for state in ("Blocked", "Context Compaction", "Local Execution",
                      "Tool Waiting", "Agent Coordination"):
            if state in self.pending.values():
                return state
        return self.wait

    def transition(self, t):
        new = self.state_now()
        if self.since is None:
            self.since = t
        if new != self.state:
            if t > self.since:
                self.totals[self.state] += t - self.since
                self.timeline.append({"state": self.state, "start": self.since, "end": t})
            self.since, self.state = t, new

    def repeat(self, p):
        # Never expose raw commands or arguments, nor their fingerprints.
        cmd = p.get("command", p.get("arguments", p.get("input")))
        if cmd is None:
            return
        raw = json.dumps(cmd, sort_keys=True, ensure_ascii=False)
        key = hashlib.blake2b(raw.encode(), key=self.salt, digest_size=16).digest()
        if key in self.fingerprints:
            self.repeats += 1
            if re.search(r"\b(pytest|ctest|jest|unittest|cargo test|npm test|go test|dotnet test)\b", raw, re.I):
                self.repeat_tests += 1
        self.fingerprints[key] = 1
        self.fingerprints.move_to_end(key)
        if len(self.fingerprints) > 4096:
            self.fingerprints.popitem(last=False)

    def feed(self, record):
        if not isinstance(record, dict):
            return
        p = mapping(record.get("payload"))
        kind = record.get("type")
        if kind == "session_meta":
            self.id = sid(p.get("id")) or self.id
            k = kind
        elif kind in ("event_msg", "response_item"):
            k = p.get("type")
        else:
            k = kind
        if not isinstance(k, str):
            return
        t = timestamp(record.get("timestamp"))
        if t is None:
            return
        t = max(t, self.last or t)
        if self.first is None:
            self.first = self.since = t
        self.last = t
        if k == "turn_context":
            model = p.get("model")
            if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", model):
                self.model = model
        if k in START:
            turn_id = p.get("turn_id")
            if not self.turn or (turn_id and turn_id != self.turn_id):
                self.pending.clear()
            self.turn, self.turn_id, self.wait = True, turn_id, "API Waiting (estimated)"
        elif k in END:
            self.turn = False
            self.pending.clear()
        elif k in ("token_count", "token_usage_record"):
            info = mapping(p.get("info"))
            usage = mapping(info.get("total_token_usage") or p.get("total_token_usage"))
            if usage:
                self.tokens = {key: int(v) for key in TOKEN_KEYS
                               if (v := number(usage.get(key))) is not None}
                self.last_token = t
        elif k in ("context_compacted", "compacted"):
            self.compactions += 1
            self.pending.pop("compact", None)
        elif k == "context_compaction_begin":
            self.pending["compact"] = "Context Compaction"
        elif k == "context_compaction_end":
            self.pending.pop("compact", None)
        elif k in ("exec_approval_request", "apply_patch_approval_request"):
            self.pending["approval"] = "Blocked"
        elif k == "tool_approval_response":
            self.pending.pop("approval", None)
        elif k in ("error", "stream_error"):
            self.wait = "Unknown"
        elif k in ("function_call", "custom_tool_call") and kind == "response_item":
            call = p.get("call_id")
            if isinstance(call, str):
                self.pending["response:" + call] = "Tool Waiting"
                self.calls["response calls"] += 1
                self.repeat(p)
        elif k in ("function_call_output", "custom_tool_call_output") and kind == "response_item":
            call = p.get("call_id")
            if isinstance(call, str):
                self.pending.pop("response:" + call, None)
                self.wait = "API Waiting (estimated)"
        else:
            for prefix, state in TOOLS.items():
                if k == prefix + "_begin" or k == prefix + "_end":
                    call = p.get("call_id", p.get("id", prefix))
                    if not isinstance(call, str):
                        call = prefix
                    key = prefix + ":" + call
                    if k.endswith("_begin"):
                        self.pending.pop("approval", None)
                        if key not in self.pending:
                            self.calls[prefix] += 1
                            if "response:" + call not in self.pending:
                                self.repeat(p)
                        self.pending[key] = state
                    else:
                        self.pending.pop(key, None)
                        self.pending.pop("response:" + call, None)
                        self.wait = "API Waiting (estimated)"
                    break
        if k in SAFE_EVENT:
            self.events.append({"time": t, "event": k})
        self.transition(t)

    def snapshot(self, now):
        totals = dict(self.totals)
        timeline = list(self.timeline)
        age = max(0, now - self.last) if self.last is not None else None
        # An unfinished turn is not proof that a process still exists.
        # Extrapolate only a bounded 120 seconds after last event.
        horizon = min(now, self.last + 120) if self.last is not None else now
        if not self.turn and self.last is not None:
            horizon = self.last
        if self.since is not None and horizon > self.since:
            totals[self.state] = totals.get(self.state, 0) + horizon - self.since
            timeline.append({"state": self.state, "start": self.since, "end": horizon})
        active = sum(v for k, v in totals.items() if k != "Idle")
        ratios = {k: round(v / active * 100, 1) for k, v in totals.items()
                  if k != "Idle" and active > 0}
        return {"id": self.id, "model": self.model, "state": self.state if age is not None and age <= 120 else "Unknown",
                "last_state": self.state, "turn_open": self.turn, "event_age_s": age,
                "first": self.first, "last": self.last, "state_since": self.since,
                "tokens": self.tokens, "last_token": self.last_token, "seconds": totals,
                "ratios": ratios, "timeline": timeline[-200:], "events": list(self.events),
                "calls": dict(self.calls), "repeats": self.repeats, "repeat_tests": self.repeat_tests,
                "compactions": self.compactions}

class ProcessSampler:
    def __init__(self):
        self.prev = {}
        self.when = None

    def poll(self):
        now = time.monotonic()
        elapsed = now - self.when if self.when is not None else None
        current, roots, rows, seen = {}, [], [], set()
        processes = list(psutil.process_iter(["name", "pid", "ppid"]))
        ids = {p.pid for p in processes if (p.info.get("name") or "").lower() in ("codex", "codex.exe")}
        for p in processes:
            if p.pid in ids and p.info.get("ppid") not in ids:
                roots.append(p)
        for root in roots:
            row = {"pid": root.pid, "cpu_pct": None, "rss_bytes": 0, "read_bps": None,
                   "write_bps": None, "processes": 0, "session_id": None}
            try:
                argv = root.cmdline()
                # Associate only an explicit resume UUID, never infer from cwd.
                if "resume" in argv:
                    i = argv.index("resume")
                    if i + 1 < len(argv):
                        row["session_id"] = sid(argv[i+1])
                children = [root] + root.children(recursive=True)
            except (psutil.Error, OSError):
                children = [root]
            sums = [0., 0., 0.]
            valid = [False, False, False]
            for p in children:
                try:
                    key = (p.pid, p.create_time())
                    if key in seen:
                        continue
                    seen.add(key)
                    c = p.cpu_times()
                    cpu = c.user + c.system
                    row["rss_bytes"] += p.memory_info().rss
                    row["processes"] += 1
                    try:
                        io_count = p.io_counters()
                        values = (cpu, io_count.read_bytes, io_count.write_bytes)
                    except (psutil.Error, AttributeError, OSError):
                        values = (cpu, None, None)
                    current[key] = values
                    old = self.prev.get(key)
                    if elapsed and old:
                        for i, (a,b) in enumerate(zip(values, old)):
                            if a is not None and b is not None and a >= b:
                                sums[i] += (a-b)/elapsed
                                valid[i] = True
                except (psutil.Error, OSError):
                    continue
            row["cpu_pct"] = round(sums[0]*100,1) if valid[0] else None
            row["read_bps"] = round(sums[1]) if valid[1] else None
            row["write_bps"] = round(sums[2]) if valid[2] else None
            rows.append(row)
        self.prev, self.when = current, now
        return rows

def attrs(items):
    result = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        value = mapping(item.get("value"))
        if isinstance(key, str):
            result[key] = next((value[k] for k in ("stringValue","intValue","doubleValue","boolValue") if k in value), None)
    return result

def otlp_events(doc):
    """Allowlist only safe numeric metadata; no prompt, command, path or output."""
    for resource in doc.get("resourceLogs", []):
        ra = attrs(mapping(resource.get("resource")).get("attributes"))
        for scope in resource.get("scopeLogs", []):
            for log in scope.get("logRecords", []):
                a = {**ra, **attrs(log.get("attributes"))}
                name = a.get("event.name", log.get("eventName"))
                if not isinstance(name, str) or name not in TELEMETRY:
                    continue
                ns = number(log.get("timeUnixNano"))
                if not ns:
                    ns = number(log.get("observedTimeUnixNano"))
                if not ns:
                    continue
                row = {"time": ns/1e9, "event": name,
                       "session_id": next((s for k in ("conversation.id","session.id","thread.id","conversation_id","session_id","thread_id") if (s := sid(a.get(k)))), None)}
                for field in ("duration_ms","attempt","input_token_count","output_token_count",
                              "cached_token_count","reasoning_token_count","http.response.status_code"):
                    value = number(a.get(field))
                    if value is not None:
                        row[field] = value
                if a.get("event.kind") == "response.completed":
                    row["response_completed"] = True
                yield row

class Monitor:
    def __init__(self, home, limit=50):
        self.home, self.limit = home, limit
        self.lock = threading.RLock()
        self.sessions = {}
        self.tails = {}
        self.telemetry = collections.deque(maxlen=5000)
        self.log_events = collections.deque(maxlen=50)
        self.log_tail = Tail(home / "log" / "codex-tui.log")
        self.proc = ProcessSampler()
        self.snapshot_data = {}
        self.otel_received = 0
        self.last_scan = 0
        self.paths = []

    def log_line(self, raw):
        # Only allowlisted event name and timestamp, no raw text.
        match = re.search(rb'event\.name\s*=\s*"?((?:codex\.)[a-z_]+)', raw)
        if match:
            name = match.group(1).decode("ascii")
            if name in TELEMETRY:
                self.log_events.append({"event": name, "time": timestamp(raw.split(b" ",1)[0].decode("ascii","ignore"))})

    def scan(self):
        now = time.time()
        if now - self.last_scan > 5:
            found = []
            for p in (self.home / "sessions").rglob("rollout-*.jsonl"):
                try:
                    found.append((p.stat().st_mtime, p))
                except OSError:
                    pass
            self.paths = [p for _,p in sorted(found, reverse=True)[:self.limit]]
            self.last_scan = now
            for p in list(self.tails):
                if p not in self.paths:
                    self.tails.pop(p)
                    self.sessions.pop(p, None)
        for p in self.paths:
            if p not in self.tails:
                self.tails[p] = Tail(p)
                self.sessions[p] = Session(sid(p.stem[-36:]) or hashlib.sha256(p.name.encode()).hexdigest()[:16])
            def reset(p=p):
                self.sessions[p] = Session(self.sessions[p].id)
            self.tails[p].poll(lambda raw,p=p: self.sessions[p].feed(json.loads(raw)), reset)
        if self.log_tail.path.is_file():
            self.log_tail.poll(self.log_line, self.log_events.clear)
        processes = self.proc.poll()
        with self.lock:
            rows = []
            for p, s in self.sessions.items():
                row = s.snapshot(now)
                row["parse_errors"] = self.tails[p].errors
                try:
                    row["backlog_bytes"] = max(0, p.stat().st_size-self.tails[p].offset)
                except OSError:
                    row["backlog_bytes"] = None
                rows.append(row)
            rows.sort(key=lambda r:r["last"] or 0, reverse=True)
            self.snapshot_data = {"now": now, "sessions": rows, "processes": processes,
                                  "log_events": list(self.log_events), "telemetry": list(self.telemetry)[-500:],
                                  "otel_received": self.otel_received, "session_limit": self.limit}

    def run(self):
        while True:
            try:
                self.scan()
            except (OSError, psutil.Error):
                pass
            time.sleep(1)

    def ingest(self, doc):
        rows = list(otlp_events(doc))
        with self.lock:
            self.telemetry.extend(rows)
            self.otel_received += len(rows)
        return len(rows)

def make_server(monitor, port, web=True):
    html = Path(__file__).with_name("dashboard.html").read_bytes() if web else None
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def allowed(self):
            host = self.headers.get("Host","")
            origin = self.headers.get("Origin")
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            return host in hosts and (origin is None or origin in {"http://"+h for h in hosts})
        def send_data(self, status, data, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            if not self.allowed():
                self.send_error(403)
                return
            if not web:
                self.send_error(404)
                return
            if self.path == "/":
                self.send_data(200, html, "text/html; charset=utf-8")
            elif self.path == "/api/snapshot":
                with monitor.lock:
                    data = json.dumps(monitor.snapshot_data, allow_nan=False).encode()
                self.send_data(200, data, "application/json")
            else:
                self.send_error(404)
        def do_POST(self):
            if not self.allowed() or self.path != "/v1/logs":
                self.send_error(403)
                return
            try:
                n = int(self.headers.get("Content-Length","0"))
                if not 0 < n <= MAX_BODY:
                    self.send_error(413)
                    return
                self.connection.settimeout(5)
                raw = self.rfile.read(n)
                if self.headers.get("Content-Encoding") == "gzip":
                    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
                        raw = f.read(MAX_BODY+1)
                    if len(raw)>MAX_BODY:
                        self.send_error(413)
                        return
                if "protobuf" in self.headers.get("Content-Type",""):
                    from google.protobuf.json_format import MessageToDict
                    from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
                    msg = ExportLogsServiceRequest()
                    msg.ParseFromString(raw)
                    doc = MessageToDict(msg)
                    monitor.ingest(doc)
                    self.send_data(200, b"", "application/x-protobuf")
                elif "application/json" in self.headers.get("Content-Type",""):
                    monitor.ingest(json.loads(raw))
                    self.send_data(200, b"{}", "application/json")
                else:
                    self.send_error(415)
            except Exception:
                # Do not emit request content or exception messages.
                self.send_error(400, "Invalid OTLP request")
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)

def serve(monitor, port):
    server = make_server(monitor, port)
    threading.Thread(target=monitor.run, daemon=True).start()
    print(f"Codex Runtime Monitor: http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--sessions", type=int, default=50)
    parser.add_argument("--cli", action="store_true", help="terminal UI, no browser or HTTP server by default")
    parser.add_argument("--otel", action="store_true", help="enable loopback OTLP receiver in CLI mode")
    parser.add_argument("--interval", type=float, default=1.0, help="CLI refresh seconds")
    parser.add_argument("--session", help="unique session ID prefix to display")
    parser.add_argument("--once", action="store_true", help="CLI single snapshot")
    parser.add_argument("--stream", action="store_true", help="CLI append-only output, no screen clearing")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.sessions <= 500:
        parser.error("port 1..65535, sessions 1..500")
    if not math.isfinite(args.interval) or not 0.2 <= args.interval <= 3600:
        parser.error("interval must be 0.2..3600 seconds")
    monitor = Monitor(args.home, args.sessions)
    if args.cli or args.once or args.stream:
        from terminal_ui import run_cli
        server = make_server(monitor, args.port, web=False) if args.otel else None
        if server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            run_cli(monitor, args.interval, args.session, args.once, args.stream, args.otel)
        finally:
            if server:
                server.shutdown()
                server.server_close()
    else:
        serve(monitor, args.port)

if __name__ == "__main__":
    main()
