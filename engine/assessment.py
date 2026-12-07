from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta
from math import fsum, hypot

from .compiler import fields
from .models import FLAG, Port


def validate_tests(tests, model, steps, settlement):
    ports = model.outputs | {"gateway": FLAG}
    ports.update({f"gateway/{name}": FLAG for name in model.gateways})
    ports.update({
        "ems/" + name: model.outputs[entry["source"]]
        for name, entry in model.exposed.items() if entry["access"] == "read"
    })
    ports.update({
        "quality/" + name: FLAG
        for name, entry in model.exposed.items() if entry["access"] == "read"
    })
    for name, test in tests.items():
        fields(test, "signal metric min max trigger tolerance window required response expected statistic time_unit",
               ("metric",))
        window = test.get("window", [0, steps])
        if (not isinstance(window, list) or len(window) != 2 or
                any(type(index) is not int for index in window) or
                not 0 <= window[0] < window[1] <= steps):
            raise ValueError(f"{name}: window must be a nonempty interval index range")
        if type(test.get("required", False)) is not bool:
            raise ValueError(f"{name}: required must be boolean")
        metric = test["metric"]
        trigger = test.get("trigger")
        if "trigger" in test and ports.get(trigger) != FLAG:
            raise ValueError(f"{name}: trigger must be a binary signal")
        if metric == "trace":
            if (test.get("signal") not in ports or "expected" not in test or
                    test.get("statistic", "absolute_max") not in ("absolute_max", "mae", "rmse") or
                    "max" not in test or test.keys() & {"min", "trigger", "response"}):
                raise ValueError(f"{name}: trace assessments need a signal, expected trace, and error bound")
            Port("bound", 0).check(test["max"], name)
        elif test.keys() & {"expected", "statistic"}:
            raise ValueError(f"{name}: expected and statistic are only available for trace assessments")
        if metric == "response":
            if ports.get(test.get("response")) != FLAG or trigger is None:
                raise ValueError(f"{name}: response assessments need two binary signals")
            unit = test.get("time_unit", "intervals")
            if test.keys() & {"signal", "min", "tolerance"} or unit not in ("intervals", "seconds"):
                raise ValueError(f"{name}: unsupported response fields or time unit")
            Port(unit, 0).check(test.get("max"), name)
            if unit == "intervals" and type(test["max"]) is not int:
                raise ValueError(f"{name}: interval deadline must be an integer")
            continue
        if test.keys() & {"response", "time_unit"}:
            raise ValueError(f"{name}: response is only available for response assessments")
        if metric == "settlement":
            if (settlement is None or test.get("signal") not in
                    {"net_cost", "community_credit", "flexibility_credit", "adjusted_cost",
                     "operating_cash_flow_cost", "recovery_cash_flow_cost"}):
                raise ValueError(f"{name}: settlement assessment needs an available total")
            if "trigger" in test or "window" in test:
                raise ValueError(f"{name}: settlement assessments cover the whole experiment")
        elif metric not in ("min", "max", "sum", "last", "trace") or test.get("signal") not in ports:
            raise ValueError(f"{name}: unknown signal or unsupported assessment metric")
        if not {"min", "max"} & test.keys():
            raise ValueError(f"{name}: expected at least one bound")
        low = Port("bound").check(test["min"], name) if "min" in test else -float("inf")
        high = Port("bound").check(test["max"], name) if "max" in test else float("inf")
        Port("tolerance", 0).check(test.get("tolerance", 0), name)
        if low > high:
            raise ValueError(f"{name}: assessment bounds are reversed")


def sample(row, name):
    if name == "gateway":
        return int(row["gateway"])
    if name.startswith("gateway/"):
        return int(row["observation"].get("gateways", {"default": row["gateway"]})[name.split("/", 1)[1]])
    if name.startswith("quality/"):
        return int(row["observation"]["measurements"][name[8:]]["quality"] == "available")
    if name.startswith("ems/"):
        return row["observation"]["measurements"][name[4:]]["value"]
    return row["signals"][name]


def absent(test):
    status = "inconclusive" if test.get("required") else "not_applicable"
    return {"status": status, "samples": 0, "reason": "trigger did not occur"}


def rising(rows, name):
    previous = 0
    events, unknown = [], []
    for index, row in enumerate(rows):
        value = sample(row, name)
        if value == 1 and previous == 0:
            events.append(index)
        elif value is None or (value == 1 and previous is None):
            unknown.append(index)
        previous = value
    return events, unknown


def in_range(indices, start, end):
    return bisect_left(indices, start) < bisect_left(indices, end)


def response(rows, test, signal_time):
    start, end = test.get("window", [0, len(rows)])
    triggers, missing = rising(rows, test["trigger"])
    observed, uncertain = rising(rows, test["response"])
    events = []
    matched = 0
    seconds = test.get("time_unit") == "seconds"
    trigger_clock = signal_time(test["trigger"]) if signal_time else "start"
    reply_clock = signal_time(test["response"]) if signal_time else "start"
    response_times = [datetime.fromisoformat(row[reply_clock]) for row in rows] if seconds else []
    for index in triggers:
        if not start <= index < end:
            continue
        evidence = {"trigger": rows[index][trigger_clock], "trigger_index": index}
        if seconds:
            moment = datetime.fromisoformat(evidence["trigger"])
            deadline = moment + timedelta(seconds=test["max"])
            first = bisect_left(response_times, moment)
            last = bisect_right(response_times, deadline)
            complete = response_times[-1] >= deadline
            evidence["deadline"] = deadline.isoformat()
        else:
            first, last = index, index + test["max"] + 1
            complete = last <= len(rows)
            evidence["deadline_index"] = last - 1
        matched = bisect_left(observed, first, lo=matched)
        if matched < len(observed) and observed[matched] < last:
            reply = observed[matched]
            delay = ((response_times[reply] - moment).total_seconds() if seconds else reply - index)
            events.append(evidence | {"status": "passed",
                                      ("seconds" if seconds else "intervals"): delay,
                                      "response": rows[reply][reply_clock]})
            matched += 1
        elif not complete or in_range(uncertain, first, last):
            events.append(evidence | {"status": "inconclusive"})
        else:
            events.append(evidence | {"status": "failed"})
    uncertain_trigger = in_range(missing, start, end)
    if not events and not uncertain_trigger:
        return absent(test)
    status = "passed"
    if uncertain_trigger or any(event["status"] == "inconclusive" for event in events):
        status = "inconclusive"
    if any(event["status"] == "failed" for event in events):
        status = "failed"
    return {"status": status, "samples": len(events),
            "evidence": events, "trigger_samples_missing": uncertain_trigger}


def bounded(value, test, count, evidence):
    tol = test.get("tolerance", 0)
    passed = test.get("min", -float("inf")) - tol <= value <= test.get("max", float("inf")) + tol
    return {"status": "passed" if passed else "failed",
            "value": value, "samples": count, "evidence": evidence}


def trace(rows, test, signal_time=None):
    start, end = test.get("window", [0, len(rows)])
    target = test["expected"]
    signal = test["signal"]
    pairs, missing = [], []
    for index in range(start, end):
        actual = sample(rows[index], signal)
        if actual is None:
            missing.append(rows[index]["start"])
        else:
            pairs.append((abs(actual - target[index]), index, actual))
    if missing:
        return {"status": "inconclusive", "samples": len(pairs),
                "missing_samples": len(missing), "first_missing": missing[0]}
    highest, worst, actual = max(pairs, key=lambda pair: pair[0])
    errors = [error for error, _, _ in pairs]
    metric = test.get("statistic", "absolute_max")
    value = highest
    if metric == "mae":
        value = fsum(error / len(errors) for error in errors)
    elif metric == "rmse":
        value = hypot(*errors) / len(errors) ** 0.5
    row = rows[worst]
    clock = signal_time(signal) if signal_time else "start"
    observed_at = (row["observation"]["measurements"][signal[4:]]["time"]
                   if signal.startswith("ems/") else row[clock])
    return bounded(value, test, len(pairs), {
        "statistic": metric, "worst_sample": row["start"], "observed_at": observed_at,
        "expected": target[worst], "actual": actual, "absolute_error": highest,
    })


def assess(rows, tests, settlement=None, signal_time=None):
    results = {}
    for name, test in tests.items():
        metric = test["metric"]
        if metric == "response":
            results[name] = response(rows, test, signal_time)
            continue
        if metric == "trace":
            results[name] = trace(rows, test, signal_time)
            continue
        if metric == "settlement":
            results[name] = bounded(settlement[test["signal"]], test, 1,
                                    {"total": test["signal"]})
            continue
        trigger = test.get("trigger")
        start, end = test.get("window", [0, len(rows)])
        selected, missing = [], []
        for index in range(start, end):
            row = rows[index]
            active = sample(row, trigger) if trigger is not None else 1
            if active == 0:
                continue
            value = sample(row, test["signal"])
            if active is None or value is None:
                missing.append(row["start"])
            else:
                selected.append((value, row["start"]))
        if missing:
            results[name] = {"status": "inconclusive", "samples": len(selected),
                             "missing_samples": len(missing), "first_missing": missing[0]}
        elif not selected:
            results[name] = absent(test)
        elif metric == "sum":
            results[name] = bounded(fsum(value for value, _ in selected), test, len(selected),
                                    {"first": selected[0][1], "last": selected[-1][1]})
        else:
            operation = {"min": min, "max": max}.get(metric)
            value, time = operation(selected, key=lambda pair: pair[0]) if operation else selected[-1]
            results[name] = bounded(value, test, len(selected), {"time": time})
    return results
