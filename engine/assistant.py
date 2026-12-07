"""Draft scenario edits using an OpenAI-compatible provider."""

import json
import os
from urllib.parse import urlsplit

from .controller import post
from .workflow import validate


def draft(config, path, request, endpoint, model):
    installation, _ = validate(config, path)
    target = urlsplit(endpoint)
    if target.scheme != "https" or not target.hostname or target.username or target.password:
        raise ValueError("assistant endpoint must be HTTPS without embedded credentials")
    key = os.environ.get("AI_API_KEY")
    if not key:
        raise ValueError("AI_API_KEY is required for assistant access")
    manifest = installation.manifest()
    response = post(endpoint, {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "Return one JSON object with experiment changes only. Allowed keys are "
                "inputs, gateway, and tests. Inputs must use existing signal names and "
                "numeric constants or interval arrays. Use new IDs for tests. Tests use an existing output, "
                "a metric (min, max, sum, last), and numeric bounds. Use {} if the request "
                "cannot be expressed with the declared interface. Never select files."
            )},
            {"role": "user", "content": json.dumps({
                "request": request, "inputs": manifest["inputs"], "outputs": manifest["outputs"],
                "steps": config["experiment"]["steps"], "seconds": config["experiment"]["seconds"],
            })},
        ],
    }, {"Authorization": f"Bearer {key}"})
    patch = json.loads(response["choices"][0]["message"]["content"])
    if not isinstance(patch, dict) or patch.keys() - {"inputs", "gateway", "tests"}:
        raise ValueError("provider returned unsupported experiment changes")
    for value in [*patch.get("inputs", {}).values(), patch.get("gateway", 1)]:
        if isinstance(value, dict):
            raise ValueError("assistant drafts cannot select data files")
    experiment = config["experiment"]
    new_tests = patch.get("tests", {})
    if not isinstance(new_tests, dict) or new_tests.keys() & experiment.get("tests", {}).keys():
        raise ValueError("assistant may add assessments but cannot replace existing criteria")
    for test in new_tests.values():
        if isinstance(test, dict) and isinstance(test.get("expected"), dict):
            raise ValueError("assistant drafts cannot select assessment files")
    merged = experiment | patch
    for name in ("inputs", "tests"):
        if name in patch:
            merged[name] = experiment.get(name, {}) | patch[name]
    result = config | {"experiment": merged}
    validate(result, path)
    return result
