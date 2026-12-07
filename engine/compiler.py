from dataclasses import asdict, dataclass
from graphlib import CycleError, TopologicalSorter
from re import fullmatch

from .models import REACTIVE_POWER, CATALOG, ENERGY, POWER
from .network import compile_feeder


def fields(obj, allowed, required=()):
    if not isinstance(obj, dict):
        raise ValueError("configuration entries must be objects")
    extra = obj.keys() - set(allowed.split())
    missing = set(required) - obj.keys()
    if extra or missing:
        raise ValueError(f"unknown fields {sorted(extra)}, missing fields {sorted(missing)}")


def ident(value):
    if not isinstance(value, str) or not fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", value):
        raise ValueError(f"invalid identifier: {value!r}")
    return value


@dataclass
class Installation:
    models: dict
    meters: dict
    exposed: dict
    inputs: dict
    outputs: dict
    links: dict
    order: tuple
    defaults: dict
    optional: frozenset
    gate: dict
    forecasts: dict
    aliases: dict
    deferred: frozenset
    feeder: object | None
    gateways: dict
    voltage_inputs: dict

    def signal_time(self, name):
        if name.startswith(("ems/", "quality/", "gateway/")) or name == "gateway":
            return "start"
        device, _, endpoint = name.rpartition(".")
        return "start" if device in self.models and endpoint in self.models[device][1].events else "end"

    def manifest(self):
        commands = {entry["source"] for entry in self.exposed.values()
                    if entry["access"] == "write"}
        return {
            "engine_contract": 2,
            "domain": "balanced radial AC" if self.feeder else "interval active power",
            "models": {name: {"type": type(model).__name__, "version": model.version}
                       for name, (_, model) in self.models.items()},
            "ems": {
                name: entry | (
                    {"port": asdict(self.inputs[entry["source"]]),
                     "fallback": self.defaults[entry["source"]]}
                    if entry["access"] == "write"
                    else {"port": asdict(self.outputs[entry["source"]]),
                          "timestamp": "interval_" + self.signal_time(entry["source"])}
                )
                for name, entry in self.exposed.items()
            },
            "conventions": {"power": "positive toward consumption", "time": "UTC"},
            "gateway": self.gate,
            "gateways": self.gateways,
            "voltage_inputs": self.voltage_inputs,
            "forecasts": self.forecasts,
            "topology": {
                "devices": {name: {"type": type(model).__name__, "meter": meter if model.power else None}
                            for name, (meter, model) in self.models.items()},
                "meters": self.meters,
                "aliases": self.aliases,
                "inputs": {
                    name: asdict(port) | {
                        "source": self.links.get(name),
                        "deferred": name in self.deferred,
                        "ems": name in commands,
                    }
                    for name, port in self.inputs.items()
                },
                "execution_order": self.order,
                "buses": ["slack", *self.feeder.order] if self.feeder else [],
            },
            "inputs": {
                name: asdict(port) | {
                    "required": name not in self.defaults and name not in self.optional,
                    "default": self.defaults.get(name),
                }
                for name, port in self.inputs.items()
                if name not in self.links and name not in commands and name not in self.voltage_inputs
            },
            "outputs": {name: asdict(port) | {"timestamp": "interval_" + self.signal_time(name)}
                        for name, port in self.outputs.items()},
        }


def compile_installation(config, catalog=None):
    fields(config, "meters components subsystems signals expose gateway gateways forecasts feeder voltage_inputs")
    catalog = CATALOG if catalog is None else CATALOG | catalog
    definitions = config.get("subsystems", {})
    meters = {}
    for meter, owner in config.get("meters", {}).items():
        meters[ident(meter)] = ident(owner)
    models, links = {}, {}
    public = {}

    def add(entries, prefix="", meter=None, stack=(), parent_params=None):
        for name, entry in entries.items():
            path = prefix + ident(name)
            if path == "meter" or (path == "grid" and "feeder" in config):
                raise ValueError(f"{path} is reserved for infrastructure signals")
            fields(entry, "type meter parameters subsystem", ("type",))
            if meter is not None and "meter" in entry:
                raise ValueError(f"{path}: subsystem meter must be assigned at its outer instance")
            point = entry.get("meter", meter)
            params = entry.get("parameters", {})
            params = {
                key: parent_params[value["parameter"]]
                if isinstance(value, dict) and set(value) == {"parameter"} and parent_params is not None
                else value
                for key, value in params.items()
            }
            if entry["type"] == "subsystem":
                kind = entry.get("subsystem")
                if kind in stack or kind not in definitions:
                    raise ValueError(f"{path}: recursive or unknown subsystem {kind!r}")
                spec = definitions[kind]
                fields(spec, "version parameters components signals ports", ("version", "components"))
                supplied = spec.get("parameters", {})
                if params.keys() - supplied.keys():
                    raise ValueError(f"{path}: unknown subsystem parameters")
                add(spec["components"], path + "/", point, stack + (kind,), supplied | params)
                connect(spec.get("signals", {}), path + "/")
                for alias, endpoint in spec.get("ports", {}).items():
                    public[f"{path}.{ident(alias)}"] = resolve(path + "/" + endpoint)
                continue
            if entry["type"] not in catalog or "subsystem" in entry:
                raise ValueError(f"{path}: unknown component type or misplaced subsystem field")
            try:
                model = catalog[entry["type"]](params)
            except ValueError as exc:
                raise ValueError(f"{path}: {exc}") from exc
            if model.power and point not in meters:
                raise ValueError(f"{path}: expected an existing metering point")
            if not model.power and "meter" in entry:
                raise ValueError(f"{path}: component has no electrical port")
            models[path] = (point, model)

    def resolve(endpoint):
        return public.get(endpoint, endpoint)

    def connect(signals, prefix=""):
        for target, source in signals.items():
            target = resolve(prefix + target)
            if target in links:
                raise ValueError(f"{target}: multiple signal writers")
            links[target] = resolve(prefix + source)

    add(config.get("components", {}))
    connect(config.get("signals", {}))
    inputs, outputs, defaults = {}, {}, {}
    for name, (_, model) in models.items():
        for key, (port, default) in model.inputs.items():
            endpoint = f"{name}.{key}"
            inputs[endpoint] = port
            if default is not None:
                defaults[endpoint] = port.check(default, endpoint)
        outputs.update({f"{name}.{key}": port for key, port in model.outputs.items()})
    for meter in meters:
        outputs[f"meter/{meter}.power"] = POWER
        for key in ("import", "export"):
            outputs[f"meter/{meter}.{key}"] = ENERGY

    feeder = compile_feeder(config["feeder"], meters) if "feeder" in config else None
    if feeder or any("reactive" in device.outputs for _, device in models.values()):
        outputs.update({f"meter/{meter}.reactive": REACTIVE_POWER for meter in meters})
    if feeder:
        outputs.update(feeder.ports())

    for alias, endpoint in public.items():
        if endpoint not in inputs and endpoint not in outputs:
            raise ValueError(f"{alias}: unknown subsystem port {endpoint}")

    deferred = frozenset(
        f"{name}.{key}" for name, (_, model) in models.items() for key in model.deferred
    )
    if deferred - inputs.keys():
        raise ValueError(f"unknown deferred inputs: {sorted(deferred - inputs.keys())}")
    graph = TopologicalSorter()
    for name in models:
        graph.add(name)
    for target, source in links.items():
        if target not in inputs or source not in outputs:
            raise ValueError(f"invalid signal connection {source} -> {target}")
        if inputs[target].unit != outputs[source].unit:
            raise ValueError(f"incompatible signal units: {source} -> {target}")
        if target not in deferred:
            if source.startswith(("meter/", "grid/", "branch/")):
                raise ValueError(f"{target}: completed meter or feeder signals require a delay")
            graph.add(target.rsplit(".", 1)[0], source.rsplit(".", 1)[0])
    try:
        order = tuple(graph.static_order())
    except CycleError as exc:
        raise ValueError(f"same-interval signal cycle: {exc.args[1]}") from exc

    voltage_inputs = {resolve(key): bus for key, bus in config.get("voltage_inputs", {}).items()}
    for key, bus in voltage_inputs.items():
        if not feeder or key not in inputs or inputs[key].unit != "pu" or key in links or key in deferred:
            raise ValueError(f"{key}: coupled voltage requires an unconnected per-unit input and a feeder")
        if bus not in ("slack", *feeder.order):
            raise ValueError(f"{key}: unknown feeder bus {bus}")
    exposed, writers = {}, set(links) | voltage_inputs.keys()
    for name, entry in config.get("expose", {}).items():
        fields(entry, "source access gateway telemetry_delay telemetry_availability", ("source", "access"))
        source = resolve(entry["source"])
        access = entry["access"]
        if access == "read" and source in outputs:
            pass
        elif access == "write" and source in defaults and source not in writers:
            writers.add(source)
        else:
            raise ValueError(f"{name}: invalid EMS access or conflicting writer for {source}")
        exposed[ident(name)] = entry | {"source": source}

    def gateway(spec):
        fields(spec, "delay telemetry_delay expiry ordering")
        resolved = {"delay": 0, "telemetry_delay": 0, "expiry": 1} | spec
        if resolved.get("ordering", "arrival") not in ("arrival", "latest", "fifo"):
            raise ValueError("gateway ordering must be arrival, latest or fifo")
        for key in ("delay", "telemetry_delay", "expiry"):
            if type(resolved[key]) is not int or resolved[key] < int(key == "expiry"):
                raise ValueError(f"gateway {key}: invalid interval count")
        return resolved

    gate = gateway(config.get("gateway", {}))
    gateways = {"default": gate}
    for name, spec in config.get("gateways", {}).items():
        if ident(name) == "default":
            raise ValueError("set the default gateway through the gateway field")
        gateways[name] = gateway(spec)
    for name, channel in exposed.items():
        if channel.get("gateway", "default") not in gateways:
            raise ValueError(f"{name}: unknown gateway")
        if "telemetry_delay" in channel and (channel["access"] != "read" or
                type(channel["telemetry_delay"]) is not int or channel["telemetry_delay"] < 0):
            raise ValueError(f"{name}: telemetry_delay requires a read channel and a nonnegative integer")
        if "telemetry_availability" in channel and (channel["access"] != "read" or
                channel["telemetry_availability"] not in ("delivery", "acquisition_and_delivery")):
            raise ValueError(f"{name}: invalid read-channel availability policy")
    optional = frozenset(
        f"{name}.{key}" for name, (_, model) in models.items()
        for key in getattr(model, "optional", ())
    )
    forecasts = config.get("forecasts", {})
    for name, spec in forecasts.items():
        ident(name)
        fields(spec, "unit horizon", ("unit", "horizon"))
        if not isinstance(spec["unit"], str) or not spec["unit"].strip():
            raise ValueError(f"{name}: expected a forecast unit")
        if type(spec["horizon"]) is not int or not 1 <= spec["horizon"] <= 10_000:
            raise ValueError(f"{name}: forecast horizon must be between 1 and 10,000 intervals")
    return Installation(models, meters, exposed, inputs, outputs, links, order,
                        defaults, optional, gate, forecasts, public, deferred, feeder, gateways, voltage_inputs)
