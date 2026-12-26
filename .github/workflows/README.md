Stream D owns build.yml and stream F owns test.yml. Contract: WORKSTREAMS.md streams D and F.

| File | Runs | Uses about |
|---|---|---|
| `test.yml` | once for every push, on Windows | 5 minutes |
| `test.yml` with "Also test on a Mac" ticked | only by hand. **Do it before every release** | 36 minutes |
| `build.yml` | when a push changes `packaging`, `studio/setup`, `studio/core`, `studio/__main__.py`, `LICENSE`, `NOTICE.md` or `build.yml`, on Windows | 8 minutes |

The minutes are what a run costs a private repository. Put `[skip ci]` in the last commit's message to start nothing.
