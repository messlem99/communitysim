# Balanced Radial Feeder Verification

The verification compares the simulator's backward-forward sweep with pandapower's Newton–Raphson solution of the same network. Three reference feeders exercise progressively larger radial topologies. Separate analytical cases test branch quantities against closed-form solutions. The annual runs measure execution time and process memory under declared workloads.

| Network | Reference data | Purpose |
| --- | --- | --- |
| 33-bus distribution feeder | pandapower 3.3.2 `case33bw` | Standard Baran–Wu distribution reference |
| 69-bus distribution feeder | MATPOWER `case69` | Independent topology based on a portion of the PG&E distribution system |
| 141-bus distribution feeder | MATPOWER `case141` | Larger radial topology based on the Caracas case |
| 3-bus and 1,000-bus stars | Closed-form series branches with independent PQ loads | Verify voltage, current, slack exchange and loss equations |
| 500-bus and 1,000-bus binary trees | Deterministic 15-minute synthetic demand | Measure complete annual time-series execution |

[Pandapower test networks](https://github.com/e2nIEE/pandapower/blob/v3.3.2/pandapower/networks/power_system_test_cases.py) · [Pinned 69-bus case](https://github.com/MATPOWER/matpower/blob/b6c85b0323d20fb801cab3377c803a285d730847/data/case69.m) · [Pinned 141-bus case](https://github.com/MATPOWER/matpower/blob/b6c85b0323d20fb801cab3377c803a285d730847/data/case141.m)

## Align the models

The converter reads energized branches, the external slack bus, series resistances and reactances, and the bus loads. It requires a connected tree at a common voltage base with zero shunt admittance. The 69-bus file provides kW and kvar directly. The 141-bus file provides kVA and a power factor of 0.85, which the reader converts to kW and kvar using the published equations. Both MATPOWER files are checked against pinned SHA-256 values before parsing. [MATPOWER reader](matpower.py) · [Reference solver](feeder.py)

Let $`V_b`$ be the line-to-line reference voltage in kV and $`S_b`$ the three-phase power base in MVA. The base impedance is

```math
Z_b=\frac{V_b^2}{S_b},\qquad
z_{\mathrm{pu}}=\frac{L(R'+jX')}{nZ_b},
```

where $`L`$ is line length, $`n`$ counts parallel circuits, and $`R'`$ and $`X'`$ are the series quantities in Ω/km. Convert pandapower line current in kA to per unit using $`I_b=S_b/(\sqrt{3}V_b)`$. For current $`I_{ij}`$ and series impedance $`Z_{ij}`$ in per unit, branch losses in kW and kvar are the real and imaginary parts of $`|I_{ij}|^2 Z_{ij}S_b`$ with the power base expressed in kVA. [Sweep equations](../engine/models.md#radial-feeder)

## Cross-solver results

Each feeder is tested at 50%, 100%, and 130% of nominal load, at raised and lowered slack voltage, with remote injection, and with net export. Active and reactive loads scale together. The raised-slack case uses 1.04 p.u. and nominal load. The lowered-slack case uses 0.97 p.u. and 80% load. The remote case applies −1.5 times nominal load to the last twelve buses of the breadth-first traversal. The net-export case applies a −0.75 multiplier at every load.

The sweep runs to a $`10^{-12}`$ p.u. maximum voltage update. The reference solver runs to a $`10^{-9}`$ MVA mismatch with a 60-iteration limit. Each voltage and branch-current comparison has a $`10^{-8}`$ p.u. absolute threshold. Each slack-power and branch-loss comparison has a $`10^{-4}`$ kW or kvar threshold. The table gives worst absolute errors across the seven operating points per feeder.

| Buses | Voltage (p.u.) | Slack $`P`$ (kW) | Slack $`Q`$ (kvar) | Current (p.u.) | Branch $`P`$ loss (kW) | Branch $`Q`$ loss (kvar) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 33 | $`2.36\times10^{-10}`$ | $`6.19\times10^{-6}`$ | $`4.32\times10^{-6}`$ | $`8.42\times10^{-10}`$ | $`1.03\times10^{-7}`$ | $`8.93\times10^{-8}`$ |
| 69 | $`4.43\times10^{-11}`$ | $`1.26\times10^{-6}`$ | $`5.64\times10^{-7}`$ | $`1.47\times10^{-10}`$ | $`3.03\times10^{-8}`$ | $`1.02\times10^{-8}`$ |
| 141 | $`1.49\times10^{-10}`$ | $`1.82\times10^{-5}`$ | $`1.06\times10^{-5}`$ | $`2.17\times10^{-9}`$ | $`5.76\times10^{-7}`$ | $`4.08\times10^{-7}`$ |

All 21 operating points pass. The comparison establishes numerical agreement for balanced, radial, steady-state AC networks with series impedances and fixed PQ inputs. Phase imbalance is evaluated with a phase-resolved network representation and quantities recorded per phase.

| Buses | Sweep iterations | Reference iterations | Median sweep (ms) | Median reference call (ms) | Combined process peak RSS (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 33 | 9–13 | 3–4 | 0.211 | 18.187 | 200.24 |
| 69 | 9–14 | 3–4 | 0.427 | 18.678 | 200.89 |
| 141 | 8–12 | 3–4 | 0.834 | 19.707 | 201.89 |

Sweep timing covers only the solve on a compiled feeder. Reference timing covers the complete `runpp` call with numba disabled. Process peak RSS includes both implementations, imported libraries, and preceding cases when running the suite in one process. These measurements describe the calls shown. To isolate one network's process memory, run that network in a fresh process with `--case`.

## Analytical cases

For a single receiving branch with fixed complex load $`P+jQ`$, set $`u=|V|^2`$. The branch equation gives

```math
u^2+\left(2(RP+XQ)-|V_s|^2\right)u+|Z|^2(P^2+Q^2)=0.
```

The reference uses the larger positive root. Current magnitude is $`\sqrt{(P^2+Q^2)/u}`$, and the slack supplies the sum of receiving-end powers plus their series losses. Every branch in the star can therefore be solved in closed form. The 3-bus star includes both consuming and exporting branches. The 1,000-bus star repeats alternating imports and exports. Both converge in five sweeps. The maximum voltage or current error is approximately $`1.05\times10^{-16}`$ p.u. The maximum power errors are $`1.22\times10^{-12}`$ kW or kvar for three buses and $`5.53\times10^{-10}`$ kW or kvar for 1,000 buses. [Analytical check](scale.py)

## Annual time-series results

The workload builds a binary tree, connects one load and meter per non-slack bus, and drives the loads through a shared profile with daily and annual variation. Each run advances every interval through input binding, component evaluation, metering, and the feeder solve. The runner consumes interval outputs as they are generated and keeps minimum bus voltage and integrated slack import. Full trace retention, branch-output recording, external controller requests and settlement are outside this timed workload.

| Buses | 15-minute intervals | Bus-interval evaluations | Compile (s) | Simulation (s) | Intervals/s | Peak RSS (MiB) | Minimum voltage (p.u.) | Slack import (kWh) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 500 | 35,040 | 17,520,000 | 0.055 | 79.75 | 439.39 | 22.24 | 0.999880 | 43,715,030.49 |
| 1,000 | 35,040 | 35,040,000 | 0.075 | 172.75 | 202.84 | 24.29 | 0.999757 | 87,523,066.53 |

Measurements use Linux x86-64, Python 3.12.14 and AMD EPYC 9V74, with a single simulation thread per run. Both annual runs execute in separate processes on the same host. Wall time depends on profile variation, feeder topology, solver tolerance, and which outputs are retained. The bench uses a single shared input series. Experiments with many distinct profiles budget separately for those input arrays.

## Reproduce

```sh
python -m pip install pandapower==3.3.2
python -m field.feeder --case all > feeder-reference.json
python -m field.scale --buses 3
python -m field.scale --buses 1000
python -m field.scale --buses 500 --annual > feeder-year-500.json
python -m field.scale --buses 1000 --annual > feeder-year-1000.json
```

The cross-solver report records source references, operating conditions, maximum errors, iteration counts and wall-clock measurements. The annual reports include the platform, interval count, process peak memory, and aggregate outputs. For measured or published profiles, preserve the original interval timestamps and bind the profile to the modeled input. Treat any reduction to a balanced radial representation as part of the stated experiment. [SimBench profiles](https://simbench.de/en/) · [Input formats](../docs/configuration.md#input-series) · [Verification workflow](../.github/workflows/verify.yml)
