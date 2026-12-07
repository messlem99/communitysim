"""Run project-supplied Python in an administrator-selected, offline container."""

import ast
import base64
import binascii
import json
import os
import selectors
import subprocess
from collections.abc import Mapping
from time import monotonic
from uuid import uuid4

from .compiler import fields, ident
from .models import Port


MAX_ARTIFACT = 12 * 1024 * 1024
MAX_REPLY = 256 * 1024
DEFAULT_IMAGES = {"python": "python:3.12-slim"}

# The host executes only this fixed bridge. Project code and artifacts arrive on stdin.
BRIDGE = '''
import base64, json, os, sys
wire = sys.stdout
sys.stdout = sys.stderr = open(os.devnull, "w")
def send(reply):
    wire.write(json.dumps(reply, allow_nan=False, separators=(",", ":")) + "\\n")
    wire.flush()
try:
    spec = json.loads(sys.stdin.readline())
    scope = {"parameters": spec["parameters"], "artifact": base64.b64decode(spec["artifact"])}
    exec(compile(spec["code"], "controller.py", "exec"), scope)
    control = scope["control"]
    if not callable(control):
        raise TypeError("control(observation) must be callable")
    send({"ready": True})
    for line in sys.stdin:
        frame = json.loads(line)
        scope["frame"] = frame
        scope["forecast"] = frame["forecasts"]
        scope["debug"] = {}
        values = {name: sample["value"] for name, sample in frame["measurements"].items()}
        send({"commands": control(values), "debug": scope["debug"]})
except Exception as error:
    send({"error": (type(error).__name__ + ": " + str(error))[:600]})
'''


class Worker:
    def __init__(self, image):
        self.name = "community-control-" + uuid4().hex
        self.process = subprocess.Popen([
            "docker", "run", "--rm", "--interactive", "--pull=never", "--name", self.name,
            "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=64", "--memory=512m", "--memory-swap=512m", "--cpus=1",
            "--user=65534:65534", "--tmpfs=/tmp:rw,noexec,nosuid,size=32m",
            "--entrypoint=python", image, "-I", "-u", "-c", BRIDGE,
        ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.wire = bytearray()

    def exchange(self, value, timeout):
        data = (json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n").encode()
        cursor = 0
        deadline = monotonic() + timeout
        source, sink = self.process.stdout, self.process.stdin
        os.set_blocking(source.fileno(), False)
        os.set_blocking(sink.fileno(), False)
        with selectors.DefaultSelector() as selector:
            selector.register(source, selectors.EVENT_READ)
            selector.register(sink, selectors.EVENT_WRITE)
            while b"\n" not in self.wire or cursor < len(data):
                events = selector.select(max(0, deadline - monotonic()))
                if not events or monotonic() >= deadline:
                    raise ValueError("isolated Python controller exceeded its deadline")
                for event, _ in events:
                    if event.fileobj is sink:
                        cursor += os.write(sink.fileno(), data[cursor:cursor + 65536])
                        if cursor == len(data):
                            selector.unregister(sink)
                    else:
                        chunk = os.read(source.fileno(), 65536)
                        if not chunk:
                            raise ValueError("isolated Python stopped. Check the installed controller image.")
                        self.wire.extend(chunk)
                        if len(self.wire) > MAX_REPLY:
                            raise ValueError("isolated Python reply exceeded the size limit")
        line, _, self.wire = self.wire.partition(b"\n")
        reply = json.loads(line)
        if not isinstance(reply, dict):
            raise ValueError("invalid isolated Python reply")
        if "error" in reply:
            raise ValueError(str(reply["error"])[:600])
        return reply

    def close(self):
        try:
            self.process.stdin.close()
            self.process.wait(timeout=1)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()
            subprocess.run(["docker", "rm", "-f", self.name], timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def images(configured=()):
    result = DEFAULT_IMAGES.copy()
    for entry in configured:
        alias, separator, image = entry.partition("=")
        if not separator or not image:
            raise ValueError("Controller images use alias=image.")
        ident(alias)
        if image.startswith("-") or any(c.isspace() for c in image):
            raise ValueError("Invalid container image.")
        result[alias] = image
    return result


def adapter(allowed):
    def bind(manifest, config, steps, run_id):
        fields(config, "type version code image parameters artifact timeout", ("version", "code"))
        image = allowed.get(config.get("image", "python"))
        if image is None:
            raise ValueError("Select an installed controller image.")
        if not isinstance(config["version"], str) or not config["version"].strip():
            raise ValueError("A controller version is required.")
        code = config["code"]
        if not isinstance(code, str) or not 1 <= len(code) <= 64 * 1024:
            raise ValueError("Controller source must be UTF-8 Python text of at most 64 KiB.")
        try:
            parsed = ast.parse(code)
        except SyntaxError as exc:
            raise ValueError(f"Python line {exc.lineno}: {exc.msg}") from exc
        if not any(isinstance(node, ast.FunctionDef) and node.name == "control" for node in parsed.body):
            raise ValueError("Define control(observation).")
        params = config.get("parameters", {})
        if not isinstance(params, dict) or len(json.dumps(params, allow_nan=False)) > 64 * 1024:
            raise ValueError("Parameters must be a JSON object of at most 64 KiB.")
        artifact = config.get("artifact", "")
        if not isinstance(artifact, str) or len(artifact) > MAX_ARTIFACT * 4 // 3:
            raise ValueError("Controller artifact exceeds 12 MiB.")
        try:
            base64.b64decode(artifact, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Controller artifact must be base64.") from exc
        timeout = Port("s", .1, 120).check(config.get("timeout", 3), "controller timeout")
        if run_id is None:
            return None
        try:
            worker = Worker(image)
        except FileNotFoundError as exc:
            raise ValueError("The isolated controller requires Docker.") from exc
        try:
            reply = worker.exchange({"code": code, "parameters": params, "artifact": artifact}, max(15, timeout))
            if reply != {"ready": True}:
                raise ValueError("isolated Python initialization failed")
        except Exception:
            worker.close()
            raise

        def control(frame):
            reply = worker.exchange(frame, timeout)
            debug = reply.get("debug", {})
            if not isinstance(debug, Mapping) or len(debug) > 128:
                raise ValueError("Controller debug needs at most 128 named scalar values.")
            for key, value in debug.items():
                ident(key)
                if value is not None:
                    Port("debug").check(value, key)
            control.debug = debug
            commands = reply.get("commands")
            if not isinstance(commands, dict):
                raise ValueError("control(observation) must return a command object.")
            return commands

        control.finish = lambda *_: worker.close()
        return control

    return bind
