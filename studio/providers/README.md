Stream C owns this folder.

# Provider service

The public choice, estimate, check and job interfaces are defined by amendment 6 in
[the contract amendments](../../docs/contracts/AMENDMENTS.md). The default selection is No AI.
Discovery runs on a worker. A check sends the fixed test sentence only after explicit consent.

## Windows verification on 19 December 2026

Studio looks for `claude` and `codex` on PATH. On Windows it also checks the newest
numeric version under `~/.t3/tools/codex/<version>/bin/codex.exe` if Codex is missing from PATH.
Claude Code 2.1.330 reported a claude.ai login via `claude auth status --json`.
Codex CLI 0.179.0 reported "Logged in using ChatGPT" via `codex login status`.
Studio checks the plan sign-in before sending and rejects API-key sign-ins for these adapters.

## What is left of a ChatGPT plan

Past the plan's limit, Codex spends ChatGPT credits the person already holds, without asking. So `allowance.py` asks
`codex app-server` what is left before every request, and nothing is sent when the plan is used up, nearly used up, or
cannot be read. "Nearly" does not apply when Codex says the person holds no credits: the plan then just ends. Anything new that sends through Codex must call `Codex.allowance()` first. On December 24, 2026 Codex
CLI 0.179.0 on Windows, signed in with a ChatGPT plan, answered the same question in half a second.

The check lowers the risk; it is not a lock. Other programs can use the same plan between the check and the answer.
Claude Code is different: it goes past the limit only for a person who turned on usage credits in their Claude account.
The Studio cannot see that setting, and the AI page says so.

Each provider answered a short test and reviewed captions, measurements and four small
JPEGs from a scratch edit. Neither received raw video or audio. This exercised the adapters
directly. The complete multi-reviewer UI flow remains unverified. Signed-out and rate-limit
responses were simulated in offline tests. The terms are linked in
NOTICE.md. On December 25, 2026 the owner decided that the first public version offers both.
