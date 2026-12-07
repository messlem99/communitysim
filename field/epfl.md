# EPFL Campus Battery Installation

This study compares supervised active-power setpoints with measured AC power for the battery energy storage system connected to the EPFL campus 20 kV distribution network. The public dataset contains five setpoint changes and an idle capture. Results cover the AC side of the battery transformer and the stated operating points. [Measurement setup and data files](https://github.com/DESL-EPFL/Point-on-wave-Data-of-EPFL-campus-Distribution-Network/tree/048fe92d4a58fd728d7b41c8a084f52a7b09b96e)

## Installation and signals

The source describes a 560 kWh lithium titanate battery with nine DC racks, a four-quadrant 720 kVA converter, and a 0.3/21 kV, 630 kVA transformer. A workstation issues active and reactive setpoints to the converter over Modbus TCP. Voltage is measured at the campus substation busbar. Current is measured on the branch that connects the battery transformer. The measured branch power therefore represents the AC connection, which includes the effect of the transformer. [Experimental setup](https://github.com/DESL-EPFL/Point-on-wave-Data-of-EPFL-campus-Distribution-Network/tree/048fe92d4a58fd728d7b41c8a084f52a7b09b96e#the-experimental-setup) · [Associated feeder dispatch study](https://arxiv.org/abs/1602.02265)

```mermaid
flowchart LR
    W[Setpoint workstation] -. Modbus TCP .-> C[Four-quadrant converter]
    B[560 kWh battery racks] --- C
    C --- T[Battery transformer]
    T --- I[Branch current measurement]
    I --- N[20 kV substation busbar]
    N --- V[Busbar voltage measurement]
```

**Figure 1.** Measurement boundary at the substation. The current and voltage channels pair by phase to reconstruct active power at the battery branch.

| Quantity | Value used |
| --- | --- |
| Signals | `V1`, `V2`, `V3` and `ic1`, `ic2`, `ic3` |
| Publisher's transducer multipliers | 3,500 for voltage and 3.1 for battery-branch current |
| Sample spacing and capture length | 20 μs and 2 s, giving 100,000 samples per channel |
| Power averaging | Non-overlapping 1,000-sample windows at nominal 50 Hz |
| Assessment windows | $`[0.10, 0.30)`$ s and $`[1.80, 2.00)`$ s from each capture start |
| Setpoint range | From −500 to +500 kW in the simulator's import-positive convention |
| Comparison rule | Absolute error of at most 25 kW per window, equal to 5% of the largest commanded magnitude |

## Reconstruct measured active power

With recorded phase voltages $`v_{\phi,n}`$ and branch currents $`i_{\phi,n}`$, the simulator's import-positive measured power in window $`W`$ is

```math
\bar P_W=-\frac{3500\cdot3.1}{1000|W|}\sum_{n\in W}\sum_{\phi=1}^{3} v_{\phi,n} i_{\phi,n}.
```

The publisher uses positive power for injection. The leading minus sign converts the synchronized waveform product to positive power for import. The denominator converts watts to kW and takes the arithmetic mean. This calculation uses all three simultaneous waveform products, with no phase-balance assumption or fit to the setpoint outcomes.

The two 200 ms windows each contain ten nominal line cycles. A published before or after setpoint drives the corresponding simulator snapshot. The simple Battery model is configured with the stated 560 kWh capacity, a non-binding 50% initial energy and symmetric 500 kW limits at the test envelope. The default efficiencies of one keep energy bookkeeping neutral for these short snapshots. The model inputs are fixed by the study definitions. Waveform power is used solely in the assessment. The snapshots are indexed in one run for reporting convenience. Their simulator timestamps are synthetic indexes and have no relationship to command or measurement timestamps at EPFL.

The fixed 25 kW threshold defines agreement for this study. Manufacturer acceptance and statistical confidence would use separate criteria. The cycle range reported for each window describes short-window variability. Transducer accuracy classes are available in the source description, while a complete measurement uncertainty budget would also need calibration, phase, synchronization and aggregation contributions. [Transducer description](https://github.com/DESL-EPFL/Point-on-wave-Data-of-EPFL-campus-Distribution-Network/tree/048fe92d4a58fd728d7b41c8a084f52a7b09b96e#the-sensing-infrastructure) · [Reconstruction and assessment](epfl.py)

## Results

All values below are kW in the simulator's import-positive convention. In this convention negative values are battery export and positive values are battery import. Simulation output equals the specified endpoint in each window because energy constraints remain inactive. The signed error is simulation minus measurement.

| Capture, early → late setpoint | Early measured | Late measured | Early error | Late error | Windows within bound |
| --- | ---: | ---: | ---: | ---: | ---: |
| Idle, 0 → 0 | −11.91 | −14.37 | +11.91 | +14.37 | 2/2 |
| Discharge, 0 → −200 | −24.03 | −222.66 | +24.03 | +22.66 | 2/2 |
| Charge, 0 → +200 | +3.25 | +204.65 | −3.25 | −4.65 | 2/2 |
| Discharge, 0 → −500 | +0.61 | −488.84 | −0.61 | −11.16 | 2/2 |
| Charge, 0 → +500 | −26.54 | +452.88 | **+26.54** | **+47.12** | 0/2 |
| Reversal, +500 → −500 | +477.65 | −505.49 | +22.35 | +5.49 | 2/2 |

<img src="./epfl.svg" width="100%" alt="Signed errors from two observation windows per EPFL capture. Only the two windows of the zero-to-500-kW charging capture fall outside the 25 kW bounds.">

**Figure 2.** Signed AC power errors at the two fixed windows. The shaded region is the declared acceptance range. Both windows in the 500 kW charging capture exceed the upper bound.

For the 500 kW charging case, the late window has cycle averages of 451.84 to 454.49 kW. Their spread is much smaller than the 47.12 kW error of the ideal setpoint model in that window. The early zero-command window also shows a nonzero measured flow. These observations identify discrepancies at the branch boundary without assigning their cause to a particular device subsystem. The supplied records contain the endpoints and waveform sequence. Transition delay from command arrival, long-horizon energy, estimated state of charge, and protection behavior each need different observations.

## Reproduce

```sh
python -m pip install '.[validation]'
energy-workspace field epfl --output out/epfl > epfl-summary.json
```

The runner fetches the six MATLAB files from the pinned revision and verifies their SHA-256 values before processing. It caches the source files under `out/epfl/sources`, exports the twelve snapshots and their independent assessment values to `out/epfl/epfl.json`, and writes the full run to `out/epfl/epfl-run.json`. The locally derived `epfl-cycle-power.csv` contains 600 consecutive nominal-cycle means, with capture-relative times. The expected process exit is 1 because two windows exceed the assessment limit. The repository retains the methodology, aggregate results, and reproducible analysis. The source waveform files and derived time series remain local. [Pinned source manifest](epfl.py) · [Reproduction workflow](../.github/workflows/verify.yml)
