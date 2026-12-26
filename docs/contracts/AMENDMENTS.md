# Amendments to the contracts

The contract files in this folder are frozen at version 1 and are not edited. A change is written here, as a
numbered amendment, and read by every stream owner. Where an amendment and a contract disagree, the amendment
holds. HASHES.txt in this folder guards the frozen files (tests/test_contracts_frozen.py).

## Amendment 1 (Dec 19, 2026): how a person connects an AI

**Changes:** CONTRACT_settings_providers.md, sections 2 and 3. **Decided by:** the owner. **Stream:** C (and A,
for the first-run "pick an AI" screen and Settings).

The owner's decision: a way without a key comes first, through Claude Code or Codex on the person's own computer. A pasted
key is an advanced option and never the first one, because its cost can grow fast.

What follows for stream C:

1. **The first choices are the AI apps already signed in on the person's computer.** These are Claude Code and
   Codex. They use the person's own plan, and the app never sees a key or a password.
2. **A new provider, `codex`.** The provider list of the settings and providers contract gains `codex`:
   `ai.provider` is one of `none`, `claude_code`, `codex`, `anthropic`, `openai_compat`, `gemini`. Like
   `claude_code`, it runs the program the person has installed and signed in to, once per request. Its `status`
   is `not_installed` when the program is not found and `needs_sign_in` when it is not signed in.
3. **"No AI" stays a full choice**, on the same screen and with the same weight. Everything in the contract
   about `none` holds.
4. **Pasted keys move under Advanced**, with a spending warning shown before a key is saved. This covers
   `anthropic`, `openai_compat` with a key, and `gemini`. A local model at an address on this computer needs no
   key and costs nothing; it is also under Advanced, because an average person cannot set one up.
5. This replaces resolution 1 of the producer's cross-check (a pasted key as the main way).

What does not change: the five calls of the provider interface, the relay, the consent rule (a yes for each
job), the cost sentence, `ai_use.json`, and where keys are kept.

Not verified, and to be done by stream C before `codex` is offered:
- The Codex program's command line, how it takes text and pictures, and what it reports about use. Nothing about
  it is written in the contracts; it must be read from its current official documentation.
- Whether a distributed app may drive a person's Codex sign-in this way under OpenAI's current terms (the same
  open question the contract lists for Claude Code and Anthropic's terms).
- The wording of the spending warning (stream A, with the designer).

The fakes follow this amendment: `studio/core/fakes/fake_providers.py` lists `claude_code` and `codex` first,
then `none`, then the key providers marked `advanced`.

## Amendment 2 (Dec 19, 2026): the gaps Step 0 found

**Changes:** CONTRACT_jobs.md sections 1, 2 and the `api` named in WORKSTREAMS; CONTRACT_settings_providers.md
sections 1 and 8; the `setup.api` named in WORKSTREAMS. **Decided by:** the producer. **Streams:** all.

1. **There are three contracts, not four.** Project, jobs, settings and providers. Where WORKSTREAMS says "four",
   read three. ARCHITECTURE.md and the trial contract are kept under `reference/` and are not contracts.
2. **The Mac cache folder is `~/Library/Caches/Studio`.** The settings contract holds; where the jobs contract
   says `<data>/cache` for the Mac, read this. Windows stays `%LOCALAPPDATA%\Studio\cache`. `core/paths.py`
   already does this and is the one place any stream gets a folder from.
3. **Where a contract is silent about a Python interface, the stand-in is the interface.** The real modules
   present the same names, arguments, signals and data classes as these files, so a room swaps one import:
   - `studio/jobs/api.py` matches `studio/core/fakes/fake_runner.py`: `start(kind, params, project=...)`
     returning a `Job`, `busy()`, the `Busy` error, and on `Job` the signals `step(int, int, str)`,
     `sub(int, int, str)`, `eta(int)`, `note(str, str)`, `ask(str, object)`, `artifact(str, str)`,
     `not_answering(bool)`, `finished(str, str, object)` with the outcome `done`, `failed` or `cancelled`, the
     reason, and the RESULT as a dict or None; and the methods `answer(ask_id, value)` and `cancel()`.
     `project` is required by the real runner. The `scenario` argument exists only on the fake.
   - `studio/providers/api.py` and `studio/settings/api.py` match `fake_providers.py`, including `choices()`,
     which lists the providers to pick from in the order of amendment 1, and `choose(provider_id, model)`.
   - `studio/setup/api.py` matches `fake_setup.py`: the `PackStatus` fields as written there, `status()`,
     `all_ready()`, `bytes_to_download()`, `tools()`, and `install(pack, progress)`.
4. **`install(pack, progress)` blocks** until the pack is ready or raises. It is called from a worker thread,
   never from the window's thread. `progress(done_bytes, total_bytes)` may return `False` to stop; a stopped
   download keeps its partial file and resumes on the next call.
5. **A job id uses the whole kind:** `20261219-153100-make_video`. The `-make` in the contract's example is a
   slip.
6. **ARTIFACT paths on the wire are relative to the project folder, with forward slashes.** The runner turns
   them into absolute paths before the `artifact` signal. A path outside the project folder is refused and
   logged.
7. **`codex` has no description yet.** Stream C writes it as amendment 3 after reading the program's current
   official documentation. Until then `codex` reports `not_installed` or `needs_sign_in` honestly and is never
   faked as ready.

A stream that needs the stand-in changed says so to the producer. It does not edit `studio/core/`.

### Amendment 2 after amendments 3 to 10

Amendment 2 was written first, to let the streams start. Amendments 3 to 10 came the same day, after the owner
approved the design, and are fuller. Where they differ, the later one holds:

| Amendment 2, point | Now |
|---|---|
| 1 (three contracts) | holds |
| 2 (the Mac cache folder) | holds; amendment 10 adds what the engines are given |
| 3 (the stand-in is the interface) | holds as a rule. The interfaces themselves are replaced by amendments 3 (jobs), 5 (setup), 6 (providers) and 7 (settings), and the fakes were changed to match |
| 4 (`install(pack, progress)` blocks) | replaced by amendment 5: `install()` returns at once and reports by signal |
| 5 (the job id) | holds; amendment 4 adds what happens when the id is taken |
| 6 (ARTIFACT paths) | holds, and is restated in amendment 4 |
| 7 (`codex` has no description yet) | the interface is in amendment 6. What stream C finds out about the program itself is still to be written, as the next free amendment number, not as "amendment 3" |

## Amendment 3 (Dec 19, 2026): the jobs interface

**Changes:** CONTRACT_jobs.md sections 1 to 5 (the Python side; the lines on the wire are unchanged),
WORKSTREAMS.md stream B, `api.py`, and amendment 2, point 3 (the jobs part). **Streams:** B provides `studio/jobs/api.py`; A consumes it.

```python
JobId = str          # see amendment 4
STATES = ("running", "done", "failed", "cancelled", "interrupted")

class Busy(Exception): ...            # str(e) == "busy". One job at a time, never queued

@dataclass
class JobInfo:
    id: JobId
    kind: str
    project: str                      # absolute path of the project folder
    params: dict
    state: str                        # one of STATES
    reason: str                       # "" unless failed: then one plain sentence
    result: dict | None               # the RESULT object, once it has arrived
    artifacts: list[tuple[str, str]]  # (role, absolute path), in the order they arrived
    notes: list[tuple[str, str]]      # (level, text): level is "info" or "warn"
    step: tuple[int, int, str]        # the newest STEP: (n, total, text); (0, 0, "") before the first
    eta: int                          # the newest ETA in seconds; -1 = not known
    ask_id: str | None                # the question that is open now, or None
    question: dict | None             # its JSON object
    not_answering: bool
    started: str                      # UTC, "2026-12-19T15:31:00Z"
    ended: str                        # "" while running

def start(project: str, kind: str, params: dict) -> JobId
    # Returns at once. Raises Busy when a job is running, ValueError for an unknown kind or a project path
    # that is not absolute. `started` is emitted before it returns.
def answer(job_id: JobId, ask_id: str, value: str) -> bool
    # The person's answer. "yes"/"no" for send and confirm, an option id for choose.
    # False (and nothing happens) when that question is not the open one.
def cancel(job_id: JobId) -> None
    # Returns at once. The job ends later with finished(job_id, "cancelled", ""). Asking twice does no harm.
def current() -> JobId | None                 # the running job, or None
def info(job_id: JobId) -> JobInfo            # a copy. KeyError for an id this session has not seen
def interrupted(project: str) -> list[JobInfo]
    # Call when a project is opened. Every job in <project>/jobs whose job.json still says "running" and which
    # is not the running job is rewritten to "interrupted" and returned (state "interrupted"). Small files only.
def signals() -> Signals                      # one object for the life of the app

class Signals(QObject):
    started       = Signal(str, str, str)         # job_id, kind, project
    step          = Signal(str, int, int, str)    # job_id, n, total, text. total may change during a job
    sub           = Signal(str, int, int, str)    # job_id, n, total, text. total 0 = not known: a moving bar
    eta           = Signal(str, int)              # job_id, seconds left for the whole job; -1 = not known
    note          = Signal(str, str, str)         # job_id, "info" | "warn", text
    ask           = Signal(str, str, object)      # job_id, ask_id, the question (dict). Answer with answer()
    artifact      = Signal(str, str, str)         # job_id, role, absolute path
    result        = Signal(str, object)           # job_id, the RESULT (dict). At most once, before finished
    not_answering = Signal(str, bool)             # job_id, True after 30 s with no ALIVE, False when it talks again
    finished      = Signal(str, str, str)         # job_id, "done" | "failed" | "cancelled", reason ("" unless failed)
```
Rules:
- Exactly one `finished` per started job. A host that ends with no final line gives
  `finished(id, "failed", "the job stopped without a result")`.
- `interrupted` is never a live event: it is only what `interrupted(project)` returns at open.
- A question with no answer when the job ends, or when the app closes, counts as "no".
- `not_answering(id, True)` changes nothing else: the job is still running and `cancel` still works.

Why: version 1 named the signals but gave no arguments, no place for the project, no signal for RESULT or for
"not answering", and no way to learn about interrupted jobs.

## Amendment 4 (Dec 19, 2026): job ids, paths and parameters

**Changes:** CONTRACT_jobs.md sections 1, 2 and 9. **Streams:** B, A.

1. **Job id:** `YYYYMMDD-HHMMSS-<kind>`, local time, the kind in full (`20261219-153100-make_video`). If that
   folder exists, `-2`, `-3` and so on is added. The example id in section 1 (`...-make`) is replaced by this.
2. **`ARTIFACT <role> <path>`:** on the wire the path is relative to the project folder, with forward slashes
   (amendment 2, point 6). It may hold spaces: it is everything after the role. **The `artifact` signal and
   `JobInfo.artifacts` carry the absolute path,** written the way this system writes it. A path that is absolute
   on the wire, or that leads outside the project folder, is refused: logged, and no signal.
3. **Paths inside `RESULT` and inside `params` are relative to the project folder, with forward slashes,** the
   same form project.json keeps.
4. **`params` for each kind** (keys not listed are refused with ValueError; optional ones are marked):

| kind | params |
|---|---|
| `make_video` | `take`, `out`, `shapes` (list of `"16x9"`, `"9x16"`), `look` (`"none"`, a look's name, `"style:<name>"`), `source` (`"teleprompter"`, `"outside"`), optional `noisy_room` (bool), `cuts` (list of `"a-b"`), `pickups` (list of `"t0-t1=<file>"`), `voice` |
| `check` | `video`, optional `plan` |
| `fix` | `take`, `out`, `shapes`, `rounds`, `make` (the make_video params the edit was built with), optional `from` (a kept edit) |
| `make_fix_review` | as `fix` |
| `apply_review` | `take`, `from`, `round` (`<edit>/review/round_N`), `out`, `make` |
| `review` | `edit`, optional `shape`, `take` |
| `broll_find` | `edit`, `video` |
| `broll_apply` | `edit`, optional `corner` |
| `music_find` | `edit`, `video` |
| `music_apply` | `edit`, optional `on` |

   What the AI settings say (model, reviewers, pictures, the token limit, the music folder, credits) is read by
   the runner from settings and the provider layer, never passed in `params`.

Why: A and B must agree on these before either writes a line; version 1 showed one example and no rule.

## Amendment 5 (Dec 19, 2026): the setup interface

**Changes:** WORKSTREAMS.md stream D ("Provides `setup.api`"), and amendment 2, points 3 (the setup part) and 4. **Streams:** D provides `studio/setup/api.py`;
A and B consume it.

```python
PACK_STATES = ("ready", "missing", "downloading", "paused", "checking", "broken")

@dataclass(frozen=True)
class PackStatus:
    name: str                 # "engine_site", "model_whisper", "model_wav2vec2", "model_depth", "blender"
    label: str                # plain words for the person
    version: str              # "" when it has none
    state: str                # one of PACK_STATES
    size_bytes: int           # the download's size; -1 = not known yet
    done_bytes: int           # what is already on disk of it (kept across pause, cancel and restarts)
    source: str               # who it comes from, in plain words
    needed_for: str           # plain words
    sentence: str             # one plain sentence about its state

@dataclass(frozen=True)
class Need:
    bytes_to_fetch: int       # over every pack that is not ready, less what is already on disk
    unknown_sizes: int        # how many of those packs have no known size yet
    room_needed_bytes: int    # download plus unpacking
    free_bytes: int           # on the disk that holds the data folder
    enough_room: bool

@dataclass(frozen=True)
class Progress:
    pack: str                 # the pack being fetched now
    state: str                # "downloading" | "checking" | "paused"
    done_bytes: int           # of this pack
    total_bytes: int          # of this pack; -1 = not known
    all_done_bytes: int       # over everything this install() was asked for
    all_total_bytes: int      # -1 while any size is not known
    seconds_left: int         # for everything; -1 = not known
    text: str                 # plain words: "Fetching Blender"

def status() -> list[PackStatus]        # reads small files only; never goes online
def need() -> Need
def install(packs: list[str] | None = None) -> None
    # Returns at once. None = every pack that is not ready. One pack at a time, in the order of status().
    # Raises Busy when an install is running, ValueError for an unknown name or (before anything is fetched)
    # NoRoom, whose text is the plain sentence, when need().enough_room is False.
def pause() -> None                      # keeps what is on disk. Nothing happens when nothing is running
def resume() -> None                     # carries on from where it stopped
def cancel() -> None                     # stops and forgets the list; what is on disk is kept for next time
def busy() -> bool                       # an install is running or paused
def tools() -> dict[str, str | None]
    # Keys exactly: python, engines, blender, ffmpeg, engine_site, hf_home, depth, cache (job.json "tools").
    # A value is an absolute path, or None when that thing is not there. `ffmpeg` is None unless one was found.
    # `python`, `engines`, `depth` and `cache` are never None.
def missing_for(kind: str) -> list[str]  # the labels of the packs a job of this kind still needs; [] = go
def signals() -> Signals

class Signals(QObject):
    progress     = Signal(object)        # Progress, at most four times a second
    pack_changed = Signal(object)        # PackStatus, whenever a pack's state changes
    finished     = Signal(bool, str)     # True, "" when every asked pack is ready; else False and one sentence
```
Rules: a paused or cancelled download picks up where it stopped, also after the app was closed. A pack that
fails its check becomes `broken` and `finished(False, ...)` follows; `install([name])` fetches it again.

Why: version 1 named `PackStatus` and `install(pack, progress)` without fields, and the approved design needs a
download bar with Pause that the person can work beside.

## Amendment 6 (Dec 19, 2026): the providers interface, Codex, and what "cost" means on a plan

**Changes:** CONTRACT_settings_providers.md sections 2, 3, 5 and 8; CONTRACT_jobs.md section 4 (the `send`
question); amendment 2, points 3 (the providers part) and 7. Builds on amendment 1. **Streams:** C provides `studio/providers/api.py`; A and B consume it.

**Provider ids, in the order shown to the person:**

| # | id | group | Plain name | Needs a key |
|---|---|---|---|---|
| 1 | `claude_code` | `on_this_computer` | "The Claude app on this computer" | no |
| 2 | `codex` | `on_this_computer` | "The Codex app on this computer" | no |
| 3 | `none` | `none` | "No AI" | no |
| 4 | `local` | `advanced` | "An AI that runs on this computer" | no |
| 5 | `anthropic` | `advanced` | "Claude, with a key (pay as you go)" | yes |
| 6 | `openai_compat` | `advanced` | "OpenAI or another service, with a key (pay as you go)" | yes |
| 7 | `gemini` | `advanced` | "Gemini, with a key (pay as you go)" | yes |

`local` is new: an OpenAI-compatible server at an address on this computer (`ai.base_url`, for example
`http://localhost:11434/v1`), no key, nothing leaves the computer. `openai_compat` is from now on only the kind
with a key. In the import table of section 2, `openai_api` with an address on this computer becomes `local`.

```python
STATES   = ("ready", "needs_key", "needs_sign_in", "not_installed", "cannot_reach")
BILLINGS = ("none", "plan", "free", "pay_as_you_go")

@dataclass(frozen=True)
class Choice:
    id: str
    name: str                 # the plain name above
    group: str                # "on_this_computer" | "none" | "advanced"
    billing: str              # none: "none". claude_code, codex: "plan". local: "free". the key ones: "pay_as_you_go"
    installed: bool | None    # the two apps: found on this computer or not. None for the others
    signed_in: bool | None    # the two apps: True, False, or None = not known until "Check my AI". None for the others
    needs_key: bool
    has_key: bool             # a key is saved in the keychain (never the key itself)
    state: str                # one of STATES
    sentence: str             # one plain sentence: "Found." / "Not found on this computer."
    next_step: str            # what the person can do; "" when ready
    cost_line: str            # see "Cost" below
    chosen: bool              # it is the one in settings

@dataclass(frozen=True)
class Estimate:
    billing: str              # one of BILLINGS
    tokens_in: int
    most_tokens_out: int
    words: int                # of text that would be sent
    pictures: int
    size_line: str            # plain: "about 6 pages of text and 12 small pictures"
    usd_low: float | None     # pay_as_you_go: a figure, or None when prices.json has no price for the model
    usd_high: float | None    # plan: always None. free: 0.0
    cost_line: str            # plain, money first where there is money
    basis: str                # where the figure comes from

@dataclass(frozen=True)
class CheckResult:
    provider: str
    ok: bool
    sentence: str             # "It answered." or what went wrong, plainly
    next_step: str
    seconds: float

@dataclass(frozen=True)
class AiForJob:               # the "ai" object of job.json
    provider: str
    relay_url: str | None     # None with "none"
    relay_token: str | None
    model: str | None

def choices() -> list[Choice]            # in the order above. Returns at once from what is known; never runs a program
def refresh() -> None                    # looks again for the apps and keys, off the UI thread; then choices_changed
def current() -> Choice
def choose(provider_id: str, model: str = "") -> None     # writes ai.provider and ai.model; then choices_changed
def models(provider_id: str | None = None) -> list[Model] # Model: id, label, takes_pictures
def estimate(req: Request) -> Estimate   # arithmetic on this computer; sends nothing
def check(provider_id: str | None = None, yes: bool = False) -> None
    # "Check my AI". Returns at once; the answer comes as `checked`. It sends one fixed sentence ("Reply with
    # the word ready.") and nothing of the person's. The button press is its yes: the room passes yes=True.
    # Raises NoConsent without it. With "none" the answer is ok=False, "No AI is chosen: there is nothing to check."
def ai_on() -> bool                      # False with "none": the rooms then offer no AI job
def open_job(job_id: str) -> AiForJob    # for the runner: starts the relay if needed, makes this job's token
def allow(job_id: str) -> None           # for the runner, on the person's yes: the gate opens for this job only
def close_job(job_id: str) -> None       # for the runner, when the job ends: the yes and the token are gone
def signals() -> Signals

class Signals(QObject):
    choices_changed = Signal()
    checked         = Signal(object)     # CheckResult
```
The class interface of section 3 (`status`, `models`, `estimate`, `complete`, `test`) stays as it is, inside
`studio/providers/`. The rooms use only the functions above and never call `complete`.

**Codex.** `codex` has the same interface as `claude_code`: found or not found, signed in or not, one program
run per request, text in, text out, pictures as files it may read. **How the Codex program is found, how it is
started, which flags it takes, how it takes pictures, and what it reports about use are not verified by
anyone.** Stream C verifies each against the installed tool and its current documentation before building, and
writes what it found into `studio/providers/README.md`. The same holds for the `claude_code` flags of section 3.
Until then `codex` exists only in the fakes.

**Cost.** With `claude_code` and `codex` the Studio charges nothing and cannot know a price: the work counts
toward the plan the person already has.
- `estimate()` with billing `plan` returns the size of what is sent (`tokens_in`, `words`, `pictures`,
  `size_line`), `usd_low` and `usd_high` None, `cost_line` = "Nothing from the Studio. It uses your plan's
  allowance.", `basis` = "counts toward the plan you already have".
- With `pay_as_you_go` it returns the same size and a figure: `usd_high` is the most it can cost, from
  prices.json, with `cost_line` = "At most about 31 cents." and the price list's date in `basis`. With no price
  for the model: both None and `cost_line` = "Price not known for this model." It is never a guess.
- With `free`: 0.0 and "Free: it runs on this computer."
- The `send` question of CONTRACT_jobs.md section 4 gains `"billing"` and `"size"` (the `size_line`).
  `most_cost_usd` is null for `plan`; `cost_basis` carries the `cost_line`.
- When the plan's allowance is used up: `Reply.stop` gains the value `"plan_limit"`, the relay answers the
  engine with an error, and the job says so in a `NOTE warn` ("Your plan's allowance is used up. The Studio
  carried on without AI."). How each app reports this is for stream C to verify.
- Pay as you go has a monthly stop: `ai.monthly_stop_usd` in settings.json (null = none set). The relay keeps
  the month's sum in `<config>/ai_month.json` and refuses the next request once it is reached.

Why: the owner's decision (amendment 1) and the approved design ("Found or Not found", "nothing from the
Studio", "Paste a key (pay as you go) with a spending warning and a monthly stop") need calls version 1 lacks.

## Amendment 7 (Dec 19, 2026): the settings interface

**Changes:** CONTRACT_settings_providers.md sections 2 and 8. **Streams:** C provides `studio/settings/api.py`
and `studio/settings/keys.py`; A consumes them.

```python
def get(path: str | None = None, default: object = None) -> object
    # get("ai.provider") -> one value (a copy). get() -> a copy of everything. A path that is not there: default.
def set(path: str, value: object) -> None
    # Writes settings.json safely, then emits changed. Setting the value it already has does nothing.
    # ValueError for a value the contract does not allow (an unknown ai.provider).
def signals() -> Signals
class Signals(QObject):
    changed = Signal(str, object)        # the path, the new value

# studio/settings/keys.py
def save(provider_id: str, text: str) -> None    # ValueError when empty. The text is never kept by the caller
def has(provider_id: str) -> bool
def forget(provider_id: str) -> None
```
settings.json: `ai.provider` is one of the seven ids of amendment 6; `ai` gains `"monthly_stop_usd": null`.

Why: version 1 said "a `changed` signal" and gave no arguments or path form.

## Amendment 8 (Dec 19, 2026): one threading rule for the three interfaces

**Changes:** CONTRACT_jobs.md, CONTRACT_settings_providers.md section 8, WORKSTREAMS.md stream D.
**Streams:** A, B, C, D.

1. Every function of `jobs.api`, `setup.api`, `providers.api` and `settings.api` is called from the UI thread.
2. Every one returns at once. None waits for a process, the network, a program being looked for, or a large
   file. What takes time is started and reported by a signal.
3. Every signal is delivered in the UI thread, whatever thread did the work. A room may touch its widgets
   straight from a slot.
4. `signals()` returns the same object for the life of the app, so a room can connect before anything starts.

Why: the window must never freeze (the trial's measure), and four people must not each invent a rule.

## Amendment 9 (Dec 19, 2026): the form of a transcript file

**Changes:** CONTRACT_jobs.md section 10. **Streams:** F writes them, B reads them.

`tests/transcripts/<kind>/<case>.txt` is UTF-8 with LF line ends. Lines at the top that start with `#@ ` are
notes (`#@ key: value`; at least `kind`, `what`, `source`, `engine`, `streams`, `changed`, `exit`) and are not
engine output. Then the engine's lines exactly as printed. The last line is `EXIT <n>`, the engine's exit code,
and is not engine output. Absolute paths of a person's folders are replaced by `<BUILD>`, `<ENGINES>`,
`<PROJECT>` or `<USER>`. `tests/fakes/fake_engine.py` `load()` is the one reader.

Why: version 1 said "the real lines of a real run, with exit code" without saying where the exit code goes.

## Amendment 10 (Dec 19, 2026): one cache folder on the Mac, and what the engines are given

**Changes:** CONTRACT_jobs.md section 8 (`TELEPROMPTER_DEPTH`, `LOCALAPPDATA`), CONTRACT_settings_providers.md
section 1, ARCHITECTURE.md "Folders". **Streams:** B, D.

New text: the cache folder is `%LOCALAPPDATA%\Studio\cache` on Windows and `~/Library/Caches/Studio` on the Mac.
It is what `studio.core.paths.cache_dir()` returns and what `tools()["cache"]` holds. Nobody joins "cache" onto
the data folder. For engines: `TELEPROMPTER_DEPTH` = `<cache>/depth`; on the Mac `LOCALAPPDATA` = `<cache>`.
Everything in it can be made again; the app must work after the system empties it.

Why: confirms amendment 2, point 2, and settles the two variables that point 2 left open. Version 1 named two different Mac folders. Depth frames are large and can be made again, which is what the
Mac's Caches folder is for, and it keeps them out of backups.

## Amendment 11 (Dec 22, 2026): the runner gives the project folder when it opens an AI job

**Changes:** CONTRACT_settings_providers.md `open_job`, amendment 6's listing of it. **Streams:** B, C.

New text: `open_job(job_id: str, project: str | None = None, purpose: str = "review") -> AiForJob`. The job runner
passes the video's folder. With a folder, every send of that job is added to `<project>/ai_use.json`; with none,
nothing is recorded. The runner's AI hook is called as `ai(job_id, kind, project)`.

Why: the relay wrote the use record only when it knew the project, and the one caller never told it. A real
review left no record of what was sent (coordination note 23, fault 1).

## Amendment 12 (Dec 22, 2026): the parts are started once before a job may use them

**Changes:** amendment 5 gains a companion, `studio/setup/load_check.py`. Nothing in `setup.api` changes. **Streams:** D, A.

1. "Every pack is ready" means that the files are whole. It does not mean that they start: Windows can block an
   unsigned library as it loads (RISKS.md risk 1). `LoadCheck(setup, remember=file)` starts each part once in a child
   process, off the window's thread, with the environment of CONTRACT_jobs.md section 8.
2. `state` is "waiting", "checking", "passed" or "failed", and `problem` is one sentence for the person. `changed` is
   delivered in the UI thread. `start()` returns at once. `stop()` ends the child when the app closes.
3. A pass is remembered for exactly these packs, this Blender and this Python. A failure is never written down.
4. The window starts no download by itself: only a press does. `Services.parts_ready()` is true when the packs
   are ready and the check passed, and no job starts before that.

Why: a job that fails minutes in, on a library Windows will not load, tells the person nothing they can use.

## Amendment 13 (Dec 23, 2026): new PCs, and a second try after a block

**Changes:** amendment 5 (`setup.api` gains two calls), amendment 12, and the pack manifest. **Streams:** D, A.

1. `setup.api.blender_problem() -> str` says why no Blender can be used, or "" while one is still being looked at or
   when there is one. `setup.api.look_again() -> None` forgets that a Blender did not start, so it is started again.
2. When Windows blocks a part, the part check tries everything once more after a few seconds. If it is blocked again,
   the person is told and can press **Check again**. The Studio never suggests turning protection off.
3. When a site's certificate is refused on Windows, Windows is asked to check that site once and Python tries again.
   No check is turned off and the Studio installs no certificate. A second refusal is reported as a certificate problem.
4. A pack's build may list `"copy"`: files that are also needed in a second folder of the same pack. Whoever builds
   the installer must do the same for the Python it ships, because the Studio cannot start without those files.

Why: on a clean Windows 11 PC, Blender's Python lacked Microsoft's runtime files, two download sites were refused until
Windows had added their root certificates, and one genuine Blender file was blocked once and then loaded.

## Not settled (for the product owner)

- The plain names of the two apps. The design asks whether "Codex app" is the right name for people on a
  ChatGPT plan (DESIGN.md, open question 3).
- Whether the Claude and Codex apps' terms allow another program to hand them work. Neither company says so plainly
  (read Dec 25, 2026; NOTICE.md links them). The owner decided that day that the first public version offers both.
- The default for the monthly stop on pay as you go, and whether a key may be saved with none set.
- The design shows a third shape, Square. Amendment 4 keeps the two shapes of version 1 (`16x9`, `9x16`).

## Amendment 14 (Dec 24, 2026): each reviewer can have its own model

**Changes:** CONTRACT_settings_providers.md sections 2, 4 and 8, CONTRACT_jobs.md sections 4 and 9.6. **Streams:** A, B, C.

1. `settings.json` gains `ai.reviewer_models`: `{AI choice: {reviewer: model name}}`, `{}` at first. A reviewer that
   is not named uses `ai.model`. It is kept for each AI choice, so a Claude name never reaches Codex.
2. `providers.reviewer_models() -> dict[str, str]` gives the picks for the AI in use, and
   `providers.choose_reviewer_model(reviewer: str, model: str = "") -> None` changes one. An empty model goes back to
   the usual one.
3. The review engine sends `X-Studio-Purpose: review:<reviewer>` with every request (added by
   `studio/jobs/studio_review.py`; no engine file changes). The relay picks the model from it. The picks are fixed
   when the job opens, so what the person said yes to is what is used. `ai_use.json` now names the reviewer.
4. The `send` question gains `models`, a sentence that says which model each reviewer uses.
5. A finished review keeps `models.json` in its round's folder: `{reviewer: model}`, for the Review room.

Why: a person should be able to pick the best model for each expert. That needs the pick, and a result that says which
model found what.

## Amendment 15 (Dec 24, 2026): ask what is left of a ChatGPT plan before anything is sent

**Changes:** CONTRACT_settings_providers.md section 3. **Streams:** B, C.

1. `Codex.allowance(model: str = "", cancel=None) -> Allowance` says whether a request may go now. `Allowance` has `ok`,
   `state` ("ready", "used_up", "nearly", "billed_by_use", "unknown", "stopped"), `sentence`, `used_percent` and
   `resets_at`. It asks the person's own `codex app-server`. No model is used and nothing of the person's is sent.
2. Codex asks it before every request. When it says no, nothing is sent: the reply's `stop` is "plan_limit" for "used_up"
   and "nearly", else "error", and its `error` is the sentence. Any other feature that sends through Codex asks it too.
3. "Nearly" is 80% of a limit of a day or less, and 90% of a longer one. It applies unless Codex says that the
   person holds no credits. An answer that is missing or cannot be read is a no. A limit of one model counts for that
   model, and for "default" when credits may be held, because Codex does not say which model it picks.
4. When every reviewer fails for one reason, the review's failure says that reason.

Why: past the plan's limit Codex spends ChatGPT credits the person already holds, and OpenAI says no setting can make
it ask first (help.openai.com, article 12642688). The Studio checked only the sign-in, so a review could spend them.

## Amendment 16 (Dec 24, 2026): ffmpeg is one of the parts, and Publish says how to post

**Changes:** amendment 5 (what `status()` and `need()` list), amendment 12, and the pack manifest. **Streams:** A, D.

1. The manifest gains the pack `ffmpeg`, for Windows. It holds `ffmpeg` and `ffprobe` side by side, in
   `<data>/runtime/ffmpeg/bin`. It is fetched last: a part that cannot be fetched ends the download, and a plain video
   needs no ffmpeg. An ffmpeg chosen in Settings that has `ffprobe` beside it counts as this pack.
2. `tools()["ffmpeg"]` is a path only when `ffprobe` is beside it. It is None when neither place holds both.
3. `status()` and `need()` leave out a pack that has no build for a supported computer. A Mac has no `ffmpeg` pack, and
   must still become ready. On a computer the Studio does not support, every pack is still listed as missing.
4. `ffmpeg` and `ffprobe` are not signed, so each is started once at every start of the app, apart from the part check.
   One that does not start fills `LoadCheck.media_problem`. It stops recording and picture styles, not a plain video.
5. The Publish room uploads nothing and signs in nowhere. It shows the finished file's folder and the steps for each site
   (`studio/rooms/upload_steps.py`). `services.open_link(address)` opens an https page in the person's own browser.

Why: an installed Studio could not record, because recording needs ffmpeg and no pack held it. For publishing, the
owner decided (Dec 24, 2026) that the Studio uploads nothing: it says where the video is and how to post it.

## Amendment 17 (Dec 24, 2026): the next parts are downloaded while one is unpacked

**Changes:** amendment 5, what `install()` does with several packs. **Streams:** A, D.

1. Packs are still checked, unpacked and made ready one at a time, in the order of `status()`, and the signals say so.
   While one is unpacked, the files of those after it already come to the downloads folder.
2. Meanwhile `Progress.pack` and `state` keep naming the pack that is unpacked. `all_done_bytes` counts what arrives, and
   `status()` still calls the packs that come next "missing", with their `done_bytes` going up.
3. `pause()` and `cancel()` hold such a download at once, and `resume()` lets it go on. The unpacking still runs to its
   end first. A download leaves alone the room on the disk that the unpacking needs.
4. A download that fails early is not reported. It is made again in its turn, which says what is wrong if it still is.

Why: getting the tools took longer than it should. On a slow computer the
unpacking took 8 minutes or more, in which nothing was downloaded.

## Amendment 18 (Dec 25, 2026): voice clean-up, a microphone check, and styles without a graphics driver

**Changes:** amendment 4 (the params of `make_video`), CONTRACT_jobs.md section 8. **Streams:** A, B, E.

1. `make_video` takes an optional `voice_cleanup` (bool). True: the voice is cleaned with the `voice_profile.json` beside the
   take, or, when there is none, with settings measured from the take (`studio/jobs/voice_profile.py`, kept in the version's
   `_build/<take>/`). False: no clean-up (unless `noisy_room` asks for one). Missing: as before, so older versions and their revisions do not change. It counts
   only for recordings made in the Studio; a video from elsewhere keeps its sound.
2. When the voice cannot be measured or cleaned, the video is still made, and a warning says so.
3. Engines may get `STUDIO_VOICE_PROFILE` (the settings to use), `STUDIO_SOUND_PYTHON` (what runs the clean-up) and
   `STUDIO_STYLE_DEVICE` (`CPU`). A `make_video` job sets them; the other kinds that make videos do not yet. A value from
   outside is removed.
4. Before a picture style is drawn, the Studio draws one small test picture with it (`studio/jobs/style_device.py`). When the
   graphics cannot, the processor draws the style and a note says that it takes longer.
5. `voice_strength` ("auto", "light" or "strong") and `remove_echo` (bool, off) say how. Two new optional parts, `voice_tools`
   (ONNX Runtime) and `voice_models` (two small networks), together `tools()["voice_tools"]`, do the noise and the echo. The
   owner chose them in a blind listening test (Dec 25, 2026). `STUDIO_VOICE_TOOLS`, `STUDIO_VOICE_NOISE`,
   `STUDIO_VOICE_STRENGTH` and `STUDIO_VOICE_ECHO` carry this to `voice_clean.py`. Without the parts a video is still made, with
   the older noise step. Nothing waits for them: `studio/setup/packs.py` lists them as `OPTIONAL`, so "all parts are here"
   does not count them, and Settings offers them on a computer that got the Studio before they existed.
6. Record has "Check microphone": a few seconds of quiet, then of talk. It says when the sound is weak, distorted, noisy or
   echoey. The sound is kept in memory only. It never stops a recording.

7. A take recorded with a microphone that had a sound check keeps `<take>.voice.json` beside it: the settings that were in use
   (`studio/rooms/mic_settings.py`). When they ask for it, `<take>.voice_raw.wav` (without the system's voice processing) and
   `<take>.voice_second.wav` (a second microphone) are there too. They are no takes, and no new take gets their number. Until a
   take has passed its check or its recovery they stay in its capture folder. A problem with one never stops a take.
8. With `voice_cleanup` on, `make_video` uses `<take>.voice.json` before `voice_profile.json`. `studio/jobs/voice_track.py` first
   makes one voice track, exactly as long as the take's own sound and in time with it, and `STUDIO_VOICE_TRACK` names it for
   `edit_take.py`. Words, cuts and timing still come from the take's own sound. A raw recording that cannot be lined up is not
   used: a warning says so and the take's own sound is measured instead. With `voice_cleanup` off, the video has the take's own
   sound and none of these files is used.
9. The sound check runs `sound_check.py` in the engine's Python, outside the job queue (`studio/rooms/sound_check_run.py`), with
   the same `STUDIO_VOICE_*` variables as `make_video`. Its profiles hold no `auto`.

Why: people with a cheap microphone get the voice clean-up by itself, and Record warns about noise, echo or a
weak level before a take.

## Amendment 19 (Dec 25, 2026): fixing the video in one path

**Changes:** amendment 4 (kinds and params), CONTRACT_jobs.md sections 8, 9.1, 9.3, 9.4, 9.5 and 9.11.

1. `docs/EDIT_DESCRIPTION.md` is the form of an edit's own account, of problems and of repairs. `studio/jobs/timeline.py` reads it.
2. `make_video` takes these optional params. Missing means as before, so older versions and their revisions do not change.
   - `pauses`: "keep" (every pause as recorded), "tidy" (the long ones, as before) or "tighter".
   - `fix` (bool): faults are looked for before the video is made and repaired in the plan. After the final check the video
     is made again at most once. RESULT gains `"fixes": "<edit>/fixes.json"`.
   - `caption_words`: `[{"t", "lines"}]`, the person's own wording for the caption at that take second.
   - `cuts`, `pickups` and `voice` as in amendment 4. A `voice` file is compared with the edit's own voice first. It is
     lined up when it was only moved, and refused, with the reason, when it does not fit.
3. New kind `hand_off`. Params: `edit`, `shape`, `program` ("resolve", "premiere", "finalcut", "kdenlive", "shotcut" or "other"),
   optional `raw` (bool, the camera files instead of the graded ones) and `copy_clips` (bool). RESULT:
   `{"folder", "file", "notes": [...]}`. Notes say what that program does not take over.
4. The kinds `fix`, `make_fix_review` and `apply_review` are retired: they are refused, and saved jobs of those kinds still open.
   Making, fixing and reviewing in one go is a `make_video` with `fix` and then a `review`, which asks before anything is sent.
   A review's suggestions reach a video only through what the person picked.
5. `noisy_room` stays readable in older jobs. The sound work replaces its control.
6. A job's engines get `TAKEEDITOR_FFPROBE`, the `ffprobe` beside `TAKEEDITOR_FFMPEG`, when there is one (section 8).

Why: the owner decided that version one holds everything the Teleprompter and the Take Editor could do, with better methods where
a review of the methods found one, and approved the plan that followed on Dec 25, 2026.

## Amendment 20 (Dec 25, 2026): pictures and music, with or without an AI

**Changes:** amendment 4 (kinds and params), CONTRACT_jobs.md sections 6, 9.7 to 9.11, and CONTRACT_project.md section 6 (who calls `accept`).

1. `docs/PICTURES_AND_MUSIC.md` holds the files, the engines' commands and lines, and the jobs. It replaces sections 9.7 to 9.10
   and the two `approved.json` lines and the `moments.json` line of section 6. Files of version 1 still open.
2. Three new kinds: `broll_search` (a person's own search words, no AI), `music_list` and `music_preview`. `broll_find` and
   `broll_search` take `with_credit` and `share_alike`. `broll_apply` and `music_apply` take `shapes` and make each shape;
   `music` or `pictures` true makes the version with both. `music_find` takes `folder` and `make_folder`. The params `corner` and `on` are gone.
3. The ask kind `send` may carry `"search": true`: the exact search words and the libraries they go to. Nothing is searched
   without a yes for that search, also with no AI chosen. A `broll_find` therefore asks twice.
4. `Project.accept(edit, shape, variant)` with "plain", "broll", "music" or "broll_music". That version is watched and exported.
5. A licence is accepted only when it is on the exact list, `engines/takeeditor/media_licences.json`. It is read again at the download.
6. What was laid on a video is written in `_build/<video>_layers.json`, in frames and samples of the edit. The edit's own account does not change.
7. `finished/` holds one credits file for each video, `<video name> - credits to paste in the description.txt`. An export keeps the
   size and time of the file it was made from, so a video that was made again is "out of date" and can be exported again.
8. `broll_run.py`, `broll_window.ps1`, `music_run.py` and `music_window.ps1` are gone: the Pictures and Music pages replace them.

Why: version one holds everything the Take Editor could do, as the plan that the owner approved on Dec 25, 2026 says.

## Amendment 21 (Dec 25, 2026): taking a take

**Changes:** CONTRACT_project.md (takes), CONTRACT_settings_providers.md (settings). **Streams:** A, B, E.

1. While a take runs, its folder `takes/<take>-<random>/` holds `clock.jsonl`: when each picture and each block of sound came,
   on one clock (`time.perf_counter_ns`), and the events `record`, `text` (the countdown is over), `cue` (the row of the script),
   `marker`, `pause`, `resume`, `bad` and `stop`. `studio/rooms/take_clock.py` reads it, also when a crash cut it short.
2. When a take is saved, `timing.json` beside it says how picture and sound fit: `start_offset`, `gaps`, `drift_ppm`,
   `picture.rate`, `clock_points` (`[[perf_counter_ns, seconds in the take], ...]`) and `problems`, in sentences.
   `studio/rooms/take_repair.py` corrects small faults in the sound and copies the picture as it is. The recorder's own file stays.
3. A take in `project.json` may have `text_starts` (seconds), `markers` (seconds), `timing_repaired`, `timing_notes`, `frame_rate`,
   `ended_early` (why, or "") and `marked_bad`. All are optional. `recording.json` also has `cues`: `[[seconds, row], ...]`.
4. `marked_bad` true or false decides `flag`: "BAD" or "". Without it a file name that ends in `_BAD` counts, as before. The
   mark can be taken back, and the file is not renamed. `Project.mark_take(relative, bad)` sets it.
5. `project.json` may have `sound_takes`: recordings of the microphone alone, `takes/<script>_take_NN.wav`, with the same
   fields. `Project.sound_takes()` lists them. They are not in `takes()`, because no video can be made from them.
   Pictures and sound-only takes share one row of numbers.
6. Settings have `record`: `countdown`, `tail`, `stop_at_end`, `warn_seconds`, `review`, `height`, `camera`, `mic`
   (`{"id", "name"}`), `sound_only`, `mode` and `pace`. `studio/rooms/record_options.py` gives what is missing. A camera or a
   microphone that was used and is not connected stays chosen, and the Studio waits for it. It never takes another one by itself.
7. A camera or microphone that stops, or a disk that is nearly full, ends the take. What was recorded is saved like any take,
   and `ended_early` says why.

Why: version one holds everything the Teleprompter and the Take Editor could do.
The plan for it was approved on Dec 25, 2026.

## Amendment 22 (Dec 25, 2026): the script strip and voice follow

**Changes:** amendment 10 (the list of parts) and the settings file. Nothing in the job contract changes.

1. The strip's choices are kept under `prompt` in the settings file. `studio/rooms/prompt_settings.py` holds the list, the
   limits and the defaults. A value that is missing or damaged gives the default. `prompt.places` keeps the middle of the strip's
   top edge for each screen and camera. No key holds words of a script.
2. Lines are at most `prompt.phrase_chars` letters long, 18 by default and 44 before. `cue_word_counts` in a take still tells where
   its events stand, whatever the length was. The length does not change during a take.
3. The speech worker reads `<generation: 4 bytes, little endian><100 ms of 16 kHz mono signed 16-bit sound>` and writes the lines
   `ready`, `heard <generation> <words>` and `quiet <generation>`. It ends when its input closes.
4. New optional part `model_moonshine` (Moonshine streaming tiny, MIT, 178 MB), listed as `OPTIONAL` like the voice cleaner. It
   follows the voice while a person records. Without it the worker uses the Whisper model that every install has, which follows
   about three seconds behind and can miss words. Transcripts of takes are always made with Whisper.
5. The microphone that moves the words may be another than the one that records (`prompt.follow_mic`). Its sound goes to the local
   recognizer only. It is never saved.
6. On Windows, keys registered with `PromptStrip.add_global_action` work while another program is in front, only while Record is
   open and while the key does something. A key that another program holds is named in the strip's options.
7. Click-through is never saved. While it is on, Record shows a button that ends it, and docking or closing ends it too.
8. A script can be opened from a text, Markdown, Word (.docx) or OpenDocument (.odt) file. It is read into the project's own script, and the file
   itself is not changed. What was left out, such as footnotes, is told.
9. While camera 2 records, or runs in practice, the strip stands at camera 2 for the rows that `row_cameras` gives to it, and goes
   back after them. Its place there is `prompt.places["<screen> | camera 2"]` on `prompt.second_screen`. Until the person chose
   one, it is the middle of another screen's top edge. With one screen and no chosen place the strip stays.
   `prompt.follow_camera` turns this off.
10. The usual text size is 1.6 cm, or as large as the words' longest row allows. Private cues do not count, and long ones are
    drawn smaller.

Why: step 4 of the plan for version one (Dec 25, 2026), which holds everything the two older programs
could do.

## Amendment 23 (Dec 25, 2026): a second camera

**Changes:** CONTRACT_project.md (takes), CONTRACT_settings_providers.md (settings), engines/PATCHES.md (patch 11).
**Streams:** A, B, D, E.

1. The second camera records in a process of its own (`studio/camera2/recorder.py`), without sound, on the same clock as
   amendment 21 (`time.perf_counter_ns`). A take never waits for it, and never fails because of it.
2. In the take's own folder it leaves `cam2.mkv`, `cam2_frames.csv` (`n,camera_us,arrival_ns,stamp_us`) and `cam2.json`
   (`done`, counts, the delay that was known). They stay, like the main camera's own file.
3. After the take is saved, `studio/camera2/after.py` makes `takes/cam2/<take>.mp4` and `.json` from them, one take at a time.
   It pauses while a take runs, and goes on after a crash or a restart. `cam2_done.json` in the take's own folder says what
   came of it: `{"got", "lost"}` or `{"problem"}`. `"marks_lost": true` is added when the script gives lines to camera 2, but when
   they were read is not known. The rows of the take's cues are found by its `cue_word_counts`. Until then Edit does not make a video of that take.
4. `takes/cam2/<take>.json` has `"schema": 2` when the Studio made it. Picture k shows the second k/rate of the take, so start and
   drift are corrected already and `lag` is 0. There is no sound track (`"sound": false`). New fields: `rate`, `camera`,
   `covers` (`[from, to]`), `gaps` (`[[from, to], ...]`, never shown), `clock` (`drift_ppm`, `error_ms`, `how`), `frames`,
   `lines` (`[{"text", "from", "to", "camera"}]`), `spans_from` and `delay`. A file without `schema` is from the old
   Teleprompter: it has its own sound, and is lined up by that sound as before.
5. `delay` is `{"after_main", "how", "spread"}` in seconds, or null when nothing measured it. The engine also measures from lips
   and head movement. A delay that nobody could measure is said in the edit's notes. It is never taken for zero in silence.
6. `{camera 2}` in a script gives that line to camera 2, `{camera 1}` ends it. `{cam 2}` works as well. The prompt
   shows "Look at camera 2" there. Without a script, `lines` is the take in pieces of about 10 seconds.
   After the take, Edit's "Camera for each line" changes the choice. What the pictures suggest is shown, never applied.
7. `record.second_camera` is `{"id", "name"}`. A chosen camera that is not connected stays chosen. `camera_pairs.json` in the
   Studio's data folder keeps, for each pair of cameras and height, the delay and the result of the camera test.
8. The colour of camera 2 is matched with a bounded gain for each colour and one bounded contrast (`grade_take.py --contrast`).

Why: the owner decided that version one holds everything the Teleprompter and the Take Editor could do, and approved the plan that
followed on Dec 25, 2026.

## Amendment 24 (Dec 25, 2026): light before and during a take

**Changes:** CONTRACT_settings_providers.md section 2 (new group). **Streams:** A, C.

1. `studio/light/` is new. The recording window uses one object of it, `LightKit(owner, settings, sink, camera, strip)`:
   its `button` opens the light page, `box` switches the screens as a light on and off (or opens the page at the test, when
   this camera and these screens were not tested), `picture()` says whether the camera's picture runs, `needs_picture` is
   emitted when one of the two needs it, and `ready()` comes when it runs; `uncover` is a second button that shows covered screens again (so does the key L),
   `note()` is a sentence to show before a take, `take(True)` and `take(False)` stand around a take, `details()` is for
   the take's record and stays right after the take, `warning` is a sentence for the take's card, `camera_off()` comes
   before the picture stops while the window stays open, and `close()` before the camera is stopped for good. The `sink` carries the camera's own picture, not mirrored.
2. Settings gain the group `light`: `black_takes` (true), `all_screens` (true; `every_screen` of the first builds is no longer read), `screen_light` (false), `style`
   ("natural", "beauty", "even", "cinematic", "dramatic"), `key_side` ("auto", "left", "right", the person's own side),
   `mains` (0 = leave alone, 50 or 60), `style_color` (true: with the screens lit, the camera lock holds the white balance that
   gives the skin the warmth of the style, measured against the same skin on automatic) and `map` (the last screen test, or null). A map holds for one camera and one
   set of screens, named in its `where`; anywhere else the screens stay dark until they are tested again. All screens are covered in a take, black or lit, and what one
   shows does not change when the words move to another. A map counts each screen beside the first (up to two) as one more
   area; its `screens` names them in that order. A take's `screen_light` holds the six levels of the first and one for each other.
3. Light is measured in linear light. What could not be measured is said, never guessed.
4. The camera lock changes a camera's own settings only after it has written down how they were, in
   `<data>/camera_settings_to_restore.json`. The file goes when the camera has confirmed that all is back. The next
   recording window repairs what a crash left. Nothing is called locked that the camera did not confirm.
5. Nothing is downloaded and nothing leaves the computer. Windows only: elsewhere the camera stays on automatic.

Why: the approved plan for version one, step 6 (Dec 25, 2026).

## Amendment 25 (Dec 25, 2026): picture styles without Blender

**Changes:** amendment 4 (the params of `make_video`), amendment 5 (the pack list and `tools()`), amendment 18 (points 3 and 4).

1. `make_video` takes an optional `look_version` (1 or 2). 2: `studio/look` puts the style on. Missing or 1: Blender does, with
   `grade_take.py` and its old film curve, exactly as before, so older versions and their revisions keep their picture. The
   window gives new versions 2. Nothing changes the number of a version that exists.
2. With 2, `studio/look/grade.py` runs for the main camera, the second camera and every pickup, in the Studio's own Python. It
   has the options of `grade_take.py`, and the same order: gain on linear light, the blues, then the look. Each result has
   the rate the plan gives that recording. Each frame shows what the camera saw at that time, also when a camera kept no even rate.
3. With 2, no depth pictures, softened masks or focus track are made, and no lossless movie for the face: the face is adjusted in
   the same pass, and in pickups too. The test picture and `STUDIO_STYLE_DEVICE` (amendment 18) are for version 1 only.
4. A style is written as a file of sliders before `make_edit.py` starts (`studio/jobs/fit_style.py`). One that cannot be fitted
   to the recording is used as it is, and a note says so. `look` may also be `saved:<name>`, one of the person's own looks, or a
   file of sliders inside the project. With the optional `look_settings` (`{slider: number}`, only with version 2) these are the
   sliders and nothing is fitted; `look` then still says which style they came from.
   `look_light` ("glamour", "dramatic" or "") is what such a look does to the light on the face besides its sliders. Missing: by
   the style's name, or as the saved look has it.
5. The stamp beside a graded picture (`..._graded_<look>.mp4.json`) has `look_version: 2` and `studio_matte`, so a picture graded
   by Blender is never used again for one of these, nor one without blur after the network has been fetched.
6. New optional part `matte_model` (RobustVideoMatting, GPL-3.0, 15 MB). `tools()["matte"]` is its file when it and
   `voice_tools` (ONNX Runtime) are both here, else None. Without it a style has no blur, and one note says so.
   `packs.OPTIONAL` holds all optional parts, `packs.VOICE` and `packs.MATTE` those of one thing.
   `services.extras_missing()` still means the voice cleaner; give it `packs.MATTE` or `packs.OPTIONAL` for the others.
7. `grade.py` prints `GRADE <n> / <total>`, `GRADE note: ...` for the person, and as its last line, when it stops, one sentence
   that says why.

Why: the owner approved step 7 on Dec 25, 2026. Blender put a film curve on every style that nobody had asked for (white fell from 255
to 196), and took about a second for each frame without a graphics card.

## Amendment 26 (Dec 25, 2026): the podcast

**Changes:** amendment 4 (kinds and params) and CONTRACT_jobs.md section 9.

1. New kind `podcast`. Params: `out` ("podcast/v001", a folder that holds no finished podcast) and `episode`, the request of
   `docs/PODCAST.md`. `studio/jobs/podcast_request.py` refuses a file outside the project, an unknown field and a number out of range.
2. RESULT: `{"account": "podcast/v001/podcast.json", "mp3": "podcast/v001/<name>.mp3"}`. ARTIFACT role `podcast` is the MP3.
   The account is written last: a folder without it is not a finished podcast.
3. It needs the parts `engine_site`, `model_whisper` and `model_wav2vec2`, and FFmpeg. It does not need Blender. The voice cleaner is optional.
4. Nothing is sent anywhere, and no AI is asked. Possible slips are listed. One is cut only when the person picked it, and the podcast
   is then made again as a new version.
5. `podcast/_work` holds cleaned voices and heard words, to be quick the next time. It can be deleted.

Why: version one holds everything the two older programs could do. The podcast is the eighth step of the plan
approved on Dec 25, 2026.

## Amendment 27 (Dec 26, 2026): one picture size

**Changes:** amendment 4 (the params of `make_video`).

1. `make_video` takes an optional `one_size` (true or false). True: every shot of a camera has the same size, from start to end,
   whatever the plan, the automatic fixing or a review would ask for. Missing or false: as before, closer shots at some cuts.
2. The window gives new videos true, unless the person chose "Closer at some cuts". A version from before keeps what it had when
   it is changed in Cuts and captions or Review.
3. The plan then has `one_size: true`. A review offers a dissolve or a straight cut there, and no other size.

Why: the owner does not want the picture to zoom in and out on a face (Dec 26, 2026).

## Amendment 28 (Dec 26, 2026): the person's own prompt for each expert

**Changes:** CONTRACT_settings_providers.md section 2, amendment 4 (the `ai` part of `job.json`).

1. New setting `ai.expert_prompts`: `{reviewer: text}`, empty at first. A reviewer that is not named uses the Studio's own text
   (`ROLES` in `studio/jobs/studio_review.py`). A text is not blank and has 8,000 letters at most. Like every setting, it is refused
   when it holds something shaped like a key. An entry in the file that breaks these rules is left out and logged.
2. `ai.expert_prompts` in `job.json` is a copy of the valid entries at the start of the job. The review writes them to
   `jobs/<id>/expert_prompts.json`, and starts `studio_review.py --prompts <that file>`. With no own prompt there is no file and no option.
3. Only the text of the expert's job is replaced. The common rules before it, and the facts and the form of the answer after it, stay.
4. A round keeps `expert_prompts.json`, the own prompts it was made with. An unfinished round made with other prompts is not
   continued: a new round is made, and every expert is asked again.
5. The question before sending names the experts that use an own prompt. So do the note for an expert that gave no usable answer, and
   the Review page.

Why: the owner asked to read and edit what each expert is told, in Settings (Dec 26, 2026).

## Amendment 29 (Dec 26, 2026): Claude Code and Codex in one review

**Changes:** CONTRACT_settings_providers.md sections 2 and 3, amendments 14 and 28 (the `ai` part of `job.json`).

- New setting `ai.reviewer_ai`: `{expert: "claude_code" or "codex"}`. The expert's model stays in `ai.reviewer_models`, under
  that AI. An expert that is not in it follows the AI in use, as before. Only the two AIs that run on a plan can be picked.
- `providers.choose_reviewer_model(expert, model, provider_id=None)`: with `provider_id` the pick belongs to that AI, whichever
  AI is in use. `providers.reviewer_picks()` gives `{expert: (AI, model)}`. `reviewer_models()` keeps its meaning.
- A review's `ai.name` names every AI that gets something ("Claude Code CLI and Codex CLI"), and `reviewer_models` names the AI with
  the model when there are two. The review does not start when an AI it needs is not ready. The relay sends each expert's request to
  its own AI, and asks Codex for its allowance before each request to Codex. Other jobs use the AI in use only.
- `ai.asks` in `job.json` is `{expert: {"name", "cost_basis"}}`. A review that goes on after a stop names only the AIs that still get something.
- Claude Code gets only the models of the Studio's list (`NOT_ON_PLAN` in `kinds.py`), also when another name was typed or written
  into the settings file: it can bill others beyond the plan.
- Codex's models come from the installed Codex (`model/list` of `codex app-server`; no message is sent to a model). The list in
  `kinds.py` is used only until Codex has answered, or when it cannot.
- Review shows all six experts: what each found, that it found nothing, that it was not asked, or that it gave no usable answer.
- An expert's `cannot_tell` counts when it is `true` or a sentence. The full-size frames it asks for were already in the question
  before sending.
- `review_selection` can pick a `look_tweak` (one slider, one bounded step, for this version only) and two or more shot sizes that
  are only possible together. A shot is never offered the size of a shot beside it on the same camera.

Why: the owner wants to pick the AI as well as the model for each expert, and Astra was missing from a list written by hand. The
owner also doubted that all experts ran. All six had, but four requests for a closer look were passed over, the colorist's fixes
had nothing to tick, and one offered shot size made a jump.

## Amendment 30 (Dec 26, 2026): cuts belong to the recording

1. New project option `decided`: `{take: {"cuts": ["12.500-14.000"], "left": [...]}}`, in seconds of the recording. `cuts` is what the
   person wants out, `left` what they said stays in (a cut put back, or "Leave it in" beside a repeat). It is written at each such
   choice, made into a video or not, and when a version is finished. A project without it is read from its versions.
2. `Make the video` sends `cuts` from there and from the version kept now, unless the person unticks it. The Cuts and captions page
   of any version has them asked for already. A version from picked suggestions changes only those, and says which cuts wait.
3. In `words.json` a repeat of one word against a script may have `run`, the middle of each of the equal words, and `over`, how many of
   them are too many: with that many of any of them out, it is said as often as it is written. `counted: true` says that doubled words were counted against the script. A plan that is made anew
   with a script hears the words again when this is missing.

Why: cuts had to be picked again for each version, and a word said once more than the script has it was not found.

## Amendment 31 (Dec 26, 2026): a review speaks while it runs, and a stop keeps the answers

**Changes:** CONTRACT_jobs.md sections 3 and 9.6.

- `studio_review.py` prints one line before and one after each request (`STUDIO asked | answered | unreadable | failed <expert> ...`). The
  review job turns them into `SUB` ("2 of 6 answered. Working now: ...") and a `NOTE` for each answer, with its seconds and findings.
- A `NOTE` says why an expert is asked twice: its answer was not in the form asked for, or it wants full-size frames. An answer that
  could not be used is kept in the round's folder as `unreadable_<expert>_<try>.txt`. A plain line break inside a text no longer spoils one.
- A review that is stopped after at least one answer is put in order without sending anything. The job still ends `CANCELLED`, with a `RESULT`
  before it that has `unfinished`: the experts who had not answered. The round's folder has `unfinished.json`: `missing`, `failed` (asked,
  but no answer) and `closer` (asked for full-size frames and did not get them). A continued round keeps the note while something is missing.
- The next review of the same video goes on with that round and asks only the missing experts, when one of them is picked.
- The runner waits up to 30 seconds, not 5, for a stopped review.

Why: the owner's first review with two AIs said nothing for two minutes, was stopped just before its end, and lost six answers.

## Amendment 32 (Dec 26, 2026): caption fixes from a review belong to the recording

1. New optional param of `make_video`, `caption_fixes`: `[{"t", "lines"}]` in seconds of the recording, with `"t0"` and `"t1"` when
   the caption also moved in time, and `"words": true` for another wording. It holds every caption fix that is wanted, in the order
   they were chosen, those in `caption_words` too: the newest is last and wins. What a new review changed comes after them.
2. A line break is used only where its words still stand together (`"kept": true` in the file of fixes), and the two halves of a moved
   phrase both or neither. It comes after the plan: with it the cuts stay as they were.
3. When the param is there, also empty, the caption fixes in the earlier version's `review_fixes.json` do not come along by themselves.
   Without it everything is as before.
4. `decided` (amendment 30) gets `captions` for each recording, in the same form and order. Without it they are read from the newest
   finished version whose review changed some.

Why: caption fixes picked in a review were lost when the cuts were planned anew, and the next review asked for them again.
