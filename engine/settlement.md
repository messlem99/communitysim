# Metering and Settlement

Metering converts a physical trajectory into the energy quantities used by an experiment. A meter observes the signed sum of the AC powers of its attached components. With interval duration $`h`$ in hours, attached component set $`\mathcal{D}_m`$, and component powers $`P_{d,k}`$ in kW during interval $`k`$, the meter records

```math
\begin{aligned}
P_{m,k}&=\sum_{d\in\mathcal{D}_m} P_{d,k}, \\[0.25em]
I_{m,k}&=h\max(P_{m,k},0), \\[0.25em]
X_{m,k}&=h\max(-P_{m,k},0).
\end{aligned}
```

A positive meter value means import. Each direction is accumulated in kWh from the base intervals. The model nets the components behind a meter before splitting import and export. The settlement period then adds the separate directional quantities from those intervals. [Meter update](runtime.py#L134)

## Sharing and tariffs

Let $`I_{m,j}`$ and $`X_{m,j}`$ denote the accumulated quantities in settlement period $`j`$, and let $`\mathcal{M}_j`$ be the set of meters declared eligible by the experiment. Shared energy $`S_j`$ is the smaller eligible total

```math
S_j=\min\left(\sum_{m\in\mathcal{M}_j} I_{m,j},
                  \sum_{m\in\mathcal{M}_j} X_{m,j}\right).
```

Each meter may use its own import tariff $`\pi^I_{m,j}`$ and export tariff $`\pi^X_{m,j}`$. If $`\sigma_j`$ is the configured sharing rate, the cost after the sharing credit is

```math
C_j=\sum_m\left(\pi^I_{m,j}I_{m,j}-\pi^X_{m,j}X_{m,j}\right)-\sigma_j S_j.
```

The report retains the owner-level energy charges and the total community credit. Allocation weights distribute the credit when the experiment supplies them. Rates, eligible meters, and settlement interval are part of the selected accounting rule, and rule versions are retained with the result. [Sharing and tariffs](settlement.py#L4)

## Flexibility and terminal value

For a configured demand reduction, let $`B_k`$ be the baseline signed power, $`A_k`$ the measured power across the selected meters, and $`R_k`$ the requested reduction in kW. The delivered and shortfall energies are

```math
\begin{aligned}
D_k&=h\min\left(R_k,\max(0,B_k-A_k)\right), \\[0.25em]
U_k&=hR_k-D_k.
\end{aligned}
```

The settlement applies the configured payment to $`D_k`$ and the shortfall rate to $`U_k`$. Recovery intervals retain their energy charges and any flexibility entries in a separate total. Optional wear charges use absolute power throughput. A terminal valuation credits the remaining energy so release comparisons can account for depletion at the end of the run. [Flexibility and valuation](settlement.py#L35)

## Worked interval

During a 15-minute interval one eligible meter imports at 4 kW and a second eligible meter exports at 2 kW. The meter records 1 kWh of import and 0.5 kWh of export. At import, export, and sharing rates of 0.30, 0.08, and 0.12 currency units/kWh, the net cost is 0.20 currency units. The import charge is 0.30, the export credit is 0.04, and the sharing credit is 0.06.

The [release example](../examples/README.md#release-comparison) compares costs on identical resolved inputs. The [settlement verification checks](../tests/README.md) reconcile meter-specific tariffs, recovery costs, and terminal value against independently calculated outcomes.
