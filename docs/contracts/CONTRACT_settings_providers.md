# Contract: settings and AI providers (version 1)

Three promises this contract exists to keep:
1. The person picks their AI once, in the app, and **every** feature obeys it.
2. Nothing of theirs is sent anywhere without a yes, each time. "No AI" sends nothing.
3. A key is never in a file the app writes.

## 1. Where things are kept
| What | Where | Why |
|---|---|---|
| Settings | Windows `%APPDATA%\Studio\settings.json`, Mac `~/Library/Application Support/Studio/settings.json` | small, the person's choices, safe to copy |
| Keys | the system keychain: Windows Credential Manager, macOS Keychain. Service name `Studio`, account = the provider id | the system guards it; other programs and backups do not see plain text |
| Tools, models, caches, logs | Windows `%LOCALAPPDATA%\Studio\`, Mac `~/Library/Application Support/Studio/` and `~/Library/Caches/Studio/` | large, tied to this computer |
| Per-video AI record | `<project>/ai_use.json` | travels with the video |
| The engines' settings file | `<project>/editor_settings.json`, made by the app before each job (section 7) | the engines read it; it never holds a key |

Access to the keychain goes through one small module (`studio/settings/keys.py`) with three calls: `save`,
`has`, `forget`, plus `read`, which only the provider layer may call. The planned library is `keyring`
(general knowledge: it fronts both systems' keychains; its licence and its behaviour inside a packaged app on
both systems must be checked before it is relied on).

A key is never: written to settings.json, a project, a job file or a log; put on a command line; put in the
environment of an engine; shown again after it is saved (the screen says "A key is saved" and offers Replace and
Forget).

## 2. settings.json
```json
{
  "schema": 1,
  "first_run_done": true,
  "ai": {
    "provider": "none",
    "model": "",
    "base_url": "",
    "reviewers": null,
    "review_pictures": true,
    "second_look": false,
    "most_tokens_per_review": 200000
  },
  "edit": {"fix_rounds": 3, "shapes": ["16x9", "9x16"], "look": "none"},
  "broll": {"with_credit": false},
  "music": {"folder": ""},
  "folders": {"projects": "", "blender": "", "ffmpeg": ""},
  "advanced": {"ai_command": ""},
  "migrated_from": null
}
```
- `ai.provider`: `none`, `claude_code`, `anthropic`, `openai_compat`, `gemini`.
- `ai.base_url`: only for `openai_compat`. An address on this computer (`localhost`, `127.0.0.1`) marks the
  provider as local: nothing leaves the PC, no key is needed, and the cost is shown as "free: runs on this computer".
- `ai.reviewers`: null means "the engine's own default set". Otherwise a list from: showrunner, copy-editor,
  mastering-engineer, picture-editor, colorist, qa.
- Empty `folders.*` and `music.folder` mean the default (the music default is `Music\Video Music` in the user
  folder: music_find.py).
- Written the same safe way as project.json: temporary file, then swap, old copy kept as `.bak`.
- Unknown fields are kept. A newer `schema` is refused with a plain sentence and nothing is changed.

### Bringing in editor_settings.json
Offered once, on first run, when a Take Editor settings file is found (the person points at the TakeEditor
folder or a takes folder's parent), and from Settings > "Bring in my Take Editor settings". The old file is read
and left exactly as it is.

| editor_settings.json (keys verified in agent_edit.py, review_run.py, broll_find.py, music_find.py, settings_window.ps1) | settings.json |
|---|---|
| `ai`: `off` | `ai.provider`: `none` |
| `ai`: `claude_code` | `claude_code` |
| `ai`: `anthropic_api` | `anthropic` |
| `ai`: `openai_api` | `openai_compat`, with `ai_url` -> `ai.base_url` |
| `ai`: `command` | `none`, and `ai_command` is kept in `advanced.ai_command`. The app says: "Your old setting ran another program as the AI. The Studio does not do that yet. Pick an AI." |
| `ai_model` | `ai.model` (the short names `sonnet`, `opus`, `haiku` are kept as they are; the provider turns them into full names) |
| `ai_tier`: `text` / `pictures` | `ai.review_pictures`: false / true |
| `ai_experts` (a list, or names with commas) | `ai.reviewers` |
| `ai_rounds`: 1 / 2 | `ai.second_look`: false / true |
| `rounds` | `edit.fix_rounds` |
| `token_budget` | `ai.most_tokens_per_review` |
| `music_folder` | `music.folder` |
| `broll_with_credit` | `broll.with_credit` |

Old key files (`<user folder>\.takeeditor\anthropic_key.txt`, `openai_key.txt`: review_run.py) are not read
without asking. If one exists the app offers: "Move this key into your computer's keychain?" On yes it is saved
to the keychain; the file is left for the person to delete, and the screen says so.
The Teleprompter's own `settings.json` (window position, camera, microphone, light panel) is a Phase 2 matter.

## 3. The provider interface
One Python package, `studio/providers/`. Every AI is one class with these five calls. Nothing else in the app
talks to an AI.

```python
class Provider:
    id: str                      # "none", "claude_code", "anthropic", "openai_compat", "gemini"
    name: str                    # shown to the person: "Claude, through your Claude Code sign-in"

    def status(self) -> Status
        # ready | needs_key | needs_sign_in | not_installed | cannot_reach, with one plain sentence and the next step.
        # Sends nothing of the person's. May look for a program or ask the keychain whether a key exists.

    def models(self) -> list[Model]
        # id, label, takes_pictures (bool). A fixed list in Phase 1; openai_compat also accepts a typed name.

    def estimate(self, req: Request) -> Estimate
        # Local arithmetic only. Sends nothing. See section 5.

    def complete(self, req: Request, cancel) -> Reply
        # The one call that sends. Refuses unless the consent gate holds a yes for req.job_id (section 6).

    def test(self) -> Reply
        # "Check my AI": one tiny fixed request ("Reply with the word ready."). Asked for with its own yes.
```
```
Request:  job_id, purpose ("review:colorist", "broll", "music", "test"), model, text, pictures (list of JPEG bytes),
          most_output_tokens
Reply:    ok, text, tokens_in, tokens_out, cost_usd (or None), model_used, seconds,
          stop ("end" | "length" | "refused" | "error"), error (one plain sentence)
Estimate: tokens_in, most_tokens_out, usd_low, usd_high (None when no price is known), basis (a sentence)
```

### The five providers
| id | How it sends | What the person does once | Notes |
|---|---|---|---|
| `none` ("No AI") | never | nothing | `complete` always refuses. The relay is not started. AI jobs are not offered in the rooms |
| `claude_code` | runs the `claude` program the person has installed and signed in to, once per request, with the flags the engines use today (review_run.py: `-p --output-format json --model <m> --tools Read --allowedTools Read --permission-prompts none --strict-mcp-config --setting-sources user --no-session-persistence`), the text on its input, the pictures as files in a temporary folder it may read | installs Claude Code and signs in there. The app never sees a password or a key | reads `usage` and `total_cost_usd` from its JSON answer, as the engines do. `status` = `not_installed` when `claude` is not on the path |
| `anthropic` | HTTPS to Anthropic's Messages API with the key from the keychain | pastes a key | request shape as review_run.py builds it today (pictures as base64 JPEG, then the text). Header names, version string and model names must be taken from the current official documentation, not from this file |
| `openai_compat` | HTTPS (or plain HTTP to this computer) to `<base_url>/chat/completions` | pastes a key, or for a local model gives the address (Ollama: `http://localhost:11434/v1`, as the READ ME says) and a model name | covers OpenAI, Ollama, LM Studio and anything that speaks the same form. No key is sent when none is saved |
| `gemini` | Google's Gemini API with the key from the keychain | pastes a key | General knowledge: Google offers an OpenAI-compatible address for Gemini. If the current documentation confirms it, this class is `openai_compat` with a fixed address. If not, it speaks Google's own form. To be checked before it is written |

Not in Phase 1: the old `command` provider (any program as the AI). Its consent story is weak ("where it goes
is up to that program") and an average person cannot set it up.

The build list (item 3) asks for **real tests** of Claude, OpenAI, Gemini and a local model. Each provider is
done only when `test()` and one real review have run against the real service, with the reply, the token counts
and the bill recorded (WORKSTREAMS, stream C).

## 4. One layer for every engine: the relay
Today (verified): review_run.py can use Claude Code, the Anthropic API, an OpenAI-compatible API, a command, or
manual paste. broll_find.py and music_find.py accept only Claude Code or manual paste, and since Dec 19 refuse
anything else. Three engines, three behaviours.

Phase 1 rule: **an engine never talks to an AI service.** It talks to the app, and the app talks to the AI.

The **relay** is a tiny web server inside the app's UI process, on `127.0.0.1` and a free port. It opens when a
job that may use an AI starts (the engine needs the address on its command line), refuses every request until
that job has a yes, and closes when the job ends. With "No AI" it never opens.

- It accepts `POST /v1/chat/completions` in the form review_run.py already sends for `openai_api`: a `model`,
  and one user message whose content is a list of `{"type":"text","text":...}` and
  `{"type":"image_url","image_url":{"url":"data:image/jpeg;base64,..."}}` parts.
- It answers in the form review_run.py already reads: `choices[0].message.content`,
  `choices[0].finish_reason` (`stop`, `length`, or `refusal`), `usage.prompt_tokens`, `usage.completion_tokens`.
  A failure is an HTTP error with `{"error":{"message":"<plain sentence>"}}`, which review_run.py prints.
- Every request must carry `Authorization: Bearer <the job's token>`. A wrong or missing token gets 401.
  The token is a fresh random word per job, held in memory and in that job's job.json.
- It serves three requests at once (review_run.py asks three reviewers at a time) and allows 15 minutes each
  (the engine's own limit).
- It turns each request into a `Request`, calls the chosen provider's `complete`, counts the tokens against
  `most_tokens_per_review`, writes `ai_use.json`, and answers.

How each engine is routed:
| Engine | Run as | AI traffic |
|---|---|---|
| review_run.py | `--provider openai_api --api-url http://127.0.0.1:<port>/v1 --model <the chosen model>`, bearer word = the token (in `OPENAI_API_KEY` for that one process) | every reviewer's request goes to the relay |
| agent_edit.py (make, fix, then review) | `--ai openai_api --ai-url <relay>/v1 --ai-model <model>`; it passes these on to review_run.py | the same |
| broll_find.py | `--ai manual` (writes `PASTE_broll.md`, sends nothing), then `--ai manual --search-only` | the job host posts the text of `PASTE_broll.md` to the relay and saves the reply as `moments.json` |
| music_find.py | `--ai manual` (writes `PASTE_music.md`), then `--reply <file>` | the job host posts the text of `PASTE_music.md` to the relay and saves the reply |

So the person's choice reaches all four the same way, Claude Code included, and no engine is edited.
The engines' own Claude Code and API paths are never used: the host removes `ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`, `ANTHROPIC_BASE_URL` and `OPENAI_BASE_URL` from every engine's environment and always names
the provider on the command line, so nothing can fall through to a service by itself.

Manual paste stays as a visible last resort in the Review room ("I will paste it into a chat myself"): the app
runs the engine in its manual mode, shows where the PASTE files are, and sends nothing.

## 5. The cost estimate
The fault to fix: cost is stated four different ways today and "tokens" means nothing to the person.
One sentence, in money first, before every send:

> "This will cost at most about 31 cents." (basis: Anthropic's price list as of Dec 1, 2026)

- `estimate()` is arithmetic on this computer: the text's characters divided by 4, plus 1,300 for each small
  sheet picture and 2,100 for each full-size frame (the engines' own rule: review_run.py), times the price.
  For a review the count comes from the engine's own printed estimate (CONTRACT_jobs.md 9.6), so the app and the
  engine cannot disagree.
- Prices live in `studio/providers/prices.json`: per provider and model, dollars per million tokens in and out,
  the date checked and the page it came from. **Every number in it must be copied from the provider's own
  pricing page at release time. None may be written from memory.** A model with no entry shows "price not known"
  and the token count, never a guess.
- Basis sentences: a price list and its date; "counts against your Claude plan; no separate bill" for
  `claude_code` (the amount Claude Code reports afterwards is shown as "worth about"); "free: runs on this
  computer" for a local address.
- After each send the real figures from `Reply` go into `<project>/ai_use.json`:
  `{"total_usd": 0.27, "uses": [{"when", "job", "purpose", "provider", "model", "to", "sent": ["captions", "measurements", "12 small pictures"], "tokens_in", "tokens_out", "usd", "basis"}]}`.
  The project page shows "AI for this video so far: about 27 cents". That is the "one price per video".
- Some providers offer a call that counts tokens exactly. Using one would itself send the content, so it is not
  used for the estimate.

## 6. The consent rule
1. **Nothing is sent without a yes.** The yes is asked once per job, before the engine reaches the point of
   sending, with: who it goes to, exactly what goes, what does not go (the video and the sound never do), the
   most it can be, and the most it can cost. This is the `ASK ... {"kind":"send"}` line of CONTRACT_jobs.md.
2. **A yes belongs to one job.** It is not remembered. A setting is never a yes. A copied settings file is never
   a yes (the rule agent_edit.py has had since Dec 7).
3. **The gate is in the code path, not only on the screen.** `complete()` checks a table of job ids that hold a
   yes. The relay checks the token. With no yes there is no route out, whatever a room or an adapter does.
4. **The ceiling is enforced.** When a job's sent tokens reach `most_tokens_per_review` the relay answers the
   next request with an error and the person sees why.
5. **Other places count too.** The picture search sends search words to Wikimedia Commons, the Library of
   Congress and NASA (broll_find.py). The same question names them, under "also".
6. **"No AI" sends nothing anywhere.** None of the person's words, pictures or sound leaves the computer: no
   relay, no AI job, no picture search (it needs the AI's search words). To be exact about the rest: the app
   itself still fetches its own parts at setup (models, Blender, PyTorch) and that screen says what is fetched
   and from where. It carries nothing of the person's.
7. **A record is kept.** `ai_use.json` and the job's `events.log` say what was sent, when and to whom. Not the
   content: that is already in the project (the PASTE files and the review round folder).
8. No usage reports, crash reports or update checks are sent in Phase 1.

## 7. The engines' settings file, written by the app
Before each job the host writes `<project>/editor_settings.json` from settings.json. The engines read it from
the project folder (CONTRACT_project.md, section 2). For a job with an AI and a yes:
```json
{"ai": "openai_api", "ai_url": "http://127.0.0.1:53124/v1", "ai_model": "sonnet", "ai_tier": "pictures",
 "ai_experts": "showrunner,copy-editor,picture-editor,colorist,qa", "ai_rounds": 1, "rounds": 3,
 "token_budget": 200000, "music_folder": "", "broll_with_credit": false}
```
For every other job `"ai"` is `"off"`. Empty values are left out (settings_window.ps1 does the same).
The address is only good while that job runs. The file never holds a key. The command line always names the
provider as well, so this file is a second lock, not the only one.

## 8. What the rooms get from this layer
- `settings.get()`, `settings.set(path, value)`, a `changed` signal.
- `providers.current()`, `providers.status()`, `providers.models()`, `providers.test()`.
- `providers.estimate(req)` for the question panel.
- Key entry: a paste box that hands the text straight to `keys.save` and clears itself.
The rooms never see a key and never call `complete`.

## 9. Not verified
- Every provider against its real service. Today's engines were run for real only through Claude Code; the two
  API paths only against a stand-in (READ ME).
- That Claude Code, started by the provider class with pictures in a temporary folder, reviews as well as it
  does today when review_run.py starts it in the round folder with `Read,Glob`.
- Whether a distributed app may drive a person's Claude Code sign-in this way under Anthropic's current terms.
  It must be read in the current terms before the app offers it as a choice.
- Claude Code's command-line flags: copied from the engines as they are on Dec 19, 2026, not checked against
  its current documentation.
- Gemini's OpenAI-compatible address, and whether it takes pictures in the same form.
- `keyring` inside a packaged app on both systems; whether macOS asks the person to allow keychain access each
  time when the app is updated.
- Whether Windows shows a firewall question for a server on 127.0.0.1 (general knowledge says a loopback-only
  server does not; to be seen on a clean PC).
- The model names in the example above are the engines' short names, not checked against any provider's list.
