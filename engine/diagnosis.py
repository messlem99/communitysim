"""Extract recorded evidence for unsuccessful assessments and executions."""

from math import isclose


def diagnose(run, limit=20):
    rows = run["rows"]
    checks = [
        {"assessment": name, **result}
        for name, result in run["tests"].items()
        if result["status"] in ("failed", "inconclusive")
    ]
    events = []
    for row in rows:
        for name, reading in row["observation"]["measurements"].items():
            if reading["quality"] != "available" and len(events) < limit:
                events.append({"kind": "telemetry_unavailable", "time": row["start"], "signal": name})
        for name, target in row["signals"].items():
            if not name.endswith(".target"):
                continue
            actual_name = name.removesuffix(".target") + ".power"
            if actual_name not in row["signals"]:
                continue
            actual = row["signals"][actual_name]
            if not isclose(target, actual, rel_tol=1e-9, abs_tol=1e-9) and len(events) < limit:
                events.append({"kind": "target_differs_from_delivery", "time": row["start"],
                               "signal": actual_name, "target": target, "actual": actual})
        if len(events) >= limit:
            break
    return {"run": run["run"], "status": run.get("status", "completed"),
            "intervals": len(rows), "assessments": checks, "errors": run.get("errors", []),
            "events": events}
