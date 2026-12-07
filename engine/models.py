from dataclasses import dataclass
from math import copysign, expm1, isfinite, sqrt


@dataclass(frozen=True)
class Port:
    unit: str
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple | None = None

    def check(self, value, name):
        if type(value) not in (int, float) or not isfinite(value):
            raise ValueError(f"{name} must be a finite number")
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"{name} is below {self.minimum}")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"{name} is above {self.maximum}")
        if self.choices is not None and value not in self.choices:
            raise ValueError(f"{name} must be one of {self.choices}")
        return value


POWER = Port("kW")
REACTIVE_POWER = Port("kvar")
VOLTAGE_PU = Port("pu", 0)
DEMAND = Port("kW", 0)
ENERGY = Port("kWh", 0)
FLAG = Port("1", choices=(0, 1))
EFFICIENCY = Port("1", 0, 1)


class Component:
    """Interval model with typed signals and one optional grid connection."""

    version = "1"
    parameters = {}
    optional_parameters = ()
    inputs = {}
    outputs = {}
    power = False
    optional = ()
    deferred = ()
    events = ()
    states = ()

    def __init__(self, parameters):
        unknown = set(parameters) - self.parameters.keys()
        if unknown:
            raise ValueError(f"unknown parameters: {', '.join(sorted(unknown))}")
        self.params = {}
        for name, (spec, default) in self.parameters.items():
            value = parameters.get(name, default)
            self.params[name] = spec.check(value, name)

    def initial(self):
        return None

    def step(self, state, inputs, hours):
        """Return the next state and outputs for the completed interval."""
        raise NotImplementedError

    def latch(self, state, inputs):
        """Update state from inputs available at the end of the interval."""
        raise NotImplementedError


class Load(Component):
    inputs = {"demand": (DEMAND, None)}
    outputs = {"power": POWER}
    power = True

    def step(self, state, inputs, hours):
        return state, {"power": inputs["demand"]}


class Solar(Component):
    inputs = {"generation": (DEMAND, None)}
    outputs = {"power": POWER}
    power = True

    def step(self, state, inputs, hours):
        return state, {"power": -inputs["generation"]}


class Battery(Component):
    states = ("energy",)
    optional = ("override",)
    parameters = {
        "capacity": (ENERGY, None),
        "initial": (ENERGY, None),
        "charge": (DEMAND, None),
        "discharge": (DEMAND, None),
        "charge_efficiency": (EFFICIENCY, 1),
        "discharge_efficiency": (EFFICIENCY, 1),
    }
    inputs = {
        "request": (POWER, 0),
        "charge_limit": (DEMAND, None),
        "discharge_limit": (DEMAND, None),
        "available": (FLAG, 1),
        "override": (POWER, None),
    }
    outputs = {"power": POWER, "energy": ENERGY, "target": POWER}
    power = True

    def __init__(self, parameters):
        super().__init__(parameters)
        p = self.params
        if not 0 < p["capacity"] or p["initial"] > p["capacity"]:
            raise ValueError("battery initial energy must fit a positive capacity")
        if min(p["charge_efficiency"], p["discharge_efficiency"]) <= 0:
            raise ValueError("battery efficiencies must be positive")
        self.inputs = self.inputs | {
            "charge_limit": (DEMAND, p["charge"]),
            "discharge_limit": (DEMAND, p["discharge"]),
        }

    def initial(self):
        return self.params["initial"]

    def step(self, state, inputs, hours):
        p = self.params
        target = inputs.get("override", inputs["request"])
        charge = min(p["charge"], inputs["charge_limit"],
                     (p["capacity"] - state) / (hours * p["charge_efficiency"]))
        discharge = min(p["discharge"], inputs["discharge_limit"],
                        state * p["discharge_efficiency"] / hours)
        power = min(charge, max(-discharge, target)) if inputs["available"] == 1 else 0
        change = power * p["charge_efficiency"] if power >= 0 else power / p["discharge_efficiency"]
        energy = min(p["capacity"], max(0, state + change * hours))
        return energy, {"power": power, "energy": energy, "target": target}


class VoltageLoad(Load):
    """Fixed current, impedance and power fractions at nominal voltage."""

    parameters = {"current_fraction": (EFFICIENCY, 0), "impedance_fraction": (EFFICIENCY, 0)}
    inputs = Load.inputs | {"voltage": (VOLTAGE_PU, 1), "reactive_demand": (REACTIVE_POWER, 0)}
    outputs = Load.outputs | {"reactive": REACTIVE_POWER}

    def __init__(self, parameters):
        super().__init__(parameters)
        if self.params["current_fraction"] + self.params["impedance_fraction"] > 1:
            raise ValueError("load voltage fractions must sum to at most one")

    def step(self, state, inputs, hours):
        voltage = inputs["voltage"]
        i = self.params["current_fraction"]
        z = self.params["impedance_fraction"]
        multiplier = (1 - i - z) + i * voltage + z * voltage**2
        return state, {"power": inputs["demand"] * multiplier,
                       "reactive": inputs["reactive_demand"] * multiplier}


class InverterCapability:
    inverter_parameters = {
        "apparent_power": (Port("kVA", 1e-9), None),
        "reactive_priority": (FLAG, 0),
        "voltage_gain": (Port("kvar/pu", 0), 0),
        "voltage_deadband": (VOLTAGE_PU, .02),
    }
    inverter_inputs = {"reactive_request": (REACTIVE_POWER, 0), "voltage": (VOLTAGE_PU, 1)}

    def reactive_target(self, inputs):
        deviation = inputs["voltage"] - 1
        droop = copysign(max(0, abs(deviation) - self.params["voltage_deadband"] / 2), deviation)
        return self.limit(inputs["reactive_request"] + self.params["voltage_gain"] * droop,
                          self.params["apparent_power"])

    @staticmethod
    def limit(value, ceiling):
        return min(ceiling, max(-ceiling, value))

    def headroom(self, occupied):
        rating = self.params["apparent_power"]
        # Ratio form avoids squaring a large power rating.
        return rating * sqrt(max(0, 1 - (occupied / rating)**2))


class Inverter(InverterCapability, Component):
    parameters = InverterCapability.inverter_parameters
    inputs = InverterCapability.inverter_inputs | {"request": (POWER, 0), "available": (FLAG, 1)}
    outputs = {"power": POWER, "reactive": REACTIVE_POWER}
    power = True

    def step(self, state, inputs, hours):
        if not inputs["available"]:
            return state, {"power": 0, "reactive": 0}
        reactive = self.reactive_target(inputs)
        ceiling = self.headroom(reactive) if self.params["reactive_priority"] else self.params["apparent_power"]
        power = self.limit(inputs["request"], ceiling)
        return state, {"power": power, "reactive": self.limit(reactive, self.headroom(power))}


class BatteryInverter(InverterCapability, Battery):
    parameters = Battery.parameters | InverterCapability.inverter_parameters
    inputs = Battery.inputs | InverterCapability.inverter_inputs
    outputs = Battery.outputs | {"reactive": REACTIVE_POWER}

    def step(self, state, inputs, hours):
        reactive = self.reactive_target(inputs) if inputs["available"] else 0
        ceiling = self.headroom(reactive) if self.params["reactive_priority"] else self.params["apparent_power"]
        limited = inputs | {key: min(ceiling, inputs[key]) for key in ("charge_limit", "discharge_limit")}
        state, signals = super().step(state, limited, hours)
        return state, signals | {"reactive": self.limit(reactive, self.headroom(signals["power"]))}


class Charger(Component):
    states = ("energy",)
    events = ("departure",)
    parameters = {
        "capacity": (ENERGY, None),
        "power": (DEMAND, None),
        "efficiency": (EFFICIENCY, 1),
    }
    inputs = {
        "connected": (FLAG, None),
        "arrival": (ENERGY, None),
        "request": (DEMAND, 0),
        "station_limit": (DEMAND, None),
    }
    outputs = {"power": POWER, "energy": ENERGY, "departure": FLAG,
               "departure_energy": ENERGY}
    power = True

    def __init__(self, parameters):
        super().__init__(parameters)
        if min(self.params["capacity"], self.params["efficiency"]) <= 0:
            raise ValueError("EV capacity and efficiency must be positive")
        self.inputs = self.inputs | {"station_limit": (DEMAND, self.params["power"])}

    def initial(self):
        return False, 0

    def step(self, state, inputs, hours):
        was_connected, energy = state
        connected = inputs["connected"] == 1
        departed = was_connected and not connected
        departure_energy = energy if departed else 0
        power = 0
        if connected:
            if not was_connected:
                if "arrival" not in inputs:
                    raise ValueError("EV arrival energy is required at connection")
                energy = inputs["arrival"]
                if energy > self.params["capacity"]:
                    raise ValueError("EV arrival energy exceeds capacity")
            rate = hours * self.params["efficiency"]
            power = min(inputs["request"], self.params["power"], inputs.get("station_limit", self.params["power"]),
                        (self.params["capacity"] - energy) / rate)
            energy = min(self.params["capacity"], energy + power * rate)
        else:
            energy = 0
        return (connected, energy), {
            "power": power, "energy": energy, "departure": int(departed),
            "departure_energy": departure_energy,
        }


class DualChargerAllocation(Component):
    """Split a station limit equally and release each plug's unused share."""

    parameters = {"station_power": (DEMAND, None), "startup_seconds": (Port("s", 0), 0)}
    inputs = {f"plug{i}_request": (DEMAND, 0) for i in (1, 2)} | {"station_limit": (DEMAND, None)} | {
        f"plug{i}_{key}": (FLAG, default) for i in (1, 2) for key, default in (("connected", 1), ("new_session", 0))
    }
    outputs = {"plug1_limit": DEMAND, "plug2_limit": DEMAND}

    def __init__(self, parameters):
        super().__init__(parameters)
        self.inputs = self.inputs | {"station_limit": (DEMAND, self.params["station_power"])}

    def initial(self):
        return 0, 0

    @staticmethod
    def allocation(cap, first, second):
        return min(first, cap - min(second, cap / 2)), min(second, cap - min(first, cap / 2))

    def step(self, state, inputs, hours):
        cap = min(self.params["station_power"], inputs["station_limit"])
        requests = inputs["plug1_request"], inputs["plug2_request"]
        duration = hours * 3600
        delay = self.params["startup_seconds"]
        waits, elapsed = [], []
        for i, previous in enumerate(state, start=1):
            connected = inputs[f"plug{i}_connected"]
            age = 0 if inputs[f"plug{i}_new_session"] else previous
            waits.append(min(duration, max(0, delay - age)) if connected else duration)
            elapsed.append(min(delay, age + duration) if connected else 0)
        edges = sorted({0, duration, *waits})
        energy = [0, 0]
        for start, stop in zip(edges, edges[1:]):
            if start == stop:
                continue
            targets = (value if wait <= start else 0 for value, wait in zip(requests, waits, strict=True))
            for i, power in enumerate(self.allocation(cap, *targets)):
                energy[i] += power * (stop - start)
        return tuple(elapsed), {"plug1_limit": energy[0] / duration, "plug2_limit": energy[1] / duration}


TEMPERATURE = Port("degC", -273.15)


class ProtectedBattery(BatteryInverter):
    """Sampled inverter and BMS behavior with a configurable installation profile."""

    optional_parameters = ("maximum_energy",)
    parameters = BatteryInverter.parameters | {
        "minimum_energy": (ENERGY, 0), "maximum_energy": (ENERGY, None),
        "derate_temperature": (TEMPERATURE, 40), "trip_temperature": (TEMPERATURE, 55),
        "reset_temperature": (TEMPERATURE, 35),
        "minimum_voltage": (VOLTAGE_PU, .88), "maximum_voltage": (VOLTAGE_PU, 1.10),
        "voltage_reset_margin": (VOLTAGE_PU, .02),
        "reconnect_seconds": (Port("s", 0), 60),
        "ramp_kw_per_second": (Port("kW/s", 1e-12), None),
    }
    inputs = BatteryInverter.inputs | {
        "temperature": (TEMPERATURE, 25), "interlock": (FLAG, 1),
        "protection_voltage": (VOLTAGE_PU, 1),
    }
    deferred = ("protection_voltage",)
    states = ("energy",)
    outputs = BatteryInverter.outputs | {"tripped": FLAG, "thermal_factor": EFFICIENCY}

    def __init__(self, parameters):
        parameters = dict(parameters)
        parameters.setdefault("maximum_energy", parameters.get("capacity"))
        parameters.setdefault("ramp_kw_per_second", 1e6)
        super().__init__(parameters)
        p = self.params
        if not (p["minimum_energy"] <= p["initial"] <= p["maximum_energy"] <= p["capacity"]
                and p["minimum_energy"] < p["maximum_energy"]):
            raise ValueError("stored energy must start inside the protected operating band")
        if not p["reset_temperature"] <= p["derate_temperature"] < p["trip_temperature"]:
            raise ValueError("thermal thresholds must be ordered reset, derate, trip")
        if p["minimum_voltage"] + 2 * p["voltage_reset_margin"] >= p["maximum_voltage"]:
            raise ValueError("voltage trip range must leave a narrower reset band")

    def initial(self):
        return super().initial(), False, 0, 0, 1

    def step(self, state, inputs, hours):
        energy, tripped, healthy_seconds, previous_power, sensed_voltage = state
        p = self.params
        temperature = inputs["temperature"]
        tripped = (tripped or not inputs["interlock"] or temperature >= p["trip_temperature"]
                   or not p["minimum_voltage"] <= sensed_voltage <= p["maximum_voltage"])
        factor = min(1, max(0, (p["trip_temperature"] - temperature)
                            / (p["trip_temperature"] - p["derate_temperature"])))
        target = inputs.get("override", inputs["request"])
        ramp = hours * 3600 * p["ramp_kw_per_second"]
        request = max(previous_power - ramp, min(previous_power + ramp, target))
        power_inputs = inputs.copy()
        power_inputs.pop("override", None)
        power_inputs.update({
            "available": int(inputs["available"] and not tripped), "request": request,
            "charge_limit": min(inputs["charge_limit"], factor * p["charge"],
                                max(0, p["maximum_energy"] - energy) / (hours * p["charge_efficiency"])),
            "discharge_limit": min(inputs["discharge_limit"], factor * p["discharge"],
                                   max(0, energy - p["minimum_energy"]) * p["discharge_efficiency"] / hours),
        })
        energy, signals = super().step(energy, power_inputs, hours)
        inside = (p["minimum_voltage"] + p["voltage_reset_margin"] <= sensed_voltage
                  <= p["maximum_voltage"] - p["voltage_reset_margin"])
        healthy = tripped and inside and inputs["interlock"] and temperature <= p["reset_temperature"]
        healthy_seconds = healthy_seconds + hours * 3600 if healthy else 0
        reconnect = healthy and healthy_seconds >= p["reconnect_seconds"]
        next_state = energy, tripped and not reconnect, healthy_seconds, signals["power"], sensed_voltage
        return next_state, signals | {"target": target, "tripped": int(tripped), "thermal_factor": factor}

    def latch(self, state, inputs):
        return (*state[:-1], inputs["protection_voltage"])


class HeatPump(Component):
    """Single-zone heating with sampled thermostat and fixed operating COP."""

    states = ("temperature",)
    version = "2"

    parameters = {
        "power": (DEMAND, None),
        "cop": (Port("1", 1), None),
        "conductance": (Port("kW/K", 0), None),
        "thermal_capacity": (Port("kWh/K", 0), None),
        "initial": (TEMPERATURE, None),
        "setpoint": (TEMPERATURE, None),
        "deadband": (Port("K", 0), 1),
        "sample_steps": (Port("steps", 1), 1),
    }
    inputs = {
        "outside": (TEMPERATURE, None),
        "gain": (POWER, 0),
        "request": (FLAG, 1),
        "available": (FLAG, 1),
    }
    outputs = {"power": POWER, "temperature": TEMPERATURE, "heating": FLAG}
    power = True

    def __init__(self, parameters):
        super().__init__(parameters)
        if min(self.params["thermal_capacity"], self.params["deadband"]) <= 0:
            raise ValueError("thermal capacity and thermostat deadband must be positive")
        if self.params["sample_steps"] % 1:
            raise ValueError("thermostat sample_steps must be a whole base step")

    def initial(self):
        return self.params["initial"], False, 0

    def step(self, state, inputs, hours):
        temperature, demand, index = state
        p = self.params
        half = p["deadband"] / 2
        if index % p["sample_steps"] == 0:
            if temperature <= p["setpoint"] - half:
                demand = True
            elif temperature >= p["setpoint"] + half:
                demand = False
        heating = demand and inputs["available"] == 1 and inputs["request"] == 1
        power = p["power"] if heating else 0
        heat = p["cop"] * power + inputs["gain"]
        g, c = p["conductance"], p["thermal_capacity"]
        if g == 0:
            end = temperature + heat * hours / c
        else:
            change = -expm1(-g * hours / c)
            end = temperature + change * (inputs["outside"] - temperature) + (change / g) * heat
        return (end, demand, index + 1), {"power": power, "temperature": end, "heating": int(heating)}


class Delay(Component):
    parameters = {"initial": (POWER, 0)}
    inputs = {"power": (POWER, None)}
    outputs = {"power": POWER}
    deferred = ("power",)

    def initial(self):
        return self.params["initial"]

    def step(self, state, inputs, hours):
        return state, {"power": state}

    def latch(self, state, inputs):
        return inputs["power"]


class Gain(Component):
    parameters = {"gain": (Port("1"), 1), "offset": (POWER, 0)}
    inputs = {"power": (POWER, None)}
    outputs = {"power": POWER}

    def step(self, state, inputs, hours):
        return state, {"power": inputs["power"] * self.params["gain"] + self.params["offset"]}


class Cell(Component):
    """First-order equivalent circuit with signed charging current."""

    parameters = {
        "resistance": (Port("ohm", 0), None),
        "polarization": (Port("ohm", 0), None),
        "tau": (Port("s", .001), None),
    }
    inputs = {"current": (Port("A"), None), "open_voltage": (Port("V", 0), None),
              "reset": (FLAG, 0)}
    outputs = {"voltage": Port("V"), "current": Port("A")}

    def initial(self):
        return 0

    def step(self, state, inputs, hours):
        if inputs["reset"]:
            state = 0
        current = inputs["current"]
        change = -expm1(-3600 * hours / self.params["tau"])
        state += change * (current * self.params["polarization"] - state)
        voltage = inputs["open_voltage"] + current * self.params["resistance"] + state
        return state, {"voltage": voltage, "current": current}


CATALOG = {"load": Load, "solar": Solar, "battery": Battery, "charger": Charger, "heatpump": HeatPump,
           "delay": Delay, "gain": Gain, "cell": Cell, "inverter": Inverter,
           "battery_inverter": BatteryInverter, "protected_battery": ProtectedBattery, "dual_charger_allocation": DualChargerAllocation,
           "voltage_load": VoltageLoad}
