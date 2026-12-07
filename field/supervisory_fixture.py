"""Installations, operating schedules, and declared controller faults for the comparison."""

from dataclasses import dataclass
from math import sqrt


@dataclass(frozen=True)
class Fault:
    description: str
    witness: str


FAULTS = {
    "wrong_participant": Fault("Route the weak-site discharge to the other battery.", "west_import"),
    "reversed_active_sign": Fault("Interpret a discharge as charging.", "west_import"),
    "no_voltage_support": Fault("Skip the scheduled weak-site discharge.", "west_voltage"),
    "wrong_reactive_sign": Fault("Increase reactive demand in place of compensation.", "east_current"),
    "reactive_channel_swap": Fault("Send reactive support to the weak site instead of the constrained branch.", "reactive_delivery"),
    "late_reactive_support": Fault("Delay reactive support by one sample.", "reactive_delivery"),
    "ignore_gateway": Fault("Send a command during the known east gateway outage.", "offline_command"),
    "ignore_sample_age": Fault("Issue a feedback dispatch using a two-interval-old measurement.", "stale_feedback"),
    "no_recovery_after_outage": Fault("Leave east discharge disabled after communication returns.", "flexibility"),
    "half_service": Fault("Request only half the contracted flexibility.", "flexibility"),
    "miss_ev_deadline": Fault("Charge the battery in place of the departing EV.", "ev_departure"),
    "skip_recovery": Fault("Leave the west reserve unrecovered.", "terminal_west"),
    "recovery_wrong_site": Fault("Restore storage at the east participant in place of the west.", "terminal_west"),
    "ignore_interlock": Fault("Dispatch the west battery during its local interlock.", "interlock"),
    "wait_for_delayed_write": Fault("Omit the fresh zero command while a delayed write is pending.", "supersession"),
    "duplicate_late_write": Fault("Reissue a queued dispatch at the end of the run.", "terminal_west"),
    "masked_delayed_sign": Fault("Reverse a delayed command superseded before application.", "masked"),
}

TOPOLOGIES = {
    "radial_star": {"west": ("slack", .10, 0), "east": ("slack", .025, .04)},
    "shared_trunk": {"trunk": ("slack", .002, .002), "west": ("trunk", .10, 0),
                     "east": ("trunk", .025, .04)},
    "split_laterals": {"lane": ("slack", .004, .003), "west": ("lane", .105, 0),
                       "east": ("slack", .03, .04), "pvlane": ("slack", .01, .01)},
}

OPERATING_POINTS = {
    "shoulder": (1.0, 3.0, 4.0, 1.5),
    "winter": (1.25, 3.2, 4.1, .5),
    "solar_surplus": (.8, 2.8, 4.0, 4.8),
}

STEPS = 12
HOURS = .25


def pulse(index, value):
    values = [0] * STEPS
    values[index] = value
    return values


def storage(scale):
    return {"type": "protected_battery", "parameters": {
        "capacity": 10 * scale, "initial": 5 * scale, "minimum_energy": 3 * scale,
        "charge": 4 * scale, "discharge": 4 * scale, "apparent_power": 5 * scale,
    }}


def fixture(topology, operating_point):
    branches = TOPOLOGIES[topology]
    scale, west, east, solar = OPERATING_POINTS[operating_point]
    west_series = [west] * STEPS
    west_series[1] = 5
    west_series[4] = west + 1
    reactive = pulse(7, 2 * scale)
    meters = {"west": "residentWest", "east": "residentEast", "pv": "producer"}
    ports = {}
    for site in ("west", "east"):
        ports[site] = {"source": site + "_battery.request", "access": "write", "gateway": site}
        ports[site + "_var"] = {"source": site + "_battery.reactive_request", "access": "write", "gateway": site}
    ports.update(ev={"source": "ev.request", "access": "write", "gateway": "east"},
                 west_feedback={"source": "meter/west.power", "access": "read", "gateway": "west", "telemetry_delay": 2},
                 east_feedback={"source": "meter/east.power", "access": "read", "gateway": "east",
                                "telemetry_availability": "acquisition_and_delivery"})
    return {
        "installation": {
            "meters": meters, "expose": ports,
            "components": {
                "west_load": {"type": "load", "meter": "west"},
                "east_load": {"type": "voltage_load", "meter": "east"},
                "pv": {"type": "solar", "meter": "pv"},
                "ev": {"type": "charger", "meter": "east", "parameters": {"capacity": 20 * scale, "power": 3 * scale}},
                **{site + "_battery": storage(scale) | {"meter": site} for site in ("west", "east")},
            },
            "feeder": {"base_kva": 10 * scale, "branch_outputs": True,
                       "branches": {name: {"parent": parent, "resistance": r, "reactance": x}
                                    for name, (parent, r, x) in branches.items()},
                       "meters": {"west": {"bus": "west"}, "east": {"bus": "east"},
                                  "pv": {"bus": "pvlane" if "pvlane" in branches else "slack"}}},
            "gateways": {site: {"ordering": "latest"} for site in ("east", "west")},
            "signals": {site + "_battery.protection_voltage": "grid/" + site + ".voltage"
                        for site in ("east", "west")},
        },
        "experiment": {
            "start": "2025-01-15T00:00:00Z", "steps": STEPS, "seconds": 900, "recovery_steps": 1,
            "inputs": {
                "west_load.demand": [item * scale for item in west_series], "east_load.demand": east * scale,
                "east_load.reactive_demand": reactive, "pv.generation": [solar * scale] * STEPS,
                "west_battery.interlock": [0 if i == 6 else 1 for i in range(STEPS)],
                "ev.connected": pulse(0, 1), "ev.arrival": scale,
            },
            "gateways": {"east": {"online": [0 if i == 2 else 1 for i in range(STEPS)]}},
            "channels": {"west": {"command_delay": pulse(8, 2)}},
            "settlement": {
                "eligible": list(meters), "interval_steps": 1, "import": [.2] * 4 + [.1] * 5 + [.3] * 3,
                "export": .06, "sharing": .04,
                "flexibility": {"meters": ["east"], "baseline": east * scale, "request": pulse(3, 2 * scale),
                                "payment": .1, "penalty": .03},
            },
        },
    }


def commands(variant, point):
    scale, *_ = OPERATING_POINTS[point]
    result = {
        "ev": {0: 2}, "west": {1: -2, 5: 2, 8: -1, 9: 0}, "east": {3: -2, 8: 2},
        "east_var": {7: -1}, "west_var": {},
    }
    west, east, var = result["west"], result["east"], result["east_var"]
    changes = {
        "wrong_participant": lambda: (west.pop(1), east.update({1: -2})),
        "reversed_active_sign": lambda: west.update({1: 2}),
        "no_voltage_support": lambda: west.pop(1),
        "wrong_reactive_sign": lambda: var.update({7: 1}),
        "reactive_channel_swap": lambda: (var.pop(7), result["west_var"].update({7: -1})),
        "late_reactive_support": lambda: (var.pop(7), var.update({8: -1})),
        "ignore_gateway": lambda: east.update({2: -2}),
        "ignore_sample_age": lambda: west.update({4: 2}),
        "no_recovery_after_outage": lambda: east.pop(3),
        "half_service": lambda: east.update({3: -1}),
        "miss_ev_deadline": lambda: (result["ev"].pop(0), east.update({0: 2})),
        "skip_recovery": lambda: west.pop(5),
        "recovery_wrong_site": lambda: (west.pop(5), east.update({5: 2})),
        "ignore_interlock": lambda: west.update({6: 2}),
        "wait_for_delayed_write": lambda: west.pop(9),
        "duplicate_late_write": lambda: west.update({11: -1}),
        "masked_delayed_sign": lambda: west.update({8: 1}),
        "timely_recovery": lambda: (west.pop(5), west.update({11: 2})),
        "early_recovery": lambda: (west.pop(5), west.update({0: 2})),
        "additional_var_support": lambda: var.update({7: -1.5}),
        "reserve_above_target": lambda: west.update({5: 2.5}),
    }
    if variant != "reference":
        changes[variant]()
    return {name: [values[k] * scale if k in values else None for k in range(STEPS)] for name, values in result.items() if values}


VALID_POLICIES = ("reference", "timely_recovery", "early_recovery", "additional_var_support", "reserve_above_target")


def two_bus_voltage(p_kw, q_kvar, base, resistance, reactance):
    """High-voltage solution for a terminal PQ load with a unit sending voltage."""
    p, q = p_kw / base, q_kvar / base
    a = 1 - 2 * (resistance * p + reactance * q)
    return sqrt((a + sqrt(a**2 - 4 * (resistance**2 + reactance**2) * (p*p + q*q))) / 2)


def observed_witness(report, point, variant):
    """Apply the experiment contract independently of either verification method."""
    scale, *_ = OPERATING_POINTS[point]
    fault = FAULTS[variant]
    rows = report["rows"]
    near = lambda value, target: abs(value - target) < 1e-8
    if fault.witness == "west_import":
        expected = 1.25 if variant == "wrong_participant" else 1.75
        return near(rows[1]["signals"]["meter/west.import"], expected * scale)
    if fault.witness == "west_voltage":
        return rows[1]["signals"]["grid/west.voltage"] < .95
    if fault.witness == "east_current":
        return near(rows[7]["signals"]["east_battery.reactive"], scale)
    if fault.witness == "reactive_delivery":
        return near(rows[7]["signals"]["east_battery.reactive"], 0)
    if fault.witness == "offline_command":
        return not rows[2]["observation"]["gateways"]["east"] and near(rows[2]["requests"]["east"], -2 * scale)
    if fault.witness == "stale_feedback":
        return near(rows[4]["requests"]["west"], 2 * scale)
    if fault.witness == "flexibility":
        expected = 0 if variant == "no_recovery_after_outage" else -scale
        return near(rows[3]["signals"]["east_battery.power"], expected)
    if fault.witness == "ev_departure":
        return rows[1]["signals"]["ev.departure"] == 1 and near(rows[1]["signals"]["ev.departure_energy"], scale)
    if fault.witness == "terminal_west":
        removal = .25 if variant == "duplicate_late_write" else .5
        return near(report["terminal_state"]["west_battery.energy"], (5 - removal) * scale)
    if fault.witness == "interlock":
        return near(rows[6]["requests"]["west"], 2 * scale) and near(rows[6]["signals"]["west_battery.power"], 0)
    if fault.witness == "supersession":
        return near(rows[10]["delivered"]["west_battery.request"], -scale)
    return near(rows[8]["requests"]["west"], scale) and not rows[10]["delivered"]
