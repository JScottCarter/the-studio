Stream F owns this folder: the gate, as scripts and as hand steps. Contract: WORKSTREAMS.md stream F.

| File | What |
|---|---|
| `GATE.md` | the Phase 1 gate as numbered hand steps for a person at a clean Windows PC and for the Mac tester: what to do, what they should see, what to write down |
| `gate_check.py` | the automatic part, same step numbers. Runs on the stand-ins today; a real layer is used only when `--real` names it. Prints PASS real, PASS fake, WAIT or FAIL for each step |
| `test_gate_check.py` | runs it in the test suite |

WORKSTREAMS.md names two files, `gate_windows.md` and `gate_mac.md`. They are one file here, with a Windows and a
Mac row where the two differ, so the steps cannot drift apart.

Nobody has walked the hand steps yet: there is no installer and no real window to walk them on.
