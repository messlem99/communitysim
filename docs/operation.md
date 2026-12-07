# Project Records, Controller Comparisons, and Data Handling

## Project records

A project has a stable identifier, a display name, an update timestamp, and a compiled experiment configuration. The workspace writes successful configuration edits to the project library. Creating or importing an experiment makes a separate record. Renaming keeps the identifier. Duplicating copies the configuration into a new record. Deleting requires a separate confirmation and removes only the selected record from the library.

The project library is local to the browser profile and workspace origin. An open experiment whose saved record is deleted stays available for inspection and export during that session. Clearing site data removes the local library. A project JSON export is portable and can be reopened or run with the CLI. Keep exported experiments and JSON run reports together when preserving an experiment for repeatable comparison.

| Record | Purpose |
| --- | --- |
| Experiment JSON | Equipment, meters, profile bindings, timing, controller and acceptance criteria |
| Resolved run JSON | Signal manifest, interval records, controller decisions, assessment evidence, and settlement |
| Reference and candidate reports | Reproducible comparison under equivalent resolved conditions |
| Release JSON and JUnit | Assessment outcome and supporting evidence for each configured case |

Controller comparisons check resolved installation and scenario equivalence. After a project switch, the newly opened project starts with its own controller, configuration, and results context. Keep two run reports when a difference needs to be audited independently of the current experiment. [Run and comparison contract](engineering.md) · [Evidence interpretation](validation.md)

## Assistant data boundary

The assistant can review a setup, explain reported assessments, or propose a comparison plan. All simulation outcomes and acceptance verdicts come from the deterministic engine. Assistant responses are advisory text.

The provider adapter supports NVIDIA NIM, OpenRouter, OpenAI and Groq through fixed HTTPS endpoints. Local diagnostics can summarize supplied results and suggest checks using the reported data in the workspace. A provider connection test sends a short standalone prompt to the selected model. Model access and pricing depend on the provider account. OpenRouter also offers a free-model router through the `openrouter/free` model ID. [Provider configuration](../ui/advisor.py) · [OpenRouter free router](https://openrouter.ai/docs/guides/routing/routers/free-models-router)

Provider selection and model preferences are local. The API key is held for the current page session and used in the provider's authorization header. The API key is excluded from project records, exports, run reports, and messages. The optional project context includes equipment categories and counts, timing, selected signal definitions, and summarized assessments and costs. Raw profiles, complete trajectory arrays, and connector credentials are outside that context. A request can use conversational text alone. [Context construction](../ui/app.js) · [Assistant request schema](../ui/advisor.py)

For repeatable engineering review, cite the run report and assessment name alongside any explanation. Compare experimentally equivalent runs before attributing a change to controller behavior. Use the measured and numerical evidence guides to check that the model and measurement boundary match the decision being evaluated. [Validation guide](validation.md)
