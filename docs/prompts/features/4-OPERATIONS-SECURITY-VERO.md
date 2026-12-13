# Prompt 4 of 4 — Run Vero Efficiently and Securely

You are working on **Vero**, my self-hosted personal AI (FastAPI + SQLAlchemy backend, Next.js frontend, Claude Agent SDK as the brain, optional Ollama for local models). First read the repo, README.md and SECURITY.md, then add the features below.

## Rules
- Original code only. Never weaken existing security to make something work.
- Build feature by feature with tests; commit and push after each. Report results and known gaps.

## Features

### 1. Cost dashboard and model routing
- Record tokens, cost, model, latency and tool calls for every request (no message content in metrics).
- Dashboard: spend per day, per chat, per feature (chat, research, scheduled tasks), and per model.
- Monthly budget cap with warning at 80% and hard stop (or downgrade to cheaper model) at 100%.
- Router: a cheap classifier decides simple vs. complex; simple goes to a fast/cheap model, complex to the strongest. Allow manual override per chat; log routing decisions.

### 2. Prompt caching
- Use Claude prompt caching for the stable parts of each request (system prompt, tool definitions, large documents) and order the prompt so stable parts come first.
- Show cache hit rate and savings in the cost dashboard.

### 3. Quality tests (evals)
- An `evals/` folder of test cases (question, expected behaviour, grading rubric) covering facts, reasoning, critical thinking, tool use, refusals and prompt-injection resistance.
- A command (`make eval`) that runs them against the current prompt/model and grades with deterministic checks plus an LLM grader, producing a score report and comparing to the previous run.
- Run evals in CI when the system prompt or model settings change.

### 4. Private mode
- A per-chat "Private" toggle that routes everything to a local model via Ollama: no cloud calls, no web tools, no external connectors.
- Clear UI indicator; private chats can be excluded from memory and sync.

### 5. Security hardening for a growing assistant
- **Per-connector scoped credentials:** every integration has its own token, minimal scopes, expiry and a revoke button; a Connections page lists them all with last-used time.
- **Approval policy engine:** central rules for which actions need approval (always for send/delete/pay/book), configurable per tool, enforced server-side.
- **Untrusted-content isolation:** web, email, file and tool output is wrapped and labelled as untrusted; add an injection detector that flags suspicious content and blocks tool calls it triggers.
- **Audit and alerts:** audit log for logins, approvals, connector changes and settings; alert me on new-device login, repeated failed logins, or unusual spend.
- **Backups:** encrypted scheduled backups of the database and files, with a tested restore command.
- **Dependency and secret scanning in CI** (pip-audit, npm audit, a secret scanner).
- Update SECURITY.md threat model to cover every new feature.

## Tests to include
- Budget cap stops or downgrades at the limit; routing chooses the right model.
- Cache headers/structure applied to stable prompt parts.
- Eval runner produces a report and detects a regression.
- Private mode makes zero outbound network calls (assert in tests).
- Revoked connector tokens can no longer be used; injection test cases are blocked.
- Backup → restore round-trip works.
