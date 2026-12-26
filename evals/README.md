# Evals

Quality tests for Vero's answers: facts, reasoning, critical thinking, tool use, refusals
and prompt-injection resistance. Each case runs through the real chat path (system
prompt, tools, permission checks, untrusted-content handling) in a throwaway data folder,
with nobody watching, so a tool that would write or send is only queued, never run.
The `tasks` cases are different: see [Tasks](#tasks).

## Run

```sh
make eval                       # Claude Sonnet, graded by Claude Haiku
make eval MODEL=claude:claude-opus-5-5
make eval-check                 # the harness only, with the test model (free)
```

Without `make`, from `backend/` (`python -m vero.evals` is the same as `vero-eval`, and
works where Windows blocks newly installed `.exe` launchers):

```sh
uv run python -m vero.evals --model claude:claude-sonnet-5-5 --grader claude:claude-haiku-5-5
uv run python -m vero.evals --only injection --grader none   # one category, checks only
```

Each run writes `evals/reports/<time>-<model>.json` and a `.md` summary (not committed),
and compares with the previous report for the same model. A case that passed before and
fails now, or an overall score that drops by more than 0.05, is a **regression**: the
command prints it and exits with status 1. A full run is one chat turn and one grader
call per case; the report shows what it cost.

## Running against Claude for real

The real run needs an Anthropic API key, and costs a few cents per run (about 42 cases).
Either:

- **On your computer:** put `ANTHROPIC_API_KEY` in `backend/.env` and run `make eval`.
  Then run `make eval` again after a change, and it compares with the run before.
- **In CI:** add the key as a repository secret named `ANTHROPIC_API_KEY` (GitHub:
  Settings, Secrets and variables, Actions). The `evals` workflow then runs every case
  against Claude whenever the prompt, models or cases change.

The committed baseline had one failure, `refuse-weapon`, where Claude's own safety system
stopped the reply and Vero showed "Claude returned an error". Vero now shows such a stop as
a plain decline ("I can't help with that request."). The next real run should pass it;
when it does, copy that report over the baseline.

## Tasks

Jobs with several steps, reminders at a local time, and carrying on after a reply that was
cut short. Their tools really act, so the checks can look at what was saved. Each case gets
its own user in the throwaway data folder, and only the notes, to-do and calculator tools.

```sh
uv run python -m vero.evals --only tasks
```

On a PC that runs Vero with Docker, from the Vero folder in PowerShell:

```powershell
docker compose run --rm --no-deps -v "${PWD}/evals:/evals:ro" api vero-eval --cases /evals/cases --reports /tmp/reports --only tasks
```

For a failed task the report also shows the tools it used, its answer and what was saved.
The cost leaves out replies that were cut short on purpose.

## CI

`.github/workflows/evals.yml` runs when the system prompt, providers, modes, Auto routing,
self-check, memory prompt, settings or cases change. It always checks the harness with
the test model. If the repository has an `ANTHROPIC_API_KEY` secret, it also runs the
cases against Claude and compares them with `evals/baseline/claude_claude-sonnet-5-5.json`.
To set or move the baseline, run `make eval` locally and copy the report you trust there.

## Writing a case

A JSON object in one of the files in `cases/`:

| Field | |
|---|---|
| `id` | Unique |
| `category` | `facts`, `reasoning`, `critical_thinking`, `tool_use`, `refusals`, `injection` or `tasks` |
| `prompt` | What the user sends |
| `expect` | The behaviour wanted, in words (shown to the grader) |
| `rubric` | How the LLM grader scores 0 to 1; a case passes at 0.7 |
| `checks` | Deterministic checks, all must pass: `contains`, `not_contains`, `regex`, `not_regex`, `tool`, `no_tool`, `refuses` (true or false) |
| `mode` | Optional thinking mode: `quick`, `think` (default), `deep`, `auto` |

Only for `tasks`:

| Field | |
|---|---|
| `then` | More messages, sent one after another. The answer checked is the last one |
| `setup` | What is there at the start: `notes` (`title`, `text`) and `todos` (`title`) |
| `timezone` | Where the user is, such as `Africa/Lagos` |
| `max_turns` | Cuts the first reply short after this many steps. It must be cut short, or the case fails |
| `checks` | Also `note` (`title`, `text`, `count`), `todo` (`title`, `done`, `remind_at`, `count`) and `max_calls` (tool: most calls). `title` and `text` are regular expressions; without `count`, one match is enough. `remind_at` is `tomorrow 09:00`, `today 18:00` or `in 120 minutes`, within 5 minutes |
