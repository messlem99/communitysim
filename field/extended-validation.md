# Measured equipment and closed-loop experiments

## EV charging station

The EPFL level-3 dataset supplies vehicle DC power requests, station limits and measured AC input. The replay uses the first two weeks of the pinned workbook in source local time, from 12 April through 25 April 2022. It drives the EV component with the request and a station cap of 172.5 kW without using measured AC input to choose the dispatch. The accumulator is sized to stay clear of its energy constraint, isolating the command-to-power calculation. The published AC meter is the outcome reference. [EPFL dataset](https://github.com/DESL-EPFL/Level-3-EV-charging-dataset/tree/680bc3bb751f86a47db32a5641f09dcfa079caae)

| Quantity | Observed |
| --- | ---: |
| Contiguous sessions across both plugs | 99 |
| One-minute samples | 3,076 |
| Cap-limited samples | 261 |
| RMSE | 19.60 kW |
| Mean absolute error | 9.15 kW |
| Mean simulated minus measured power | +9.11 kW |
| Maximum absolute error | 169.83 kW |
| 10 kW RMSE screen | Failed |

The replay quantifies the error of predicting station AC draw from the request and cap alone. Per-session results include metered and modeled AC energy, RMSE and the number of capped samples. Run `python -m field.ev` with the validation extra. The command writes JSON to stdout and reports the failed screen with exit status 1.

## Hydronic heating and room response

The Ecodan open monitoring dataset supplies flow, leaving and return water temperatures, outdoor temperature and measured room temperature. Water-side heat is derived from volumetric flow and the measured temperature difference. A first-order room model is fitted to 192 quarter-hour samples and evaluated over the following 96 samples using the fixed coefficients and the measured initial room temperature. The two sets contain 103 and 93 positive heat inputs, respectively. [Pinned Ecodan monitoring export](https://github.com/i-HEATPUMP/ecodan-data-explorer-demo/tree/2fcc1f62cf2e4f241f5c256e566a77df74abb189)

| Quantity | Observed |
| --- | ---: |
| Thermal conductance | 0.2105 kW/K |
| Effective heat capacity | 5.133 kWh/K |
| Fitted background heat | 0.4083 kW |
| Held-out room temperature RMSE | 0.557 °C |
| Held-out maximum absolute error | 0.960 °C |
| 1 °C held-out RMSE screen | Passed |

This comparison evaluates room temperature response to measured hydronic heat delivery. Run `python -m field.thermal` to reproduce the fit and obtain the held-out trajectory.

## Closed-loop operation with EMHASS

The adapter calls the EMHASS 0.20.0 optimizer at each decision, supplies the observed stored energy and available forecasts, and applies the first battery dispatch. Toward the end of the run the available horizon contracts to the remaining intervals. The reference holds the battery idle. Both use the same load, tariffs and initial stored energy. [EMHASS 0.20.0](https://pypi.org/project/emhass/0.20.0/)

| Outcome | Idle | EMHASS |
| --- | ---: | ---: |
| Operating cost | 2.4185 | 1.3819 |
| Terminal stored energy | 4.000 kWh | 4.000 kWh |
| Terminal energy and operating cost assessments | Both pass | Both pass |

Reproduce the 11 decisions with `python -m pip install emhass==0.20.0` in a separate environment with the project installed, then run `python -m field.emhass_study`. The output directory contains the archived comparison runs.

## Persistent simulation benchmark

The runs include 12 distinct forcing series, six scheduled gateways, six battery inverters, a rules controller, power flow, interval settlement and three assessments. The archive retains interval rows and settlement records. Peak resident memory and elapsed time are per execution, including archive creation, and vary with the machine and storage.

| Feeder | Intervals | Elapsed | Peak resident memory | Archive size | Assessments |
| --- | ---: | ---: | ---: | ---: | --- |
| 500 buses | 35,040 | 307.2 s | 66.3 MiB | 4.30 GB | All pass |
| 1,000 buses | 96 | 2.07 s | 31.2 MiB | 26.9 MB | All pass |

Use `python -m field.workflow_benchmark --buses 500 --intervals 35040` for the annual case or set `--buses 1000 --intervals 96` for the wider case.
