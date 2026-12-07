"""Run the independently maintained EMHASS optimizer against a closed-loop experiment."""

import argparse
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from engine.workflow import compare, run


CAPACITY = 8.0
POWER = 3.0
HOURS = .25
PRICES = [.1] * 4 + [.5] * 4 + [.18] * 4
DEMAND = [2, 2.4, 2.6, 3, 3.5, 3.8, 3.6, 3.1, 2.8, 2.3, 2.2, 2]
START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def config():
    forecasts = {
        name: [{"issued": START.isoformat(), "target": (START + timedelta(minutes=15 * i)).isoformat(),
                "value": value} for i, value in enumerate(values)]
        for name, values in {"demand": DEMAND, "price": PRICES}.items()
    }
    return {
        "installation": {
            "meters": {"site": "owner"},
            "components": {"load": {"type": "load", "meter": "site"},
                           "battery": {"type": "battery", "meter": "site", "parameters": {
                               "capacity": CAPACITY, "initial": CAPACITY / 2, "charge": POWER,
                               "discharge": POWER, "charge_efficiency": .95, "discharge_efficiency": .95}}},
            "expose": {"stored": {"access": "read", "source": "battery.energy"},
                       "request": {"access": "write", "source": "battery.request"}},
            "forecasts": {"demand": {"unit": "kW", "horizon": len(DEMAND)},
                          "price": {"unit": "currency/kWh", "horizon": len(PRICES)}},
        },
        "experiment": {
            "start": START.isoformat(), "steps": len(DEMAND), "seconds": 900,
            "inputs": {"load.demand": DEMAND}, "forecasts": forecasts,
            "settlement": {"eligible": ["site"], "interval_steps": 1, "import": PRICES,
                           "export": .02, "terminal": {"battery.energy": .18}},
            "tests": {"energy_reserve": {"signal": "battery.energy", "metric": "min", "min": .8},
                      "terminal_energy": {"signal": "battery.energy", "metric": "last",
                                          "min": 3.999, "max": 4.001}},
        },
        "controllers": {"emhass": {
            "driver": {"type": "emhass", "version": "0.20.0"},
            "observations": {"energy": "stored"}, "actions": {"dispatch": "request"},
            "forecasts": {"demand": "demand", "price": "price"},
        }},
    }


def optimizer_adapter(directory, timings):
    def bind(manifest, config, steps, run_id):
        if run_id is None:
            return None
        import emhass
        import pandas as pd
        from emhass import utils
        from emhass.optimization import Optimization

        capacity, power = config.get("capacity", CAPACITY), config.get("power", POWER)
        minimum, efficiency = config.get("minimum", .1), config.get("efficiency", .95)
        export_price = config.get("export_price", .02)
        data = Path(emhass.__file__).parent / "data"
        logger = logging.getLogger("emhass-closed-loop")
        base = json.loads((data / "config_defaults.json").read_text())
        base.update(optimization_time_step=15, set_use_battery=True,
                    battery_nominal_energy_capacity=capacity * 1000, battery_charge_power_max=power * 1000,
                    battery_discharge_power_max=power * 1000, battery_minimum_state_of_charge=minimum,
                    battery_charge_efficiency=efficiency, battery_discharge_efficiency=efficiency,
                    battery_maximum_state_of_charge=.95, battery_target_state_of_charge=.5,
                    number_of_deferrable_loads=0, time_zone="UTC")
        paths = {"associations_path": data / "associations.csv", "data_path": directory}
        params = asyncio.run(utils.build_params(paths, {}, base, logger))
        params["retrieve_hass_conf"]["optimization_time_step"] = pd.Timedelta(minutes=15)
        instances = {}

        def control(frame):
            energy = frame["measurements"]["energy"]["value"]
            if energy is None:
                return {}
            demand, price = (frame["forecasts"][name] for name in ("demand", "price"))
            if not demand or [r["target"] for r in demand] != [r["target"] for r in price]:
                raise ValueError("EMHASS requires aligned issued load and price forecasts")
            horizon = len(demand)
            idx = pd.DatetimeIndex([r["target"] for r in demand], freq="15min")
            tariffs = pd.DataFrame({"price": [r["value"] for r in price], "export": export_price}, index=idx)
            loads = pd.Series([r["value"] * 1000 for r in demand], index=idx)
            if horizon not in instances:
                instances[horizon] = Optimization(
                    params["retrieve_hass_conf"], params["optim_conf"], params["plant_conf"],
                    "price", "export", "cost", paths, logger, num_timesteps=horizon,
                )
            started = perf_counter()
            # The documented MPC wrapper requires at least five steps. Use its
            # underlying optimizer directly for the shrinking terminal horizon.
            optimizer = instances[horizon]
            if horizon >= 5:
                outcome = optimizer.perform_naive_mpc_optim(
                    tariffs, pd.Series(0, index=idx), loads, horizon, soc_init=energy / capacity, soc_final=.5,
                )
            else:
                outcome = optimizer.perform_optimization(
                    tariffs, pd.Series(0, index=idx).to_numpy(), loads.to_numpy(),
                    tariffs["price"].to_numpy(), tariffs["export"].to_numpy(),
                    soc_init=energy / capacity, soc_final=.5,
                )
            if "P_batt" not in outcome:
                raise ValueError(f"EMHASS did not return a battery plan for horizon {horizon}")
            timings.append(perf_counter() - started)
            dispatch = max(-power, min(power, -float(outcome["P_batt"].iloc[0]) / 1000))
            control.debug = {"optimization_horizon": horizon, "requested_kw": dispatch}
            return {"dispatch": dispatch}

        return control

    return bind


def study(output):
    output.mkdir(parents=True, exist_ok=True)
    spec = config()
    timings = []
    baseline = run(spec, output, archive=output / "runs")
    candidate = run(spec | {"controller": {"type": "registered", "id": "emhass"}}, output,
                    adapters={"emhass": optimizer_adapter(output, timings)}, archive=output / "runs")
    return {"emhass_version": version("emhass"), "decisions": len(timings),
            "solver_wall_seconds": sum(timings), "baseline": baseline["run"], "candidate": candidate["run"],
            "candidate_status": candidate["status"], "cost": [baseline["settlement"]["net_cost"],
                candidate["settlement"]["net_cost"] if candidate["settlement"] else None],
            "comparison": compare(baseline, candidate) if candidate["status"] == "completed" else None,
            "tests": candidate["tests"], "errors": candidate.get("errors", [])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("out/emhass-study"))
    args = parser.parse_args()
    result = study(args.output)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result["candidate_status"] == "completed" and
                     all(test["status"] == "passed" for test in result["tests"].values()) else 1)
