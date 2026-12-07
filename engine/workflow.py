import hashlib
import json
from uuid import uuid4

from .batch import collect
from .archive import RunArchive
from .compiler import compile_installation, fields
from .controller import bind
from .runtime import Simulation
from .registry import selected
from .scenario import compile_experiment


def digest(value):
    data = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def validate(config, path, catalog=None, *, contracts=None, adapters=None):
    fields(config, "installation experiment controller controllers", ("installation", "experiment"))
    model = compile_installation(config["installation"], catalog)
    experiment = compile_experiment(model, config["experiment"], path, contracts)
    bind(model, selected(config), len(experiment.gateway), adapters=adapters)
    return model, experiment


def run(config, path, catalog=None, *, contracts=None, adapters=None, archive=None, progress=None, cancelled=None, metadata=None):
    model, experiment = validate(config, path, catalog, contracts=contracts, adapters=adapters)
    controller = selected(config)
    run_id = str(uuid4())
    resolved = {
        "installation": config["installation"], "manifest": model.manifest(),
        "times": [time.isoformat() for time in experiment.times],
        "inputs": experiment.inputs, "gateway": experiment.gateway,
        "settlement": experiment.settlement, "tests": experiment.tests,
        "forecasts": config["experiment"].get("forecasts", {}),
        "controller_period": experiment.controller_period, "warmup": experiment.warmup,
        "recovery": experiment.recovery, "command_delay": experiment.command_delay,
    }
    if experiment.gateways or experiment.channels:
        resolved.update(gateways=experiment.gateways, channels=experiment.channels)
    record = {"run": run_id, "format": 1, "experiment": digest(resolved),
              "controller": controller, "configuration_sha256": digest(config), "resolved": resolved}
    simulation = Simulation(experiment, contracts, retain_rows=archive is None)
    if archive is not None and simulation.contract is not None:
        raise ValueError("archived settlement requires the built-in contract")
    journal = RunArchive(archive, run_id) if archive is not None else None
    try:
        outcome = execute(simulation, controller, run_id, adapters, journal, progress, cancelled)
        if journal:
            return journal.publish(record | outcome, resolved, config, metadata)
        return record | outcome
    finally:
        if journal:
            journal.close()


def execute(simulation, controller, run_id, adapters, journal, progress, cancelled):
    experiment = simulation.exp
    stage, errors, control = "start", [], None
    outcome = {}
    stopped = False
    total = len(experiment.gateway)
    try:
        if cancelled and cancelled():
            stopped = True
        else:
            control = bind(simulation.model, controller, total, run_id, adapters)
        stage = "step"
        for index in range(total):
            if stopped or (cancelled and cancelled()):
                stopped = True
                break
            row = simulation.advance(control)
            if journal:
                journal.rows.append(row)
            if progress and ((index + 1) % 16 == 0 or index + 1 == total):
                progress(index + 1, total, "running")
        stopped = stopped or bool(cancelled and cancelled())
        if not stopped:
            stage = "assessment"
            if progress:
                progress(total, total, "finalizing")
            outcome = simulation.result(journal=journal)
    except (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError) as exc:
        errors.append({"stage": stage, "interval": simulation.index, "error": str(exc)})
    state = "execution_error" if errors else ("cancelled" if stopped else "completed")
    if control is not None and hasattr(control, "finish"):
        try:
            # Protocol v1 uses execution_error when a run ends before completion.
            control.finish("completed" if state == "completed" else "execution_error", simulation.index)
        except (ValueError, OSError) as exc:
            errors.append({"stage": "end", "interval": simulation.index, "error": str(exc)})
            state = "execution_error"
    if state != "completed":
        outcome = {"rows": simulation.rows, "tests": {}, "settlement": None, "errors": errors}
    return outcome | {"status": state}



def compare(reference, candidate):
    if any(run.get("status", "completed") != "completed" for run in (reference, candidate)):
        raise ValueError("comparison requires two completed runs")
    if reference["experiment"] != candidate["experiment"]:
        raise ValueError("controller comparison requires equivalent resolved experiments")
    base, result = reference["settlement"], candidate["settlement"]
    return {
        "reference": reference["run"], "candidate": candidate["run"],
        "net_cost_change": result["net_cost"] - base["net_cost"] if base is not None else None,
        "adjusted_cost_change": result.get("adjusted_cost", result["net_cost"])
        - base.get("adjusted_cost", base["net_cost"]) if base is not None else None,
        "terminal_state_change": {
            name: value - reference["terminal_state"][name]
            for name, value in candidate.get("terminal_state", {}).items()
            if name in reference.get("terminal_state", {})
        },
        "tests": {
            name: {"reference": assessment["status"], "candidate": candidate["tests"][name]["status"]}
            for name, assessment in reference["tests"].items()
        },
    }


def suite(config, controllers, path, *, jobs=1):
    return collect(controllers, lambda controller: run(config | {"controller": controller}, path), jobs)
