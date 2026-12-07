from collections import defaultdict, deque
from copy import deepcopy
from math import fsum

from .scenario import forecasts_at
from .assessment import assess
from .settlement import settle
from .models import Port
from .communications import Communications


class Simulation:
    """One independently initialized execution against simulated time."""

    def __init__(self, experiment, contracts=None, *, retain_rows=True):
        self.exp = experiment
        self.model = experiment.model
        self.retain_rows = retain_rows
        rules = experiment.settlement or {}
        contract = rules.get("contract")
        self.contract = (contracts or {}).get((contract, rules.get("version")))
        if contract is not None and self.contract is None:
            raise ValueError("selected settlement contract is unavailable")
        self.reset()

    def reset(self):
        self.state = {name: model.initial() for name, (_, model) in self.model.models.items()}
        self.rows = []
        self.index = 0
        self.comms = Communications(self.exp)
        horizon = max((self.comms.sample_delay(name) for name, port in self.model.exposed.items()
                       if port["access"] == "read"), default=0)
        self.telemetry = deque(maxlen=min(horizon + 1, len(self.exp.gateway)))

    def checkpoint(self):
        """Capture an in-process checkpoint of the simulation."""
        return self.exp, deepcopy((self.state, self.rows, self.index, self.telemetry, self.comms.pending,
                                   self.comms.active, self.comms.last_applied, self.comms.last_scheduled))

    def restore(self, checkpoint):
        experiment, data = checkpoint
        if experiment is not self.exp:
            raise ValueError("checkpoint belongs to a different compiled experiment")
        (self.state, self.rows, self.index, self.telemetry, self.comms.pending, self.comms.active,
         self.comms.last_applied, self.comms.last_scheduled) = deepcopy(data)

    def frame(self):
        index = self.index
        if index >= len(self.exp.gateway):
            raise ValueError("simulation has completed")
        measurements = {}
        for name, entry in self.model.exposed.items():
            if entry["access"] != "read":
                continue
            offset = 1 + self.comms.sample_delay(name)
            sample = index - offset
            available = self.comms.online(name, index) and sample >= 0
            if available and entry.get("telemetry_availability") == "acquisition_and_delivery":
                available = self.comms.online(name, sample)
            row = (self.rows[sample] if self.retain_rows else self.telemetry[-offset]) if available else None
            measurements[name] = {
                "value": row["signals"][entry["source"]] if available else None,
                "time": row[self.model.signal_time(entry["source"])] if available else None,
                "interval_start": row["start"] if available else None,
                "available_at": self.exp.times[index].isoformat() if available else None,
                "quality": "available" if available else "unavailable",
            }
        online = self.comms.gateway_online("default", index)
        frame = {"index": index, "time": self.exp.times[index].isoformat(),
                "gateway": online, "measurements": measurements,
                "interval_seconds": (self.exp.times[index + 1] - self.exp.times[index]).total_seconds(),
                "phase": self.phase(index),
                "forecasts": forecasts_at(self.exp, index) if online else {}}
        if len(self.model.gateways) > 1 or self.exp.gateways:
            frame["gateways"] = {name: self.comms.gateway_online(name, index) for name in self.model.gateways}
        return frame

    def step(self, commands):
        return self._step(commands, self.frame())

    def phase(self, index):
        if index < self.exp.warmup:
            return "warmup"
        return "recovery" if index >= len(self.exp.gateway) - self.exp.recovery else "operation"

    def advance(self, controller):
        observation = self.frame()
        due = observation["index"] % self.exp.controller_period == 0
        row = self._step(controller(observation) if due else {}, observation)
        row["controller_due"] = due
        if due and getattr(controller, "debug", None):
            row["controller_debug"] = controller.debug.copy()
        return row

    def _step(self, commands, observation):
        index = self.index
        if index >= len(self.exp.times) - 1:
            raise ValueError("simulation has completed")
        if not isinstance(commands, dict):
            raise ValueError("controller must return a command object")
        model = self.model
        issued = {}
        for name, value in commands.items():
            entry = model.exposed.get(name)
            if entry is None or entry["access"] != "write":
                raise ValueError(f"EMS command is not writable: {name}")
            key = entry["source"]
            issued[name] = model.inputs[key].check(value, name)

        active, delivered, events, accepted, scheduled = self.comms.commands(index, issued)
        inputs = model.defaults | {name: values[index] for name, values in self.exp.inputs.items()}
        inputs.update({key: pair[0] for key, pair in active.items()})

        signals, state, bind = self.equipment(inputs)
        for name in model.order:
            _, component = model.models[name]
            if component.deferred:
                try:
                    state[name] = component.latch(state[name], bind(name, component, deferred=True))
                except ValueError as exc:
                    raise ValueError(f"{name} at {self.exp.times[index].isoformat()}: {exc}") from exc

        row = {
            "observation": observation, "phase": self.phase(index),
            "start": self.exp.times[index].isoformat(), "end": self.exp.times[index + 1].isoformat(),
            "gateway": observation["gateway"], "requests": commands.copy(),
            "delivered": delivered, "command_events": events,
            "active": {key: pair[0] for key, pair in active.items()}, "signals": signals,
        }
        addressed = {model.exposed[channel]["source"] for channel in issued} | active.keys()
        controlled = {target.rsplit(".", 1)[0] for target in addressed}
        if controlled:
            row["equipment_inputs"] = {
                name: bind(name, model.models[name][1]) for name in sorted(controlled)
            }
        self.comms.commit(index, active, accepted, scheduled)
        self.state = state
        self.index += 1
        if self.retain_rows:
            self.rows.append(row)
        elif any(port["access"] == "read" for port in model.exposed.values()):
            self.telemetry.append({
                "start": row["start"], "end": row["end"],
                "signals": {port["source"]: signals[port["source"]]
                            for port in model.exposed.values() if port["access"] == "read"},
            })
        return row

    def evaluate(self, inputs, previous):
        signals, state = {}, {}
        model = self.model
        index = self.index
        powers = defaultdict(list)
        reactive = defaultdict(list)
        passive = defaultdict(list)
        def bind(name, component, deferred=False):
            bound = {}
            for key, (port, _) in component.inputs.items():
                target = f"{name}.{key}"
                if (target in model.deferred) != deferred:
                    continue
                if target in model.links:
                    bound[key] = port.check(signals[model.links[target]], target)
                elif target in inputs:
                    bound[key] = inputs[target]
                elif target not in model.optional:
                    raise ValueError(f"{target}: missing runtime input")
            return bound

        for name in model.order:
            meter, component = model.models[name]
            try:
                state[name], values = component.step(previous[name], bind(name, component), self.exp.hours)
            except ValueError as exc:
                raise ValueError(f"{name} at {self.exp.times[index].isoformat()}: {exc}") from exc
            if values.keys() != component.outputs.keys():
                raise ValueError(f"{name}: model outputs differ from its declaration")
            for key, value in values.items():
                signal = f"{name}.{key}"
                signals[signal] = component.outputs[key].check(value, signal)
            if component.power:
                powers[meter].append(values["power"])
                if "reactive" in values:
                    reactive[meter].append(values["reactive"])
                else:
                    passive[meter].append(values["power"])
        for meter in model.meters:
            power = fsum(powers[meter])
            signals[f"meter/{meter}.power"] = power
            signals[f"meter/{meter}.import"] = max(power, 0) * self.exp.hours
            signals[f"meter/{meter}.export"] = max(-power, 0) * self.exp.hours
            channel = f"meter/{meter}.reactive"
            if channel in model.outputs:
                ratio = model.feeder.meters[meter][1] if model.feeder else 0
                signals[channel] = fsum(reactive[meter]) + ratio * fsum(passive[meter])

        if model.feeder:
            outputs = model.feeder.solve(
                {meter: signals[f"meter/{meter}.power"] for meter in model.meters},
                reactive={meter: signals[f"meter/{meter}.reactive"] for meter in model.meters},
            )
            signals.update({name: model.outputs[name].check(value, name) for name, value in outputs.items()})

        return signals, state, bind

    def equipment(self, inputs):
        mapping = self.model.voltage_inputs
        if not mapping:
            return self.evaluate(inputs, self.state)
        feeder = self.model.feeder
        guesses = dict.fromkeys(mapping, feeder.slack)
        for _ in range(feeder.coupling_iterations):
            signals, state, bind = self.evaluate(inputs | guesses, deepcopy(self.state))
            resolved = {name: signals[f"grid/{bus}.voltage"] for name, bus in mapping.items()}
            if max(abs(resolved[name] - guess) for name, guess in guesses.items()) <= feeder.coupling_tolerance:
                return signals, state, bind
            guesses = {name: value + feeder.coupling_relaxation * (resolved[name] - value)
                       for name, value in guesses.items()}
        raise ValueError(f"equipment and feeder coupling failed to converge at {self.exp.times[self.index].isoformat()}")

    def result(self, *, journal=None):
        rows = self.rows if journal is None else journal.rows
        if not self.retain_rows and journal is None:
            raise ValueError("streaming simulations return interval rows through advance or step")
        if len(rows) != len(self.exp.times) - 1:
            raise ValueError("experiment is incomplete")
        if journal is not None and self.contract is not None:
            raise ValueError("archived settlement requires the built-in contract")
        settlement = settle(self.model.meters, rows, self.exp.settlement, self.exp.hours, self.exp.warmup,
                            journal=journal.settlement if journal else None)
        if self.contract is not None:
            rules = self.exp.settlement
            result = self.contract(deepcopy(settlement), deepcopy(self.rows), deepcopy(rules.get("terms", {})))
            for key in ("net_cost", "adjusted_cost", "community_credit", "flexibility_credit",
                        "operating_cash_flow_cost", "recovery_cash_flow_cost"):
                Port("currency").check(result[key], key)
            settlement = result | {"contract": rules["contract"], "version": rules["version"]}
        last = rows[-1]["signals"]
        terminal = {
            f"{name}.{key}": last[f"{name}.{key}"]
            for name, (_, component) in self.model.models.items() for key in component.states
        }
        return {"rows": self.rows.copy(), "settlement": settlement, "terminal_state": terminal,
                "tests": assess(rows, self.exp.tests, settlement, self.model.signal_time)}
