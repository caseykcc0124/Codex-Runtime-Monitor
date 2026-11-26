"""Terminal UI for the shared Codex runtime monitor; standard library only."""
import datetime as dt
import os
import shutil
import sys
import time

API = "API Waiting (estimated)"

def fmt(v, suffix=""):
    return "N/A" if v is None else f"{v:,.1f}".removesuffix(".0") + suffix

def mb(v, suffix=" MB"):
    return fmt(v / 1048576 if v is not None else None, suffix)

def clock(v):
    return dt.datetime.fromtimestamp(v).strftime("%H:%M:%S") if v is not None else "N/A"

def duration(v):
    if v is None:
        return "N/A"
    n = max(0, int(v))
    return f"{n//3600:02d}:{n//60%60:02d}:{n%60:02d}"

def bar(v, width=20):
    if v is None:
        return "?" * width
    n = max(0, min(width, round(v / 100 * width)))
    return "#" * n + "." * (width - n)

def choose_session(rows, prefix=None):
    if prefix:
        matches = [s for s in rows if s["id"].lower().startswith(prefix.lower())]
        return matches[0] if len(matches) == 1 else None
    # Recent active turns before historical sessions; no PID association inferred.
    return next((s for s in rows if s.get("turn_open") and
                 s.get("event_age_s") is not None and s["event_age_s"] <= 120),
                rows[0] if rows else None)

def render(snapshot, prefix=None, width=100, height=35, otel=False):
    rows = snapshot.get("sessions", [])
    procs = snapshot.get("processes", [])
    selected = choose_session(rows, prefix)
    lines = [
        "CODEX RUNTIME MONITOR | CLI | " + clock(snapshot.get("now")),
        f"{len(procs)} Codex process trees | {len(rows)} recent sessions | Ctrl+C to exit",
        "=" * width,
        "LOCAL PROCESS TREES (100% CPU = one logical core; no inferred session mapping)",
        "PID      CPU       RAM         READ/s      WRITE/s     CHILDREN+ROOT",
    ]
    for p in procs[:4]:
        lines.append(f"{p['pid']:<8} {fmt(p.get('cpu_pct'), '%'):<9} "
                     f"{mb(p.get('rss_bytes')):<11} {mb(p.get('read_bps')):<11} "
                     f"{mb(p.get('write_bps')):<11} {p.get('processes',0)}")
    if not procs:
        lines.append("No codex / codex.exe process detected.")
    elif len(procs) > 4:
        lines.append(f"... {len(procs)-4} more process trees")
    lines.append("")
    if selected:
        s = selected
        ratios, tokens = s.get("ratios", {}), s.get("tokens", {})
        lines.extend([
            f"SESSION {s['id']}  |  {s.get('model') or 'model unknown'}",
            f"State: {s.get('state', 'Unknown')} | Last event: {fmt(s.get('event_age_s'),'s')} ago"
            f" | Recorded span: {duration(s['last']-s['first'] if s.get('last') is not None and s.get('first') is not None else None)}",
            f"Tokens: input {fmt(tokens.get('input_tokens'))} | output {fmt(tokens.get('output_tokens'))}"
            f" | reasoning {fmt(tokens.get('reasoning_output_tokens'))}",
            f"Cached input: {fmt(tokens.get('cached_input_tokens'))} | total: {fmt(tokens.get('total_tokens'))}"
            f" | last report: {clock(s.get('last_token'))}",
            "TIME DISTRIBUTION (estimated; excludes Idle; overlapping states prioritized)",
        ])
        for label, key in [("API wait (est.)", API), ("Local execution","Local Execution"),
                           ("Tool waiting","Tool Waiting"), ("Agent coordination","Agent Coordination"),
                           ("Compaction","Context Compaction"), ("Blocked","Blocked"), ("Unknown","Unknown")]:
            v=ratios.get(key, 0 if ratios else None)
            lines.append(f" {label:<19} [{bar(v)}] {fmt(v,'%'):>7}  {duration(s.get('seconds',{}).get(key,0 if ratios else None))}")
        lines.append(f"Repeated calls: {s.get('repeats',0)} | repeated tests: {s.get('repeat_tests',0)} | compaction markers: {s.get('compactions',0)}")
        if (s.get("backlog_bytes") or 0)>0:
            lines.append(f"WARNING: reading history; backlog {mb(s['backlog_bytes'])}.")
        if s.get("turn_open") and (s.get("event_age_s") or 0)>30:
            lines.append("WARNING: no recent event; work or waiting may still be ongoing.")
        if s.get("parse_errors"):
            lines.append(f"Read/parse errors: {s['parse_errors']}")
    else:
        lines.append("Session not found or prefix ambiguous." if prefix else "Waiting for Codex session JSONL...")
    lines.append("")
    events = snapshot.get("telemetry", [])
    matched = [e for e in events if selected and e.get("session_id")==selected["id"]]
    unassigned = [e for e in events if not e.get("session_id")]
    lines.append(f"OTLP: {'enabled' if otel else 'off'} | matching {len(matched)} | unassigned {len(unassigned)}")
    if otel:
        for group,label in [(matched,"session"),(unassigned,"unassigned")]:
            recent = next((e for e in reversed(group) if e.get("duration_ms") is not None),None)
            retries = sum((e.get("attempt") or 0)>1 for e in group)
            lines.append(f" {label}: last duration {fmt(recent['duration_ms'],'ms') if recent else 'N/A'}"
                         f" | retry events {retries} | {recent['event'] if recent else 'no completed timing'}")
    if selected:
        for e in selected.get("events", [])[-3:][::-1]:
            lines.append(f" {clock(e.get('time'))}  {e.get('event','')}")
    if len(rows)>1:
        lines.append("OTHER SESSIONS (use --session / -Session with unique ID prefix)")
        for s in [x for x in rows if x is not selected][:5]:
            lines.append(f" {s['id']}  {s.get('state','Unknown')}  age {fmt(s.get('event_age_s'),'s')}")
    # A narrow or short terminal must not wrap and scroll a live display.
    if len(lines)>height:
        lines = lines[:max(1,height-1)]+["... enlarge terminal or use --stream for all rows"]
    return "\n".join(x[:width] for x in lines)

def enable_vt():
    if not sys.stdout.isatty():
        return False
    if os.name != "nt":
        return os.environ.get("TERM") != "dumb"
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        k.GetStdHandle.argtypes = [wintypes.DWORD]
        k.GetStdHandle.restype = wintypes.HANDLE
        k.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = k.GetStdHandle(-11 & 0xffffffff)
        mode = wintypes.DWORD()
        return bool(k.GetConsoleMode(handle, ctypes.byref(mode)) and
                    k.SetConsoleMode(handle, mode.value | 4))
    except (AttributeError, OSError, ValueError):
        return False

def run_cli(monitor, interval=1.0, prefix=None, once=False, stream=False, otel=False):
    live = not (stream or once) and enable_vt()
    try:
        if live:
            print("\x1b[?25l", end="", flush=True)
        while True:
            monitor.scan()
            with monitor.lock:
                snapshot = monitor.snapshot_data
            size = shutil.get_terminal_size((100,40))
            width = max(20, size.columns-1) if live else max(100,size.columns)
            height = max(1,size.lines-1) if live else 1000
            frame = render(snapshot, prefix, width, height, otel)
            print(("\x1b[H\x1b[2J" if live else "")+frame, flush=True)
            if once:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        if live:
            print("\x1b[?25h", end="", flush=True)
