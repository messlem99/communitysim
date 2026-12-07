import json
import os
from re import fullmatch
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .compiler import fields
from .models import Port
from .registry import bind_registered, rules


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post(url, payload, headers=None, timeout=30):
    request = Request(url, data=json.dumps(payload, allow_nan=False).encode(),
                      headers={"Content-Type": "application/json"} | (headers or {}))
    with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
        return json.load(response)


def bind(model, config, steps, run_id=None, adapters=None):
    kind = config.get("type", "schedule")
    if kind == "registered":
        return bind_registered(bind, model, config, steps, run_id, adapters)
    if kind == "rules":
        return rules(model, config, run_id)
    if kind in ("graph", "rl", "mpc"):
        from .control_design import graph, mpc, policy
        return {"graph": graph, "mpc": mpc, "rl": policy}[kind](model, config, run_id)
    if kind == "schedule":
        fields(config, "type commands version")
        plan = config.get("commands", {})
        for name, value in plan.items():
            entry = model.exposed.get(name)
            if entry is None or entry["access"] != "write":
                raise ValueError(f"{name}: no writable EMS signal")
            if isinstance(value, list) and len(value) != steps:
                raise ValueError(f"{name}: command schedule must have {steps} entries")
            for item in value if isinstance(value, list) else [value]:
                if item is not None:
                    model.inputs[entry["source"]].check(item, name)

        def controller(frame):
            commands = {
                name: value[frame["index"]] if isinstance(value, list) else value
                for name, value in plan.items()
            }
            return {name: value for name, value in commands.items() if value is not None}

        return controller
    if kind == "http":
        fields(config, "type url version protocol timeout auth_env transport transport_gateway", ("url", "version"))
        url = urlsplit(config["url"])
        if url.scheme not in ("https", "http") or not url.hostname or url.username or url.password:
            raise ValueError("EMS URL must be HTTP(S) without embedded credentials")
        if url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("unencrypted EMS HTTP is restricted to loopback")
        if not isinstance(config["version"], str) or not config["version"].strip():
            raise ValueError("EMS version is required")
        protocol = config.get("protocol", "legacy")
        if protocol not in ("legacy", "1"):
            raise ValueError("unsupported EMS protocol")
        timeout = Port("seconds", 0.01, 300).check(config.get("timeout", 30), "EMS timeout")
        transport = config.get("transport", "always")
        if transport not in ("always", "gateway"):
            raise ValueError("EMS transport must be always or gateway")
        route = config.get("transport_gateway", "default")
        if not isinstance(route, str) or route not in model.gateways or (route != "default" and transport != "gateway"):
            raise ValueError("EMS transport gateway must name a configured gateway for gated transport")
        binding = config.get("auth_env")
        if binding is not None and (url.scheme != "https" or not isinstance(binding, str)
                                    or not fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", binding)):
            raise ValueError("EMS bearer authentication requires HTTPS and an environment variable name")
        if run_id is None:
            return None
        manifest = model.manifest()
        token = os.environ.get(binding) if binding else None
        if binding and not token:
            raise ValueError(f"{binding}: EMS authentication credential is missing")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        envelope = {"run": run_id}
        if protocol == "1":
            envelope["protocol"] = protocol

        def send(event, payload):
            return post(config["url"], envelope | {"event": event} | payload, headers, timeout)

        init = {"ems": manifest["ems"], "gateway": manifest["gateway"],
                "forecasts": manifest["forecasts"], "steps": steps}
        if len(manifest["gateways"]) > 1:
            init["gateways"] = manifest["gateways"]
        ready = send("start", init)
        if protocol == "1" and ready != {"ready": True}:
            raise ValueError("EMS start acknowledgment must be {ready: true}")

        def controller(frame):
            route_online = frame["gateway"] if route == "default" else frame["gateways"][route]
            if transport == "gateway" and not route_online:
                return {}
            reply = send("step", frame)
            fields(reply, "commands", ("commands",))
            return reply["commands"]

        if protocol == "1":
            controller.finish = lambda status, intervals: send(
                "end", {"status": status, "completed_intervals": intervals}
            )

        return controller
    if kind == "python" and kind not in (adapters or {}):
        from .isolation import DEFAULT_IMAGES, adapter
        return adapter(DEFAULT_IMAGES)(model.manifest(), config, steps, run_id)
    if kind in (adapters or {}):
        return adapters[kind](model.manifest(), config, steps, run_id)
    raise ValueError(f"unknown controller type {kind!r}")
