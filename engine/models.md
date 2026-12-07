# Equipment and Feeder Models

The simulator advances equipment on a fixed interval. Electrical power uses the site convention that positive values correspond to consumption. Equipment power is an interval value. Stored energy and temperature represent interval-end states. The [runtime guide](README.md#execution-order) defines the time associated with each command and measurement.

## Battery dispatch

The battery applies a participant override when one is present. Otherwise it uses the EMS request $`P_k^{\mathrm{req}}`$ in kW. The maximum charging and discharging powers combine equipment ratings, interval-specific limits, and the energy that can be added or removed during the step. Let $`E_k`$ be stored energy, $`E_{\max}`$ its capacity, $`h`$ the step duration in hours, and $`\eta_c,\eta_d`$ the directional efficiencies. Let $`\bar P_c,\bar P_d`$ be the lower of the rated and interval-specific limits for each direction. The bounds on AC power are

```math
\begin{aligned}
C_k&=\min\left(\bar P_c,\frac{E_{\max}-E_k}{h\eta_c}\right), \\[0.25em]
D_k&=\min\left(\bar P_d,\frac{E_k\eta_d}{h}\right).
\end{aligned}
```

With an available battery, the simulator clips the request to $`[-D_k,C_k]`$. With an unavailable battery, it applies zero power. For applied power $`P_k`$ and positive part $`[x]_+=\max(x,0)`$, the state update is

```math
E_{k+1}=E_k+h\left(\eta_c[P_k]_+-\frac{[-P_k]_+}{\eta_d}\right)
```

The result records the target, applied power, and stored energy separately. The [verification suite](../tests/README.md) checks the stored-energy update at randomized operating points and confirms that the clip respects the available energy and equipment bounds. [Battery implementation](models.py#L83)

## Cell equivalent circuit

The cell model represents terminal voltage under an imposed current. It uses a voltage source, a series resistance, and one polarization branch, as Figure 1 illustrates. Positive current flows into the cell during charge. The field case uses the prior measured rest voltage $`V_o`$ and measured pulse current $`I_k`$ as inputs. The measured voltage during the pulse is reserved for fitting or assessment according to the preassigned split.

<img src="./cell.svg" width="100%" alt="Cell circuit with open-circuit voltage source, series resistance R0, and a polarization branch comprising R1 in parallel with C1.">

**Figure 1.** First-order cell circuit. The positive current arrow points into the upper terminal. The series resistance is $`R_0`$, and $`R_1`$ and $`C_1`$ form the polarization branch.

For interval duration $`\Delta t`$ in seconds, polarization voltage $`v_{p,k}`$, and time constant $`\tau=R_1C_1`$, the exact held-current update and terminal voltage are

```math
\begin{aligned}
a &= \exp(-\Delta t/\tau) \\[0.25em]
v_{p,k+1} &= a v_{p,k}+(1-a)R_1 I_k \\[0.25em]
V_{k+1} &= V_o+R_0 I_k+v_{p,k+1}.
\end{aligned}
```

The implementation can reset polarization between test pulses. The [measured Nissan Leaf case](../field/README.md#nissan-leaf-cell) reports the error on five held-out pulses and identifies the pulse that exceeds the tolerance. [Cell implementation](models.py#L266)

## EV charging and PV

The EV charger initializes energy to the supplied arrival value on connection. With requested charging power $`P_k^{\mathrm{req}}`$, charger rating $`\bar P`$, capacity $`E_{\max}`$, and charger efficiency $`\eta`$, the connected-vehicle update is

```math
\begin{aligned}
P_k&=\min\left(P_k^{\mathrm{req}},\bar P,\frac{E_{\max}-E_k}{h\eta}\right), \\[0.25em]
E_{k+1}&=E_k+h\eta P_k.
\end{aligned}
```

At departure, the event output and departure energy refer to the instant before charging stops. Departure assessments can use the event to select only those records. The load model takes positive interval demand in kW. The PV model takes nonnegative AC generation in kW and emits its negative under the site convention. [EV model](models.py#L132) · [Load and PV models](models.py#L65)

## Thermal zone

A sampled thermostat uses hysteresis around its setpoint. It requests heating below the lower threshold and stops above the upper threshold. Availability and the supervisory request determine whether the heat pump can run during the interval. With zone temperature $`T`$, outdoor temperature $`T_o`$, thermal conductance $`G`$ in kW/K, thermal capacitance $`C`$ in kWh/K, fixed coefficient of performance $`\mathrm{COP}`$, electrical input $`P_h`$ in kW, and other gains $`Q`$ in kW, the balance over elapsed time $`t`$ in hours is

```math
C\frac{\mathrm{d}T}{\mathrm{d}t}=G(T_o-T)+\mathrm{COP}\,P_h+Q.
```

For held inputs with positive conductance, set $`T_\infty=T_o+(\mathrm{COP}\,P_h+Q)/G`$. Integration over one step gives

```math
T_{k+1}=T_\infty+(T_k-T_\infty)\exp(-Gh/C).
```

When $`G=0`$, the model uses the linear heat-gain update $`T_{k+1}=T_k+h(\mathrm{COP}\,P_h+Q)/C`$. The [heating example](../examples/README.md#curtailment-and-recovery) shows how a curtailed interval changes subsequent heating demand. [Heat pump model](models.py#L185)

## Radial feeder

The feeder converts metered active power to per unit on the configured power base. A meter's reactive-to-active ratio supplies its reactive demand. With bus complex demand $`S_i`$ and voltage $`V_i`$, the load current is $`I_i=(S_i/V_i)^*`$. For branch $`i \rightarrow j`$ with impedance $`Z_{ij}`$ and child set $`\mathcal{C}(j)`$, the backward and forward passes evaluate

```math
\begin{aligned}
I_{ij}&=I_j+\sum_{\ell\in\mathcal{C}(j)} I_{j\ell}, \\[0.25em]
V_j&=V_i-Z_{ij}I_{ij}.
\end{aligned}
```

The sweep starts from the fixed slack voltage and repeats until the maximum change in any complex bus voltage meets the configured tolerance. The result gives voltage magnitudes and slack active and reactive power. The optional `branch_outputs` setting adds current magnitude and active and reactive series losses for each downstream branch. The model uses balanced, radial, series-impedance branches and fixed complex power during a step. Settlement uses the site meters rather than allocating feeder losses to their owners. [Feeder implementation](network.py#L28)

The [feeder reference checks](../field/feeder.md) compare the sweep with pandapower on 33-, 69-, and 141-bus networks and with closed-form solutions on two star networks. The conversion from physical line impedance to per unit follows the common line-to-line voltage and three-phase apparent-power bases. [pandapower line model](https://github.com/e2nIEE/pandapower/blob/fb78226b320a3115df0a8928738a6a5d014da8ea/doc/elements/line.rst) · [Balanced power flow](https://github.com/e2nIEE/pandapower/blob/fb78226b320a3115df0a8928738a6a5d014da8ea/doc/powerflow/ac.rst)

## Battery inverter protection

Use `protected_battery` with manufacturer or installation settings to represent the supervisory operating band. The device applies an energy reserve and ceiling, thermal derating and trip thresholds, a run interlock, ramp limits, and sampled under- and overvoltage protection. The standard battery inverter's active/reactive priority and apparent-power envelope still limit dispatch.

For measured battery temperature `T`, the thermal ceiling multiplies the configured charge and discharge power by `clamp((T_trip - T)/(T_trip - T_derate), 0, 1)`. The inverter enforces the stored-energy band and apparent-power limit on the same interval. A newly effective protection or power limit can reduce power faster than the configured command ramp. The voltage trip uses the previous completed voltage sample, which can be wired to the actual bus with a deferred signal connection. During a trip the inverter delivers zero active and reactive power. Reconnection requires continuous satisfaction, over the configured interval samples, of the interlock, temperature reset threshold, and the narrower voltage reset band.

To reuse settings, package the model in a versioned subsystem with the documented device limits, timing and signal mappings. Connect `voltage` through `installation.voltage_inputs` for the coupled Volt/VAR calculation and `protection_voltage` through `installation.signals` for sampled protection. These two voltages have different timing: the first is iterated to consistency with equipment power within the interval, and the second is latched at interval completion. [Component implementation](models.py)

## Two-plug charging allocation

Use `dual_charger_allocation` for two charging plugs that share a power limit. Each receives up to half of the limit while both request at least that much. A plug receives any share the other leaves unused, up to its own request. Connect each limit signal to the corresponding charger's `station_limit` input.

The optional `startup_seconds` parameter holds a plug's allocation at zero from a new connection to the end of startup. Use the connected flags for plug availability and a new-session pulse when the session identifier changes without an intervening disconnected interval. If either plug finishes startup inside a simulation interval, the allocator divides the interval at that instant and returns energy-equivalent mean powers. The default startup delay is zero. [Charging station measurements](../field/charging-site.md)
