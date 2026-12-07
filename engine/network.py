"""Balanced radial steady-state AC power flow with fixed PQ loads."""

from dataclasses import dataclass

from .models import Port


VOLTAGE = Port("pu", 0)
POWER = Port("kW")
REACTIVE = Port("kvar")
CURRENT = Port("pu", 0)


@dataclass(frozen=True)
class Feeder:
    base: float
    slack: float
    branches: dict
    order: tuple
    meters: dict
    tolerance: float
    iterations: int
    branch_outputs: bool = False
    coupling_iterations: int = 50
    coupling_tolerance: float = 1e-8
    coupling_relaxation: float = .6

    def ports(self):
        outputs = {f"grid/{bus}.voltage": VOLTAGE for bus in ("slack", *self.order)} | {
            "grid/slack.power": POWER, "grid/slack.reactive": REACTIVE,
        }
        if self.branch_outputs:
            for bus in self.order:
                outputs.update({f"branch/{bus}.current": CURRENT, f"branch/{bus}.loss": POWER,
                                f"branch/{bus}.reactive_loss": REACTIVE})
        return outputs

    def solve(self, powers, *, reactive=None, diagnostics=None):
        voltages = dict.fromkeys(("slack", *self.order), complex(self.slack))
        demand = dict.fromkeys(voltages, 0j)
        for meter, (bus, ratio) in self.meters.items():
            power = powers[meter] / self.base
            demand[bus] += complex(power, reactive[meter] / self.base if reactive is not None else power * ratio)
        for iteration in range(1, self.iterations + 1):
            if min(map(abs, voltages.values())) < 1e-8:
                raise ValueError("feeder voltage collapsed before convergence")
            current = {bus: (demand[bus] / voltage).conjugate()
                       for bus, voltage in voltages.items()}
            for bus in reversed(self.order):
                parent, _ = self.branches[bus]
                current[parent] += current[bus]
            updated = {"slack": complex(self.slack)}
            for bus in self.order:
                parent, impedance = self.branches[bus]
                updated[bus] = updated[parent] - impedance * current[bus]
            change = max(abs(updated[bus] - voltages[bus]) for bus in updated)
            voltages = updated
            if change <= self.tolerance:
                supply = self.slack * current["slack"].conjugate() * self.base
                if diagnostics is not None:
                    diagnostics.update(iterations=iteration, voltage_update_pu=change)
                outputs = {f"grid/{bus}.voltage": abs(v) for bus, v in voltages.items()} | {
                    "grid/slack.power": supply.real, "grid/slack.reactive": supply.imag,
                }
                if self.branch_outputs:
                    for bus in self.order:
                        magnitude = abs(current[bus])
                        loss = magnitude**2 * self.branches[bus][1] * self.base
                        outputs.update({f"branch/{bus}.current": magnitude,
                                        f"branch/{bus}.loss": loss.real,
                                        f"branch/{bus}.reactive_loss": loss.imag})
                return outputs
        raise ValueError("radial power flow failed to converge")


def compile_feeder(config, meters):
    from .compiler import fields, ident

    fields(config, "base_kva slack_pu branches meters tolerance iterations branch_outputs coupling_iterations coupling_tolerance coupling_relaxation",
           ("base_kva", "branches", "meters"))
    base = Port("kVA", 1e-9).check(config["base_kva"], "base_kva")
    slack = Port("pu", 1e-8).check(config.get("slack_pu", 1), "slack_pu")
    tolerance = Port("pu", 1e-12, 0.001).check(config.get("tolerance", 1e-8), "tolerance")
    iterations = config.get("iterations", 100)
    diagnostic_ports = config.get("branch_outputs", False)
    if type(diagnostic_ports) is not bool:
        raise ValueError("branch_outputs must be a boolean")
    if type(iterations) is not int or not 1 <= iterations <= 1000:
        raise ValueError("feeder iterations must be between 1 and 1000")
    branches = {}
    children = {}
    for bus, branch in config["branches"].items():
        fields(branch, "parent resistance reactance", ("parent", "resistance", "reactance"))
        if ident(bus) == "slack":
            raise ValueError("slack cannot be a branch destination")
        parent = ident(branch["parent"])
        r, x = [Port("pu", 0).check(branch[key], f"{bus}.{key}")
                for key in ("resistance", "reactance")]
        branches[bus] = (parent, complex(r, x))
        children.setdefault(parent, []).append(bus)
    order = ["slack"]
    for bus in order:
        order.extend(children.get(bus, ()))
    if len(order) != len(branches) + 1:
        raise ValueError("every feeder bus must connect radially to slack")
    binding = config["meters"]
    if binding.keys() != meters.keys():
        raise ValueError("feeder requires a bus binding for every meter")
    points = {}
    for meter, connection in binding.items():
        fields(connection, "bus reactive_ratio", ("bus",))
        if connection["bus"] not in order:
            raise ValueError(f"{meter}: unknown feeder bus")
        points[meter] = (connection["bus"], Port("kvar/kW").check(
            connection.get("reactive_ratio", 0), meter))
    coupled_iterations = config.get("coupling_iterations", 50)
    if type(coupled_iterations) is not int or not 1 <= coupled_iterations <= 1000:
        raise ValueError("coupling_iterations must be an integer from 1 to 1000")
    coupled_tol = Port("pu", 1e-12, .001).check(config.get("coupling_tolerance", 1e-8), "coupling_tolerance")
    relaxation = Port("1", 1e-6, 1).check(config.get("coupling_relaxation", .6), "coupling_relaxation")
    return Feeder(base, slack, branches, tuple(order[1:]), points, tolerance, iterations,
                  diagnostic_ports, coupled_iterations, coupled_tol, relaxation)
