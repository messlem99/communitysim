"""Load two pinned radial MATPOWER cases into the benchmark reference solver."""

from math import sqrt
from re import search

from .cases import source


BASE = "https://raw.githubusercontent.com/MATPOWER/matpower/b6c85b0323d20fb801cab3377c803a285d730847/data/"
SOURCES = {
    "case69.m": (BASE + "case69.m", "7bbdc8c39394eb6c924a64cad49d528bc8e99061823eb0f4a42b22da5c146a2c"),
    "case141.m": (BASE + "case141.m", "613c313b92629160c5f250e28bd33b22df316c81a8c6507f5958b3d23fe1c88e"),
}


def reference(pp, name, cache):
    filename = name + ".m"
    data = source(cache, filename, SOURCES).decode()
    text = "\n".join(line.partition("%")[0] for line in data.splitlines())
    base = float(search(r"mpc\.baseMVA\s*=\s*(\d+(?:\.\d+)?)", text)[1])

    def matrix(key):
        matrix_text = search(r"mpc\." + key + r"\s*=\s*\[([^]]+)\]", text)[1]
        return [list(map(float, row.split())) for row in matrix_text.split(";") if row.strip()]

    buses = matrix("bus")
    voltage = buses[0][9]
    net = pp.create_empty_network(sn_mva=base)
    for bus, kind, p, q, gs, bs, _, vm, va, kv, *_ in buses:
        if kv != voltage or gs or bs or kind not in (1, 3) or va:
            raise ValueError(f"{name}: expected one voltage base, zero shunts, and PQ or reference buses")
        bus = pp.create_bus(net, vn_kv=kv, index=int(bus))
        if kind == 3:
            pp.create_ext_grid(net, bus, vm_pu=vm)
        if p or q:
            if name == "case141":
                p, q = p * .85, p * sqrt(1 - .85**2)
            pp.create_load(net, bus, p_mw=p / 1000, q_mvar=q / 1000)
    for a, b, r, x, shunt, _, _, _, tap, shift, active, *_ in matrix("branch"):
        if not active:
            continue
        if shunt or tap or shift:
            raise ValueError(f"{name}: a branch is outside the series-only feeder representation")
        pp.create_line_from_parameters(net, int(a), int(b), length_km=1, r_ohm_per_km=r,
                                       x_ohm_per_km=x, c_nf_per_km=0, max_i_ka=10)
    if len(net.ext_grid) != 1:
        raise ValueError(f"{name}: expected one slack")
    return net, {"url": SOURCES[filename][0], "sha256": SOURCES[filename][1]}
