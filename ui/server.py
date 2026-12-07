"""Local browser workspace."""

import json
from concurrent.futures import ThreadPoolExecutor
from re import fullmatch
from shutil import copyfileobj
from threading import Event, Lock
from uuid import uuid4
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from engine.compiler import compile_installation
from engine.controller import bind
from engine.models import CATALOG
from engine.registry import browser_driver, selected
from engine.workflow import compare, run, validate


FILES = Path(__file__).resolve().parent
EXAMPLE = FILES.parent / "examples"
MAX_BODY = 32_000_000
MAX_STEPS = 400_000


def demo():
    config = json.loads((EXAMPLE / "registered.json").read_text())
    _, experiment = validate(config, EXAMPLE)
    config["experiment"]["inputs"] = {name: list(values) for name, values in experiment.inputs.items()}
    return config


def lab():
    from datetime import timedelta
    from engine.scenario import timestamp

    config = demo()
    experiment = config["experiment"]
    start = timestamp(experiment["start"])
    prices = [.12, .12, .40, .40]
    forecasts = {"net_load": [a - b for a, b in zip(experiment["inputs"]["house.demand"],
                                                   experiment["inputs"]["pv.generation"], strict=True)],
                 "tariff": prices}
    config["installation"]["forecasts"] = {
        "net_load": {"unit": "kW", "horizon": len(prices)},
        "tariff": {"unit": "currency/kWh", "horizon": len(prices)},
    }
    experiment["forecasts"] = {
        name: [{"issued": start.isoformat(), "target": (start + timedelta(seconds=i * experiment["seconds"])).isoformat(),
                "value": value} for i, value in enumerate(values)] for name, values in forecasts.items()
    }
    config["controllers"].update({
        "Graph": {
            "driver": {"type": "graph", "version": "1", "parameters": {"threshold": 2, "response": -2},
                       "blocks": [{"id": "threshold", "op": "parameter", "source": "threshold"},
                                  {"id": "peak", "op": "gt", "args": ["grid", "threshold"]},
                                  {"id": "down", "op": "parameter", "source": "response"},
                                  {"id": "idle", "op": "constant", "value": 0},
                                  {"id": "setpoint", "op": "select", "args": ["peak", "down", "idle"]}],
                       "outputs": {"dispatch": "setpoint"}},
            "observations": {"grid": "grid"}, "actions": {"dispatch": "dispatch"},
        },
        "Python": {
            "driver": {"type": "python", "version": "1", "image": "python",
                       "code": "def control(observation):\n"
                               "    grid = observation['grid']\n"
                               "    energy = observation['energy']\n"
                               "    if grid is None or energy is None:\n"
                               "        return {'dispatch': 0}\n"
                               "    debug['stored_energy'] = energy\n"
                               "    return {'dispatch': -2 if grid > 2 and energy > 2 else 0}\n"},
            "observations": {"grid": "grid", "energy": "energy"}, "actions": {"dispatch": "dispatch"},
        },
        "MPC": {
            "driver": {"type": "mpc", "version": "1", "energy": "energy", "dispatch": "dispatch",
                       "load": "load", "price": "price", "parameters": {"capacity": 10, "power": 3,
                         "horizon": 4, "resolution": 40, "target": 4}},
            "observations": {"energy": "energy"}, "actions": {"dispatch": "dispatch"},
            "forecasts": {"load": "net_load", "price": "tariff"},
        },
        "DensePolicyExample": {
            "driver": {"type": "rl", "version": "1", "inputs": ["grid"], "outputs": {"dispatch": [-3, 3]},
                       "missing": 0, "layers": [{"weights": [[-.2]], "bias": [0], "activation": "tanh"}]},
            "observations": {"grid": "grid"}, "actions": {"dispatch": "dispatch"},
            "preprocess": {"grid": {"offset": 1, "scale": 2}},
        },
    })
    return config


def browser_config(config, allowed=()):
    experiment = config.get("experiment", {})
    steps = experiment.get("steps", 0)
    if type(steps) is not int or not 1 <= steps <= MAX_STEPS:
        raise ValueError(f"experiment needs 1 to {MAX_STEPS:,} intervals")
    controller = browser_driver(selected(config))
    kind = controller.get("type", "schedule")
    if kind not in ("schedule", "rules", "graph", "mpc", "rl", "python") and not (kind == "http" and controller.get("url") in allowed):
        raise ValueError("controller must be a schedule, local rule, or approved EMS endpoint")

    def check(value):
        if isinstance(value, dict):
            if "file" in value and "column" in value:
                raise ValueError("import profiles into the workspace before running")
            for item in value.values():
                check(item)
        elif isinstance(value, list):
            for item in value:
                check(item)

    check(experiment)
    return config


class Jobs:
    def __init__(self, path, adapters):
        self.path = path
        self.adapters = adapters
        self.lock = Lock()
        self.pending = {}
        self.pool = ThreadPoolExecutor(max_workers=2)

    def launch(self, config, metadata=None):
        metadata = metadata or {}
        if not isinstance(metadata, dict) or set(metadata) - {"project", "revision", "label", "batch"}:
            raise ValueError("Invalid run metadata.")
        if any(not isinstance(value, str) or not value.strip() or len(value) > 160 for value in metadata.values()):
            raise ValueError("Run metadata must contain short text values.")
        with self.lock:
            if sum(not job["future"].done() for job in self.pending.values()) >= 8:
                raise ValueError("The simulation queue is full. Wait for a running experiment to finish.")
            while len(self.pending) >= 64:
                key = next(key for key, job in self.pending.items() if job["future"].done())
                del self.pending[key]
            token = uuid4().hex
            job = {"cancel": Event(), "state": "queued", "done": 0,
                   "total": config["experiment"]["steps"], "metadata": metadata}
            job["future"] = self.pool.submit(self.execute, config, metadata, job)
            self.pending[token] = job
        return token

    def execute(self, config, metadata, job):
        def progress(done, total, state):
            with self.lock:
                job.update(done=done, total=total, state=state)

        progress(0, job["total"], "running")
        result = run(config, FILES, archive=self.path, adapters=self.adapters,
                     progress=progress, cancelled=job["cancel"].is_set, metadata=metadata)
        with self.lock:
            job["done"] = result["interval_count"]
        return result["run"]

    def cancel(self, token):
        with self.lock:
            job = self.pending.get(token)
            if job is None:
                raise ValueError("Simulation job is unavailable.")
            if job["future"].done() or job["state"] == "finalizing":
                return False
            job["cancel"].set()
            return True

    def entries(self, project):
        with self.lock:
            entries = [(token, job["metadata"]) for token, job in self.pending.items()
                       if project is None or job["metadata"].get("project") == project]
        return [{"job": token, "workspace": metadata, **state} for token, metadata in entries
                if (state := self.status(token)) is not None]

    def status(self, token):
        with self.lock:
            job = self.pending.get(token)
            if job is None:
                return None
            future = job["future"]
            state = {"status": job["state"], "done": job["done"], "total": job["total"],
                     "cancellation_requested": job["cancel"].is_set()}
        if not future.done():
            return state
        try:
            return state | {"status": "finished", "run": future.result()}
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, OverflowError) as exc:
            return state | {"status": "error", "error": str(exc)}


class Workspace(BaseHTTPRequestHandler):
    allowed = ()
    runs = None
    jobs = None
    controller_images = None
    adapters = None

    def send_content(self, status, content, media):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(content)

    def json(self, status, value):
        self.send_content(status, json.dumps(value, allow_nan=False).encode(), "application/json")

    def do_GET(self):
        path = urlsplit(self.path).path
        assets = {"/": ("index.html", "text/html"), "/favicon.svg": ("favicon.svg", "image/svg+xml"), "/style.css": ("style.css", "text/css"),
                  "/app.js": ("app.js", "text/javascript"), "/model.js": ("model.js", "text/javascript"),
                  "/inspector.js": ("inspector.js", "text/javascript"),
                  "/controllers.js": ("controllers.js", "text/javascript"),
                  "/projects.js": ("projects.js", "text/javascript"),
                  "/advisor.js": ("advisor.js", "text/javascript"),
                  "/strategies.js": ("strategies.js", "text/javascript"),
                  "/timeseries.js": ("timeseries.js", "text/javascript"),
                  "/timeline.js": ("timeline.js", "text/javascript")}
        if path in assets:
            name, media = assets[path]
            self.send_content(200, (FILES / name).read_bytes(), media + "; charset=utf-8")
        elif path == "/api/runs":
            reports = sorted(self.runs.glob("*/report.json"), key=lambda file: file.stat().st_mtime, reverse=True)
            self.json(200, [file.parent.name for file in reports[:100]])
        elif path == "/api/history":
            project = parse_qs(urlsplit(self.path).query).get("project", [None])[0]
            items = []
            for file in sorted(self.runs.glob("*/report.json"), key=lambda entry: entry.stat().st_mtime, reverse=True):
                metadata = file.with_name("archive.json")
                entry = json.loads(metadata.read_text()) if metadata.is_file() else {"run": file.parent.name}
                if project is None or entry.get("workspace", {}).get("project") == project:
                    items.append(entry)
                if len(items) >= 100:
                    break
            self.json(200, items)
        elif match := fullmatch(r"/api/runs/([a-f0-9-]{36})/timeline", path):
            from engine.archive import read_window, settlement_at

            try:
                index = int(parse_qs(urlsplit(self.path).query)["index"][0])
                directory = self.runs / match[1]
                row = read_window(directory, index, 1)["rows"][0]
                self.json(200, {"row": row, "interval": index, **settlement_at(directory, index, row["start"])})
            except (ValueError, KeyError, IndexError, OSError) as exc:
                self.json(400, {"error": str(exc)})
        elif path == "/api/jobs":
            project = parse_qs(urlsplit(self.path).query).get("project", [None])[0]
            self.json(200, self.jobs.entries(project))
        elif match := fullmatch(r"/api/jobs/([a-f0-9]{32})", path):
            status = self.jobs.status(match[1])
            self.json(200 if status else 404, status or {"error": "Simulation job is unavailable."})
        elif match := fullmatch(r"/api/runs/([a-f0-9-]{36})/window", path):
            from engine.archive import read_window

            query = parse_qs(urlsplit(self.path).query)
            try:
                start, count = int(query["start"][0]), int(query["count"][0])
                self.json(200, read_window(self.runs / match[1], start, count))
            except (ValueError, KeyError, OSError) as exc:
                self.json(400, {"error": str(exc)})
        elif match := fullmatch(
            r"/api/runs/([a-f0-9-]{36})/(report\.json|intervals\.jsonl|settlement\.jsonl|experiment\.json|configuration\.json)", path
        ):
            target = self.runs / match[1] / match[2]
            if not (target.parent / "report.json").is_file() or not target.is_file():
                self.json(404, {"error": "Archived run is unavailable."})
                return
            with target.open("rb") as file:
                self.send_response(200)
                self.send_header("Content-Type", "application/json" if target.suffix == ".json" else "application/x-ndjson")
                self.send_header("Content-Length", str(target.stat().st_size))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if target.name != "report.json":
                    self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
                self.end_headers()
                copyfileobj(file, self.wfile)
        elif path == "/api/demo":
            self.json(200, demo())
        elif path == "/api/controller-lab":
            self.json(200, lab())
        elif path == "/api/reference":
            self.json(200, json.loads((EXAMPLE / "community.json").read_text()))
        elif path in ("/api/field/eigg", "/api/field/leaf"):
            from field.cases import packaged

            self.json(200, packaged(path.rsplit("/", 1)[-1])["config"])
        elif path == "/api/controller-images":
            self.json(200, list(self.controller_images))
        elif path == "/api/controller-endpoints":
            self.json(200, self.allowed)
        elif path == "/api/assistant/providers":
            from .advisor import options

            self.json(200, options())
        elif path == "/api/catalog":
            self.json(200, {
                name: {
                    "power": model.power,
                    "optional_parameters": list(model.optional_parameters),
                    "parameters": {param: default for param, (_, default) in model.parameters.items()},
                }
                for name, model in CATALOG.items()
            })
        else:
            self.send_error(404)

    def do_POST(self):
        try:
            if self.headers.get_content_type() != "application/json":
                raise ValueError("expected application/json")
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= MAX_BODY:
                raise ValueError("workspace request size is out of bounds")
            payload = json.loads(self.rfile.read(size))
            if self.path in ("/api/assistant/test", "/api/assistant/chat"):
                from .advisor import response

                self.json(200, response(payload, test=self.path.endswith("/test")))
                return
            if self.path == "/api/figure":
                from engine.figure import render

                media, figure = render(payload)
                self.send_content(200, figure, media)
                return
            if self.path == "/api/subsystem":
                name, definitions = payload["name"], payload["subsystems"]
                models = compile_installation({
                    "meters": {"probe": "owner"}, "subsystems": definitions,
                    "components": {"package": {"type": "subsystem", "subsystem": name, "meter": "probe"}},
                })
                self.json(200, {"power": any(device.power for _, device in models.models.values())})
                return
            if self.path == "/api/compare":
                self.json(200, compare(payload["reference"], payload["candidate"]))
                return
            if match := fullmatch(r"/api/jobs/([a-f0-9]{32})/cancel", self.path):
                self.json(200, {"cancelled": self.jobs.cancel(match[1])})
                return
            if self.path == "/api/jobs" and "config" in payload:
                config = browser_config(payload["config"], self.allowed)
                self.json(202, {"job": self.jobs.launch(config, payload.get("workspace"))})
                return
            config = browser_config(payload, self.allowed)
            match self.path:
                case "/api/inspect" | "/api/controller":
                    model = compile_installation(config["installation"])
                    if self.path == "/api/controller":
                        bind(model, selected(config), config["experiment"]["steps"], adapters=self.adapters)
                    result = model.manifest()
                case "/api/validate":
                    model, _ = validate(config, FILES, adapters=self.adapters)
                    result = model.manifest()
                case "/api/jobs":
                    self.json(202, {"job": self.jobs.launch(config)})
                    return
                case "/api/run":
                    result = run(config, FILES, archive=self.runs, adapters=self.adapters)
                    if result["status"] == "execution_error":
                        self.json(422, result | {"error": result["errors"][0]["error"]})
                        return
                case _:
                    self.send_error(404)
                    return
            self.json(200, result)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError,
                OverflowError, RecursionError) as exc:
            self.json(400, {"error": str(exc)})


def serve(host, port, allowed=(), runs=Path("out/workspace-runs"), container_images=()):
    from engine.isolation import adapter, images
    class Handler(Workspace):
        pass

    Handler.allowed = tuple(dict.fromkeys(allowed))
    Handler.runs = runs.resolve()
    Handler.runs.mkdir(mode=0o700, parents=True, exist_ok=True)
    Handler.controller_images = images(container_images)
    Handler.adapters = {"python": adapter(Handler.controller_images)}
    Handler.jobs = Jobs(Handler.runs, Handler.adapters)
    with ThreadingHTTPServer((host, port), Handler) as server:
        print(f"Workspace listening on {host}:{port}", flush=True)
        server.serve_forever()
