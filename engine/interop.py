"""Local MCP transport for inspecting, running, and comparing inline experiments."""

import json
import sys
from pathlib import Path

from .compiler import compile_installation
from .diagnosis import diagnose
from .workflow import compare, run, validate


TOOLS = {
    "inspect": ("Inspect an inline experiment's compiled interface", ("config",)),
    "validate": ("Validate an inline experiment", ("config",)),
    "simulate": ("Run an inline experiment with a scheduled controller", ("config",)),
    "counterfactual": ("Compare two controllers on identical resolved experiment data",
                       ("config", "reference", "candidate")),
    "diagnose": ("Extract recorded evidence from a run report", ("report",)),
}


def inline(config):
    # Inline operations cannot read profile paths or contact a controller.
    from ui.server import browser_config

    return browser_config(config)


def tool(name, args):
    if name not in TOOLS:
        raise ValueError("unknown tool")
    if set(args) != set(TOOLS[name][1]):
        raise ValueError("incorrect tool arguments")
    if name == "diagnose":
        return diagnose(args["report"])
    config = inline(args["config"])
    if name == "inspect":
        return compile_installation(config["installation"]).manifest()
    if name == "validate":
        model, exp = validate(config, Path("."))
        return {"interface": model.manifest(), "intervals": len(exp.gateway)}
    if name == "simulate":
        return run(config, Path("."))
    reference = run(inline(config | {"controller": args["reference"]}), Path("."))
    candidate = run(inline(config | {"controller": args["candidate"]}), Path("."))
    return {"comparison": compare(reference, candidate), "reference": reference, "candidate": candidate}


def describe():
    return [
        {"name": name, "description": purpose, "inputSchema": {
            "type": "object", "properties": {arg: {"type": "object"} for arg in arguments},
            "required": arguments, "additionalProperties": False,
        }}
        for name, (purpose, arguments) in TOOLS.items()
    ]


def dispatch(message):
    method = message["method"]
    params = message.get("params", {})
    if not isinstance(params, dict):
        raise TypeError("params must be an object")
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in {"2024-11-05", "2025-03-26"} else "2025-03-26"
        return {"protocolVersion": version, "capabilities": {"tools": {}},
                "serverInfo": {"name": "energy-engineering", "version": "1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": describe()}
    if method == "tools/call":
        try:
            result = tool(params["name"], params.get("arguments", {}))
            return {"content": [{"type": "text", "text": json.dumps(result, allow_nan=False)}]}
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, OverflowError) as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    raise LookupError(method)


def serve():
    for line in sys.stdin:
        request_id = None
        try:
            message = json.loads(line)
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
                raise TypeError("invalid request")
            if "id" not in message:
                continue
            request_id = message["id"]
            body = {"result": dispatch(message)}
        except json.JSONDecodeError:
            body = {"error": {"code": -32700, "message": "Parse error"}}
        except TypeError:
            body = {"error": {"code": -32600, "message": "Invalid request"}}
        except LookupError:
            body = {"error": {"code": -32601, "message": "Method not found"}}
        print(json.dumps({"jsonrpc": "2.0", "id": request_id} | body), flush=True)
