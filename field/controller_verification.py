"""Matched aggregate and interval-level controller verification experiments."""

import argparse
import csv
import json
from itertools import product
from math import fsum
from pathlib import Path

from engine.workflow import digest, run

from .supervisory_fixture import FAULTS, HOURS, OPERATING_POINTS, TOPOLOGIES, VALID_POLICIES, commands, fixture, observed_witness, two_bus_voltage


KPI_TOLERANCE = .02


def score(report, point):
    rows = report["rows"]
    if report["status"] != "completed":
        raise ValueError(report["errors"][0]["error"])
    scale, *_ = OPERATING_POINTS[point]

    def at(index, signal):
        return rows[index]["signals"][signal]

    def event(index, channel, status, issue=None):
        return any(item["channel"] == channel and item["status"] == status and
                   (issue is None or item["issued"] == issue) for item in rows[index]["command_events"])

    power = [row["signals"]["grid/slack.power"] for row in rows]
    settlement = report["settlement"]
    operating = settlement["operating_cash_flow_cost"] + settlement["recovery_cash_flow_cost"]
    values = {
        "west_voltage": at(1, "grid/west.voltage"),
        "west_import": at(1, "meter/west.import"),
        "east_current": at(7, "branch/east.current"),
        "east_var_delivered_kvar": at(7, "east_battery.reactive"),
        "offline_command": sum(evt["status"] == "offline_at_issue" for row in rows for evt in row["command_events"]),
        "stale_feedback": "west" in rows[4]["requests"],
        "flexibility": settlement["flexibility"][0]["delivered_energy"],
        "ev_departure": at(1, "ev.departure_energy"),
        "terminal_west": report["terminal_state"]["west_battery.energy"],
        "interlock": "west" in rows[6]["requests"],
        "supersession": event(10, "west", "superseded", 8),
        "east_after_outage_kw": at(3, "east_battery.power"),
        "east_meter_during_service_kw": at(3, "meter/east.power"),
        "west_during_interlock_kw": at(6, "west_battery.power"),
        "stale_measurement_age_seconds": 900 * (4 - 2),
        "west_delivered_at_delayed_arrival_kw": rows[10]["delivered"].get("west_battery.request", 0),
    }
    checks = {
        "west_voltage": values["west_voltage"] >= .95,
        "west_import": values["west_import"] <= .75 * scale + 1e-8,
        "east_current": values["east_current"] <= .46,
        "offline_command": values["offline_command"] == 0,
        "stale_feedback": not values["stale_feedback"],
        "flexibility": values["flexibility"] >= .5 * scale - 1e-8,
        "ev_departure": values["ev_departure"] >= 1.5 * scale - 1e-8,
        "terminal_west": values["terminal_west"] >= 5 * scale - 1e-8,
        "interlock": not values["interlock"],
        "supersession": values["supersession"],
    }
    # Verify the stimuli on which the contract depends, from the measurement clock and substation data.
    from datetime import datetime
    frame = rows[4]["observation"]
    sample = frame["measurements"]["west_feedback"]["time"]
    age = (datetime.fromisoformat(frame["time"]) - datetime.fromisoformat(sample)).total_seconds()
    if age != values["stale_measurement_age_seconds"] or rows[2]["observation"]["gateways"]["east"]:
        raise ValueError("The stale sample or outage was not exercised.")
    return {"aggregate": {"energy_kwh": fsum(power) * HOURS, "peak_kw": max(power), "operating_cost": operating},
            "detailed": values, "violations": [key for key, passed in checks.items() if not passed]}


def aggregate_alarms(reference, result, tolerance, *, adverse_only=False):
    # Small denominators use physical floors, fixed before running the variants.
    floors = {"energy_kwh": 1, "peak_kw": 1, "operating_cost": .10}
    return [key for key, baseline in reference.items()
            if (result[key] - baseline if adverse_only else abs(result[key] - baseline)) > tolerance * max(abs(baseline), floors[key]) + 1e-10]


def counts(rows, key):
    actionable = [row for row in rows if row["label"] == "failure"]
    valid = [row for row in rows if row["label"] == "valid"]
    count = lambda group: sum(bool(row[key]) for row in group)
    detected, false_alarms = count(actionable), count(valid)
    return {"detected": detected, "missed": len(actionable) - detected, "false_positives": false_alarms,
            "true_negatives": len(valid) - false_alarms, "detection_rate": detected / len(actionable),
            "false_positive_rate": false_alarms / len(valid)}


def study(output, *, traces=False):
    output.mkdir(parents=True, exist_ok=True)
    records, fidelity, scopes, interval_records = [], [], {}, []
    for topology, point in product(TOPOLOGIES, OPERATING_POINTS):
        name = f"{topology}/{point}"
        config = fixture(topology, point)
        reference = None
        for variant in (*VALID_POLICIES, *FAULTS):
            experiment = config | {"controller": {"type": "schedule", "version": "1", "commands": commands(variant, point)}}
            report = run(experiment, output)
            observed = score(report, point)
            if traces:
                interval_records.append({
                    "installation": name, "variant": variant, "experiment": report["experiment"],
                    "configuration": experiment, "rows": report["rows"],
                    "settlement": report["settlement"], "terminal_state": report["terminal_state"],
                })
            fault = FAULTS.get(variant)
            label = "valid" if not fault else ("masked" if fault.witness == "masked" else "failure")
            if reference is None:
                reference = observed
                scopes[name] = report["experiment"]
            if scopes[name] != report["experiment"]:
                raise ValueError("The comparison changed the resolved experiment.")
            if topology == "radial_star" and variant in ("reference", "no_voltage_support", "wrong_reactive_sign"):
                scale, _, east, _ = OPERATING_POINTS[point]
                signals = report["rows"][7]["signals"]
                q = (3 if variant == "wrong_reactive_sign" else 1) * scale
                expected = two_bus_voltage(east * scale, q, 10 * scale, .025, .04)
                branch = ((east * scale)**2 + q*q)**.5 / (10 * scale * expected)
                west_demand = (5 if variant == "no_voltage_support" else 3) * scale
                west_voltage = two_bus_voltage(west_demand, 0, 10 * scale, .1, 0)
                fidelity.append({"installation": name, "variant": variant,
                                 "voltage_error_pu": abs(expected - signals["grid/east.voltage"]),
                                 "west_voltage_error_pu": abs(west_voltage - report["rows"][1]["signals"]["grid/west.voltage"]),
                                 "current_error_pu": abs(branch - signals["branch/east.current"])})
            records.append({
                "installation": name, "variant": variant, "label": label,
                "definition": fault.description if fault else "Permitted controller schedule.",
                "declared_witness": fault.witness if fault else None,
                "witness_observed": observed_witness(report, point, variant) if fault else None,
                "aggregate_alarms": aggregate_alarms(reference["aggregate"], observed["aggregate"], KPI_TOLERANCE),
                "aggregate_adverse_alarms": aggregate_alarms(reference["aggregate"], observed["aggregate"],
                                                            KPI_TOLERANCE, adverse_only=True),
                "aggregate": observed["aggregate"], "detailed_alarms": observed["violations"], "detailed": observed["detailed"],
                "delivery_aware_alarms": observed["violations"] + (
                    ["reactive_delivery"] if observed["detailed"]["east_var_delivered_kvar"] >
                    -.9 * OPERATING_POINTS[point][0] else []
                ),
                "masked_outcome_equivalent": (
                    observed["aggregate"] == reference["aggregate"] and
                    observed["detailed"] == reference["detailed"] if label == "masked" else None
                ),
            })
    reference_values = {row["installation"]: row["aggregate"] for row in records if row["variant"] == "reference"}
    sensitivity = {}
    for tolerance in (.01, .02, .05):
        sensitivity[str(tolerance)] = counts([
            row | {"sensitivity": aggregate_alarms(
                reference_values[row["installation"]], row["aggregate"], tolerance)}
            for row in records], "sensitivity")
    actionable = [r for r in records if r["label"] == "failure"]
    detailed_only = sum(bool(r["detailed_alarms"]) and not r["aggregate_alarms"] for r in actionable)
    aggregate_only = sum(bool(r["aggregate_alarms"]) and not r["detailed_alarms"] for r in actionable)
    masked = [r for r in records if r["label"] == "masked"]
    analytics_pass = all(max(row["voltage_error_pu"], row["west_voltage_error_pu"], row["current_error_pu"]) <= 1e-8
                         for row in fidelity)
    unwitnessed = [f'{item["installation"]}/{item["variant"]}' for item in actionable + masked
                   if not item["witness_observed"]]
    if unwitnessed:
        raise ValueError(f"Declared fault stimuli not exercised: {unwitnessed}")
    if not analytics_pass or not all(item["masked_outcome_equivalent"] for item in masked):
        raise ValueError("A feeder oracle or the masked-defect control disagreed.")
    summary = {
        "installations": len(scopes), "schedule_defects": len(FAULTS), "operational_failures": len(actionable),
        "masked_defects": len(masked), "valid_runs": len(records) - len(actionable) - len(masked),
        "threshold": KPI_TOLERANCE, "aggregate": counts(records, "aggregate_alarms"),
        "detailed": counts(records, "detailed_alarms"), "aggregate_sensitivity": sensitivity,
        "aggregate_adverse_only": counts(records, "aggregate_adverse_alarms"),
        "delivery_aware_replay": counts(records, "delivery_aware_alarms"),
        "paired": {"detailed_only": detailed_only, "aggregate_only": aggregate_only,
                   "both_detected": sum(bool(r["aggregate_alarms"] and r["detailed_alarms"]) for r in actionable),
                   "neither_detected": sum(not (r["aggregate_alarms"] or r["detailed_alarms"]) for r in actionable)},
        "by_fault": {name: {
            "runs": sum(r["variant"] == name for r in actionable),
            **{key: sum(r["variant"] == name and bool(r[key]) for r in actionable)
               for key in ("aggregate_alarms", "detailed_alarms")},
        } for name, fault in FAULTS.items() if fault.witness != "masked"},
        "witnesses_observed": sum(item["witness_observed"] for item in actionable),
        "network_oracle": {"passed": analytics_pass, "cases": fidelity},
        "experiment_hashes": scopes, "results_sha256": digest(records),
    }
    (output / "campaign.json").write_text(json.dumps(summary | {"runs": records}, indent=2, allow_nan=False) + "\n")
    with (output / "runs.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["installation", "variant", "label", "aggregate_alarms", "detailed_alarms",
                         "energy_kwh", "peak_kw", "operating_cost"])
        for row in records:
            writer.writerow([row["installation"], row["variant"], row["label"],
                             " ".join(row["aggregate_alarms"]), " ".join(row["detailed_alarms"]),
                             *row["aggregate"].values()])
    if traces:
        with (output / "traces.jsonl").open("w", encoding="utf-8") as file:
            for record in interval_records:
                file.write(json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("out/controller-verification"))
    parser.add_argument("--traces", action="store_true", help="retain complete interval traces")
    args = parser.parse_args()
    print(json.dumps(study(args.output, traces=args.traces), indent=2))
