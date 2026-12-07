import json

from .batch import collect
from .compiler import fields
from .models import Port
from .workflow import compare, run


def release(config, path, *, jobs=1):
    fields(config, "cases", ("cases",))
    definitions = config["cases"]
    if not isinstance(definitions, dict) or not definitions:
        raise ValueError("release plan needs named cases")
    def evaluate_case(case):
        try:
            return evaluate(case, path)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError,
                OSError, OverflowError) as exc:
            return {"status": "execution_error", "error": str(exc)}

    results = collect(definitions, evaluate_case, jobs)
    outcomes = {status: sum(item["status"] == status for item in results.values())
                for status in ("passed", "failed", "inconclusive", "execution_error")}
    for status in ("execution_error", "failed", "inconclusive"):
        if outcomes[status]:
            break
    else:
        status = "passed"
    return {"format": 1, "status": status, "counts": outcomes, "cases": results}


def evaluate(case, path):
    fields(case, "experiment candidate reference max_cost_change cost_basis", ("experiment", "candidate"))
    filename = path / case["experiment"]
    with filename.open(encoding="utf-8") as file:
        config = json.load(file)
    required = config["experiment"].get("tests", {})
    if not required and "max_cost_change" not in case:
        raise ValueError("release case needs at least one assessment or cost bound")
    bound = case.get("max_cost_change")
    if "max_cost_change" in case:
        Port("currency").check(bound, "max_cost_change")
        if "reference" not in case or config["experiment"].get("settlement") is None:
            raise ValueError("cost comparison requires a reference and settlement")
    basis = case.get("cost_basis", "cash_flow")
    if basis not in ("cash_flow", "adjusted") or ("cost_basis" in case and bound is None):
        raise ValueError("cost_basis requires a cost bound and must be cash_flow or adjusted")
    reference = run(config | {"controller": case["reference"]}, filename.parent) if "reference" in case else None
    candidate = run(config | {"controller": case["candidate"]}, filename.parent)
    if any(record is not None and record["status"] == "execution_error"
           for record in (reference, candidate)):
        return {"status": "execution_error", "candidate": candidate, "reference": reference}
    comparison = compare(reference, candidate) if reference is not None else None
    statuses = {test["status"] for test in candidate["tests"].values()}
    regression = None
    if bound is not None:
        delta = comparison["adjusted_cost_change" if basis == "adjusted" else "net_cost_change"]
        outcome = "passed" if delta <= bound else "failed"
        regression = {"status": outcome, "max": bound, "value": delta, "basis": basis}
        statuses.add(outcome)
    status = "passed"
    if "inconclusive" in statuses or statuses == {"not_applicable"}:
        status = "inconclusive"
    if "failed" in statuses:
        status = "failed"
    return {"status": status, "candidate": candidate, "reference": reference,
            "comparison": comparison, "cost_assessment": regression}
