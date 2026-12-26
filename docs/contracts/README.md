# Contracts, version 1

Copied on Dec 19, 2026 from `Studio\docs\architecture\`, byte for byte, and frozen (HASHES.txt).

| File | What it fixes | Owner of the code |
|---|---|---|
| `CONTRACT_jobs.md` | the lines between the window and a job, and every engine entry point | stream B |
| `CONTRACT_project.md` | the project folder and project.json | stream A |
| `CONTRACT_settings_providers.md` | settings, keys, the AI providers, the relay, consent, cost | stream C |
| `AMENDMENTS.md` | every change since version 1. Read it with the contracts: an amendment wins | the tech lead writes; every stream owner reads |

WORKSTREAMS.md speaks of "the four contracts". Three files named CONTRACT exist. The job-related parts that are
not in CONTRACT_jobs.md (the process model, cancel, crash, where tools sit) are in ARCHITECTURE.md, and the four
lines the trial proved (`STEP`, `RESULT`, `DONE`, `FAILED`) are in the trial's contract. Both are copied into
`reference/` so the frozen set is complete, unchanged but for the folder names of one computer. They are background, not contracts: where one disagrees
with a CONTRACT file or an amendment, the contract holds.

Known places where the contracts leave a choice open are listed in each fake's docstring under
"Not in the contract" (`studio/core/fakes/`).
