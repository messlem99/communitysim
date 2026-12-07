"""Compare balanced radial sweeps with pandapower Newton–Raphson solutions."""

import argparse
import json
from collections import defaultdict
from math import sqrt
from pathlib import Path
from time import perf_counter

from .scale import peak_rss_mib

from engine.network import compile_feeder


def compare_feeder(case="case33bw", cache=Path("out/feeder/sources")):
    import pandapower as pp
    from pandapower.networks import case33bw

    if case == "case33bw":
        net, source = case33bw(), None
    else:
        from .matpower import reference

        net, source = reference(pp, case, cache)
    root = int(net.ext_grid.bus.iloc[0])
    base = float(net.sn_mva) * 1000
    voltage = float(net.bus.vn_kv.iloc[0])
    impedance_base = voltage**2 / float(net.sn_mva)
    active = net.line.loc[net.line.in_service]
    if active.c_nf_per_km.any() or active.g_us_per_km.any() or not (net.bus.vn_kv == voltage).all():
        raise ValueError("reference case must use a common voltage base and series-only branches")
    adjacent = defaultdict(list)
    for line in active.itertuples():
        scale = line.length_km / line.parallel / impedance_base
        r, x = line.r_ohm_per_km * scale, line.x_ohm_per_km * scale
        adjacent[line.from_bus].append((line.to_bus, r, x, line.Index))
        adjacent[line.to_bus].append((line.from_bus, r, x, line.Index))
    names = {bus: "slack" if bus == root else f"b{bus}" for bus in net.bus.index}
    queue, seen, branches, line_ids = [root], {root}, {}, {}
    for parent in queue:
        for bus, r, x, line_id in adjacent[parent]:
            if bus in seen:
                continue
            seen.add(bus)
            queue.append(bus)
            branches[names[bus]] = {"parent": names[parent], "resistance": r, "reactance": x}
            line_ids[names[bus]] = line_id
    if len(seen) != len(net.bus) or len(active) != len(branches):
        raise ValueError("reference network must be a connected radial feeder")
    loads = net.load.loc[net.load.in_service].groupby("bus")[["p_mw", "q_mvar"]].sum()
    points = {}
    power = {}
    for bus, value in loads.iterrows():
        if value.p_mw == 0:
            raise ValueError("comparison requires nonzero active power at each load")
        key = f"m{bus}"
        points[key] = {"bus": names[bus], "reactive_ratio": float(value.q_mvar / value.p_mw)}
        power[key] = float(value.p_mw) * 1000
    reference_slack = float(net.ext_grid.vm_pu.iloc[0])
    reference_loads = net.load[["p_mw", "q_mvar"]].copy()
    remote = set(queue[-12:])
    scenarios = [
        ("half_load", .5, reference_slack, {}),
        ("nominal_load", 1, reference_slack, {}),
        ("high_load", 1.3, reference_slack, {}),
        ("raised_slack", 1, 1.04, {}),
        ("lowered_slack", .8, .97, {}),
        ("remote_export", 1, reference_slack, dict.fromkeys(remote, -1.5)),
        ("net_export", -.75, reference_slack, {}),
    ]
    reports = []
    for label, scale, slack, overrides in scenarios:
        net.ext_grid["vm_pu"] = slack
        multipliers = net.load.bus.map(lambda bus: overrides.get(bus, scale))
        net.load[["p_mw", "q_mvar"]] = reference_loads.mul(multipliers, axis=0)
        started = perf_counter()
        try:
            pp.runpp(net, algorithm="nr", numba=False, tolerance_mva=1e-9, max_iteration=60)
        except pp.LoadflowNotConverged:
            reports.append({"scenario": label, "passed": False, "error": "reference did not converge"})
            continue
        reference_seconds = perf_counter() - started
        model = compile_feeder({
            "base_kva": base, "slack_pu": slack, "branches": branches,
            "meters": points, "tolerance": 1e-12, "branch_outputs": True,
        }, dict.fromkeys(points, "load"))
        inputs = {f"m{bus}": power[f"m{bus}"] * overrides.get(bus, scale) for bus in loads.index}
        diagnostics = {}
        started = perf_counter()
        try:
            actual = model.solve(inputs, diagnostics=diagnostics)
        except ValueError as exc:
            reports.append({"scenario": label, "passed": False, "error": str(exc)})
            continue
        elapsed = perf_counter() - started
        base_current_ka = net.sn_mva / (sqrt(3) * voltage)
        lines = net.res_line
        current = max(abs(actual[f"branch/{bus}.current"] - lines.at[line, "i_ka"] / base_current_ka)
                      for bus, line in line_ids.items())
        active_loss = max(abs(actual[f"branch/{bus}.loss"] - lines.at[line, "pl_mw"] * 1000)
                          for bus, line in line_ids.items())
        reactive_loss = max(abs(actual[f"branch/{bus}.reactive_loss"] - lines.at[line, "ql_mvar"] * 1000)
                            for bus, line in line_ids.items())
        errors = {names[bus]: abs(actual[f"grid/{names[bus]}.voltage"] - value)
                  for bus, value in net.res_bus.vm_pu.items()}
        worst = max(errors, key=errors.get)
        difference = errors[worst]
        p = float(net.res_ext_grid.p_mw.iloc[0]) * 1000
        q = float(net.res_ext_grid.q_mvar.iloc[0]) * 1000
        p_error = abs(actual["grid/slack.power"] - p)
        q_error = abs(actual["grid/slack.reactive"] - q)
        reports.append({
            "scenario": label,
            "load_multiplier": scale,
            "bus_multipliers": {names[bus]: factor for bus, factor in sorted(overrides.items())},
            "slack_voltage_pu": slack,
            "bus_count": len(errors),
            "reference_min_voltage_pu": float(net.res_bus.vm_pu.min()),
            "reference_max_voltage_pu": float(net.res_bus.vm_pu.max()),
            "worst_bus": worst,
            "max_voltage_error_pu": difference,
            "reference_slack_active_kw": p,
            "reference_slack_reactive_kvar": q,
            "slack_active_error_kw": p_error,
            "slack_reactive_error_kvar": q_error,
            "max_branch_current_error_pu": current,
            "max_branch_active_loss_error_kw": active_loss,
            "max_branch_reactive_loss_error_kvar": reactive_loss,
            "sweep": diagnostics,
            "sweep_wall_seconds": elapsed,
            "reference_wall_seconds": reference_seconds,
            "reference_iterations": int(net["_ppc"]["iterations"]),
            "passed": (max(difference, current) <= 1e-8
                       and max(p_error, q_error, active_loss, reactive_loss) <= 1e-4),
        })
    return {"reference": "pandapower " + pp.__version__, "case": case, "source": source,
            "method": "Newton–Raphson", "process_peak_rss_mib": peak_rss_mib(),
            "scenarios": reports}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=["case33bw", "case69", "case141", "all"], default="case33bw")
    parser.add_argument("--cache", type=Path, default=Path("out/feeder/sources"))
    args = parser.parse_args()
    cases = ["case33bw", "case69", "case141"] if args.case == "all" else [args.case]
    reports = [compare_feeder(case, args.cache) for case in cases]
    print(json.dumps(reports if args.case == "all" else reports[0], indent=2, allow_nan=False))
    raise SystemExit(0 if all(case["passed"] for report in reports for case in report["scenarios"]) else 1)
