# Commands and Reports

The [simulation guide](../engine/README.md) explains how an installation is compiled and advanced. The [examples](../examples/README.md) provide configurations for local execution.

| Command | Result |
| --- | --- |
| `energy-workspace inspect examples/site.json` | Required inputs, equipment, signal units, and the EMS interface |
| `energy-workspace validate examples/site.json` | Validated experiment configuration and resolved interface |
| `energy-workspace run examples/site.json` | Run manifest, trajectories, terminal state, settlement, and assessment evidence |
| `energy-workspace suite examples/site.json examples/controllers.json --jobs 2` | Reports for multiple controllers on one experiment |
| `energy-workspace compare reference.json candidate.json` | Comparison eligibility, cost differences, and assessment verdicts |
| `energy-workspace release examples/release.json --junit release.xml` | Aggregate verdict with JSON and optional JUnit output |
| `energy-workspace diagnose run.json` | Recorded evidence for execution problems and unsuccessful assessments |
| `energy-workspace field leaf` | Measured cell pulse reproduction and per-pulse residuals |
| `energy-workspace field epfl --output out/epfl` | Pinned waveform reconstruction and independent AC power assessments |
| `python -m field.feeder --case all` | Balanced power flow comparison on 33-, 69-, and 141-bus networks |
| `energy-workspace evidence manifest.json` | Timestamp-aligned comparison with separately pinned field outcomes |
| `energy-workspace campaign --summary` | Results of the seven seeded controller defects |
| `energy-workspace mcp` | Local inspection, simulation, and comparison |

Exit status 0 indicates successful execution and passing assessed requirements. Status 1 reports a failed or inconclusive requirement. Status 2 indicates a configuration or execution error. An absent optional trigger produces `not_applicable`.

The optional `draft` command sends signal definitions and the requested change to the selected HTTPS endpoint. It reads the provider credential through `AI_API_KEY` and returns a validated configuration draft. Existing assessment identifiers are protected from replacement. Local MCP simulation tools accept embedded inputs and scheduled controllers. [Drafting interface](../engine/assistant.py) · [MCP tools](../engine/interop.py)

Use the [evidence guide](validation.md) to choose a reference, comparison boundary, timing convention, and reporting threshold.

## Archived runs

```sh
energy-workspace run examples/site.json --archive out/runs > report.json
```

The archived report carries an overview of the time series, an interval count and the run identifier. The run directory contains the complete `intervals.jsonl`, detailed `settlement.jsonl`, and the resolved `experiment.json`. Assessments run against the full timeline. From the results inspector, reopen a stored run, select an exact interval range to examine its original samples, or download the full records. Size the archive storage for the number of timestamps and recorded signals.
