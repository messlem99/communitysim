# Two-Plug Charging Station

The EPFL measurements cover two CCS plugs at a 172.5 kW charging station in southwestern Switzerland. The station shares capacity equally when both vehicles need at least half the available power, and transfers an unused share to the other vehicle. The model uses the published allocation and station rating, with no parameter fit. The replay covers all 44,640 minutes of May 2023 in the station's local time zone. [EPFL dataset and measurement definitions](https://github.com/DESL-EPFL/Level-3-EV-charging-dataset/tree/680bc3bb751f86a47db32a5641f09dcfa079caae)

```mermaid
flowchart LR
    R1[CCS1 vehicle request] --> C[172.5 kW shared allocation]
    R2[CCS2 vehicle request] --> C
    C --> P1[CCS1 charging model]
    C --> P2[CCS2 charging model]
    P1 --> S[Combined CCS AC power]
    P2 --> S
```

**Figure 1.** The model in Figure 1 predicts combined CCS power by adding the two simulated plug outputs. The reference is the sum of the two published AC channels. It covers the monitored CCS plugs, with no separate station mains reading or other connector loads in the comparison.

The vehicle requests and connected sessions drive the simulation. The observed AC power is compared at one-minute intervals from a separate outcome file. Each plug uses a nonbinding energy accumulator so that uncertain vehicle capacity and initial state of charge cannot constrain the predicted power. The meter comparison treats each timestamp as the start of the corresponding one-minute sample. The study also evaluates only the minutes when at least one CCS session is connected, and the subset when both are connected. This keeps idle periods from dominating the charging verdict.

| Signal and operating period | Compared minutes | RMSE |
| --- | ---: | ---: |
| CCS1, all minutes | 44,640 | 5.54 kW |
| CCS2, all minutes | 44,640 | 3.76 kW |
| Combined CCS, all minutes | 44,640 | 6.76 kW |
| CCS1, connected | 2,723 | 22.43 kW |
| CCS2, connected | 2,327 | 16.45 kW |
| Combined CCS, either connected | 4,460 | 21.39 kW |
| Combined CCS, both connected | 590 | 22.57 kW |

**Table 1.** The 10 kW study screen is met over the calendar month. As the operating periods in Table 1 show, the model exceeds it during charging, including during simultaneous sessions. The request and allocation model can represent sharing of a common power limit. The largest combined-power error was 171.53 kW. At that sample, the model predicted 172.50 kW and the two recorded AC channels totaled 0.97 kW.

```sh
python -m pip install '.[validation]'
python -m field.charging_site --output out/charging-site > charging-site.json
```

The runner validates the source hash and exports the simulation inputs, the outcomes, and the evidence manifest. It records a failed study screen with exit status 1. Use `energy-workspace evidence out/charging-site/window-1/evidence.json` to reproduce the interval-aligned comparison. The script report includes the additional operating-period screens. [Study implementation](charging_site.py)

## Startup timing on a held-out month

The allocator can delay charging after a new session begins and redistribute unused power to the other plug. The calibration evaluates a single shared delay from 0 to 240 seconds in 5-second increments. It selects the delay with the lowest squared error across the two AC channels in April 2023 when either plug is connected. The optimum is 85 seconds. June is evaluated separately with that fixed delay and with immediate startup, using the same vehicle requests in both runs.

| June period | Compared minutes | Immediate startup | 85-second startup |
| --- | ---: | ---: | ---: |
| All minutes | 43,200 | 7.00 kW | 7.67 kW |
| Either plug connected | 5,529 | 19.57 kW | 21.44 kW |
| Both plugs connected | 592 | 19.31 kW | 17.80 kW |

**Table 2.** As Table 2 shows, the fixed delay improves prediction when both vehicles are connected and worsens prediction over all charging periods. Both configurations exceed the 10 kW screen during operation. The allocator's default remains immediate startup.

```sh
python -m field.charging_site --month 6 --output out/charging-june-reference > june-reference.json
python -m field.charging_site --calibrated --output out/charging-june-calibrated > june-calibrated.json
```
