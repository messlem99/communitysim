"""Peak-limiting controller with an isolated HTTP session for each run."""

import argparse
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import isfinite
from threading import Lock


def serve(port, cap, max_discharge, reserve, max_age):
    sessions = {}
    lock = Lock()

    def control(frame):
        if not frame["gateway"]:
            return {}
        now = datetime.fromisoformat(frame["time"])
        readings = frame["measurements"]
        values = []
        for name in ("grid", "energy"):
            entry = readings[name]
            value = entry["value"]
            if entry["quality"] != "available" or type(value) not in (int, float) or not isfinite(value):
                return {}
            age = (now - datetime.fromisoformat(entry["time"])).total_seconds()
            if not 0 <= age <= max_age:
                return {}
            values.append(value)
        grid, energy = values
        # The previous applied dispatch is unavailable here; grid power is a measured feedback value.
        return {"dispatch": -min(max_discharge, max(0, grid - cap)) if energy > reserve else 0}

    def event(message):
        kind = message["event"]
        run = message["run"]
        if message["protocol"] != "1" or not isinstance(run, str) or not run:
            raise ValueError("invalid protocol or session")
        with lock:
            if kind == "start":
                ports = message["ems"]
                for name, access, unit in (("grid", "read", "kW"), ("energy", "read", "kWh"),
                                           ("dispatch", "write", "kW")):
                    if ports[name]["access"] != access or ports[name]["port"]["unit"] != unit:
                        raise ValueError(f"{name}: incompatible interface")
                if run in sessions or len(sessions) >= 64:
                    raise ValueError("session is duplicate or active-session limit reached")
                sessions[run] = -1
                return {"ready": True}
            previous = sessions[run]
            if kind == "end":
                del sessions[run]
                return {"closed": True}
            if kind != "step":
                raise ValueError("unknown event")
            index = message["index"]
            if type(index) is not int or index <= previous:
                raise ValueError("step index must advance")
            commands = control(message)
            sessions[run] = index
            return {"commands": commands}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", 0))
                if self.path != "/ems" or not 1 <= size <= 1_000_000:
                    raise ValueError("invalid route or request size")
                response = event(json.loads(self.rfile.read(size)))
                code = 200
            except (ValueError, KeyError, TypeError) as exc:
                response, code = {"error": str(exc)}, 400
            content = json.dumps(response, allow_nan=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"EMS listening on 127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description="Run the independent peak-limiting EMS")
    parser.add_argument("--port", type=int, default=3040)
    parser.add_argument("--cap", type=float, default=1)
    parser.add_argument("--max-discharge", type=float, default=2)
    parser.add_argument("--reserve", type=float, default=2)
    parser.add_argument("--max-age", type=float, default=900)
    args = parser.parse_args()
    if any(not isfinite(value) or value < 0 for value in (args.cap, args.max_discharge,
                                                           args.reserve, args.max_age)):
        parser.error("controller limits must be finite and nonnegative")
    try:
        serve(args.port, args.cap, args.max_discharge, args.reserve, args.max_age)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
