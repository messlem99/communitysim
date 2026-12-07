# Evidence Qualification

Field qualification runs a configured simulation from initial conditions, schedules, and external inputs. It opens the observed outcomes after execution. Each reference value is compared at the signal's declared observation time. For a state reported at interval end, the outcome time must be the interval end. A missing sample yields an inconclusive verdict. Reference data and experiment files are pinned by SHA-256.

| Case | Required evidence | Comparison keys |
| --- | --- | --- |
| STREAM | Battery dispatch schedule, initial energy, duration, operating limits, and independent measured power and stored energy | `battery_power`, `stored_energy` |
| Dingle | Meter boundaries, installed equipment and operating inputs, and independently measured meter power | `meter_power` |
| ATE | The published tariff, metering and eligibility rules, evaluation window, and a published settlement total | `settlement_total` |

These case names select assessment requirements for an evidence manifest.

## Evidence Manifest

Run `energy-workspace evidence manifest.json` or `python main.py evidence manifest.json`. Supply the following manifest entries.

| Entry | Value |
| --- | --- |
| `case` | `stream`, `dingle`, or `ate` |
| `source`, `conditions` | Dataset and publication identifier, installation and instrument details, operating conditions, timestamp convention, and basis for the tolerance |
| `experiment` | Object with a relative `file` and its hexadecimal `sha256`. The experiment uses a scheduled controller. |
| `observations` | For trace comparisons, a separate `file` and `sha256`. This is a CSV with a timezone-aware `time` column and numerical outcome columns in simulator units. |
| `window` | Half-open range of interval indexes selected independently of the results |
| `comparisons` | Map from comparison name to a confirmed signal path, outcome column, and `max_error`. For economic totals, use `mode: "settlement"` and the independently published `expected` number instead of a column. |

For Dingle, bind gross demand, device availability, weather and controller inputs as applicable. Keep the meter trace separate. A meter trace that already includes controlled equipment cannot serve as uncontrolled demand alongside a simulation of that same equipment. For battery state expressed as state of charge, convert it using the independently documented energy basis and account for the uncertainty in that conversion.

For ATE, compare the complete settlement period under matching rules and identify the currency, period and cost basis. A published monetary total provides a reference for accounting only under those assumptions. Any fitting or calibration belongs outside the held-out window.

## Controller Defect Campaign

Run `energy-workspace campaign --summary` for the verdicts or omit `--summary` to retain every trace. The campaign builds its configurations in memory and needs no input datasets. It compares a defined reference controller with one seeded defect per case. Each detector checks an independently calculated requirement.

| Defect | Evidence | Reference to mutated |
| --- | --- | --- |
| Stale telemetry reused | Requests issued with a reading outside the permitted age | 0 to 2 |
| Reversed battery sign | First interval battery power | −2 to +2 kW |
| Derating ignored | Flexibility delivered across 100 sites | 25 to 0 kWh |
| Dispatch fails after outage | Battery power on the restored interval | −2 to 0 kW |
| EV departure ignored | Energy before disconnection | 3 to 1 kWh |
| Recovery demand scheduled at the higher tariff | Cost of restoring 1 kWh | 0.10 to 0.60 currency units |
| Depletion counted as savings | Stored energy remaining at the end | 5 to 1 kWh, with an adjusted cost increase of 2 and zero cash-flow change |

The cases measure detection of these seven changes on the specified models. They provide no estimate of the prevalence of defects in other implementations. See the [campaign implementation](../engine/campaign.py).

## Installation Measurement Packages

Use `case: "installation"` for a configured installation. Include a `meter_power` comparison and add observable equipment and network quantities appropriate to the acceptance scope, such as battery power, stored energy, charger power, room temperature, and bus voltage. Each trace comparison declares its simulator `unit` and threshold `max_error`. Select `statistic: "absolute_max"`, `"rmse"`, or `"absolute_bias"`. The report includes all three quantities, with bias signed as simulated minus observed, and identifies the worst timestamp. An optional comparison `window` selects a half-open interval range within the experiment's held-out window.

For each referenced forcing file, include a `file` and `sha256` object in `forcing`, with paths relative to the manifest. Choose the scoring windows and tolerances before evaluation. Record command timing, initial conditions, operating modes, losses between the modeled and measured boundaries, and instrumentation details in `conditions`. A missing timestamp or an empty observation cell yields an inconclusive trace verdict. The [charging station replay](charging-site.md) produces a complete package from public measurements.
