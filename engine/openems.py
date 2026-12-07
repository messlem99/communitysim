"""Loopback simulator exposing the OpenEMS Edge single-channel REST contract."""

import base64
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import RLock
from urllib.parse import urlsplit

from .compiler import fields, ident
from .models import Battery, Port
from .runtime import Simulation
from .workflow import validate


class Gateway:
    def __init__(self, config, path, devices):
        if config.get("controller"):
            raise ValueError("the REST gateway obtains commands from its client")
        model, exp = validate(config, path)
        self.simulation = Simulation(exp)
        self.devices = {}
        self.commands = {}
        self.lock = RLock()
        for name, binding in devices.items():
            ident(name)
            fields(binding, "command power energy", ("command", "power", "energy"))
            endpoints = {}
            for key, access in (("command", "write"), ("power", "read"), ("energy", "read")):
                entry = model.exposed.get(binding[key])
                if entry is None or entry["access"] != access:
                    raise ValueError(f"{name}: {binding[key]} must expose {access} access")
                endpoints[key] = entry["source"]
            battery = endpoints["command"].rsplit(".", 1)[0]
            if endpoints != {"command": battery + ".request", "power": battery + ".power",
                             "energy": battery + ".energy"}:
                raise ValueError(f"{name}: channels must refer to the same battery")
            _, component = model.models[battery]
            if not isinstance(component, Battery):
                raise ValueError(f"{name}: expected a battery")
            self.devices[name] = binding | {"capacity": component.params["capacity"]}
        if not self.devices:
            raise ValueError("at least one ESS device is required")

    def frame(self):
        return self.simulation.frame()

    def read(self, name, channel):
        with self.lock:
            frame = self.frame()
            if not frame["gateway"]:
                raise ConnectionError("gateway unavailable")
            item = self.devices[name]
            if channel == "ActivePower":
                value = frame["measurements"][item["power"]]["value"]
                unit = "W"
                converted = round(-1000 * value) if value is not None else None
            elif channel == "Soc":
                value = frame["measurements"][item["energy"]]["value"]
                unit = "%"
                converted = round(100 * value / item["capacity"]) if value is not None else None
            else:
                raise KeyError(channel)
            return {"type": "INTEGER", "accessMode": "RO", "text": "", "unit": unit,
                    "value": converted}

    def write(self, name, channel, value):
        with self.lock:
            frame = self.frame()
            if not frame["gateway"]:
                raise ConnectionError("gateway unavailable")
            if channel != "SetActivePowerEquals":
                raise KeyError(channel)
            if type(value) is not int:
                raise ValueError("OpenEMS ESS setpoint must be integer watts")
            Port("W", -2**31, 2**31 - 1).check(value, channel)
            self.commands[self.devices[name]["command"]] = -value / 1000

    def step(self):
        with self.lock:
            row = self.simulation.step(self.commands)
            self.commands.clear()
            return row


def serve(config, path, devices, port, password_env=None):
    gateway = Gateway(config, path, devices)
    password = os.environ.get(password_env) if password_env else None
    if password_env and not password:
        raise ValueError(f"{password_env}: OpenEMS REST password is missing")

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, value=None):
            content = json.dumps(value, allow_nan=False).encode() if value is not None else b""
            self.send_response(status)
            if content:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            if content:
                self.wfile.write(content)

        def authorized(self):
            if password is None:
                return True
            try:
                scheme, encoded = self.headers.get("Authorization", "").split()
                _, supplied = base64.b64decode(encoded, validate=True).split(b":", 1)
                return scheme.lower() == "basic" and hmac.compare_digest(supplied, password.encode())
            except ValueError:
                return False

        def dispatch(self, write):
            if not self.authorized():
                self.reply(401, {"error": "authorization required"})
                return
            try:
                path = urlsplit(self.path).path
                if write and path == "/simulation/step":
                    self.reply(200, gateway.step())
                    return
                pieces = path.split("/")
                if len(pieces) != 5 or pieces[1:3] != ["rest", "channel"]:
                    raise KeyError(path)
                name, channel = pieces[3:]
                if write:
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 < size <= 1024 or self.headers.get_content_type() != "application/json":
                        raise ValueError("expected a JSON setpoint")
                    payload = json.loads(self.rfile.read(size))
                    fields(payload, "value", ("value",))
                    gateway.write(name, channel, payload["value"])
                    self.reply(200)
                else:
                    self.reply(200, gateway.read(name, channel))
            except ConnectionError as exc:
                self.reply(503, {"error": str(exc)})
            except KeyError:
                self.reply(404, {"error": "channel or route not found"})
            except ValueError as exc:
                self.reply(400, {"error": str(exc)})

        def do_GET(self):
            self.dispatch(False)

        def do_POST(self):
            self.dispatch(True)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"REST gateway listening on 127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
