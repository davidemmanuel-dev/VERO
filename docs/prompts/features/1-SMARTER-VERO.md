# Prompt 1 of 4 — Make Vero Smarter

You are working on **Vero**, my self-hosted personal AI (FastAPI + SQLAlchemy backend, Next.js frontend, Claude Agent SDK as the brain, Chroma vector store). First read the repo, README.md and SECURITY.md to understand the current architecture, then add the features below. Reuse existing modules (tools, memory, RAG, permissions, hooks) instead of duplicating them.

## Rules
- Original code only. Security rules in SECURITY.md still apply to everything new.
- Work feature by feature: build, write tests, run them, commit, push. Report what was built, test results and known gaps after each.
- Ask me only if blocked by credentials or an irreversible decision.

## Features

### 1. Deep Research mode
- A "Research" toggle in the chat UI. When on, a lead agent breaks the question into 3–6 sub-questions and runs a read-only `researcher` subagent for each (in parallel where possible).
- Each subagent uses `web_search` + `web_fetch` (existing SSRF-safe tools) and the knowledge base, returning findings with source URLs.
- The lead agent cross-checks findings: flags contradictions, prefers primary/recent sources, and notes where sources disagree.
- Output: a structured report (summary, key findings, evidence table, open questions) with inline numbered citations, saved as a note and exportable to Markdown/PDF.
- Show live progress in the UI (sub-questions, sources being read). Enforce budget caps (`max_turns`, `max_budget_usd`, max sources) and allow cancel.

### 2. Thinking modes
- A Quick / Think / Deep selector per chat (and default per assistant preset).
- Quick = fast model, no extended thinking. Think = extended thinking with a moderate budget. Deep = strongest model, larger thinking budget, plus the self-check below.
- Optionally show a collapsed "reasoning summary" in the UI. Never log raw thinking content to analytics.

### 3. Self-check before answering
- For Deep mode (and optionally for answers containing facts, numbers, code or advice), run a review pass: a critic prompt checks the draft for factual errors, unsupported claims, logical gaps, missed alternatives and overconfidence.
- If issues are found, revise once; show a small "Checked ✓" badge and, on click, what was corrected.
- Keep it bounded: one review + one revision maximum.

### 4. Knowledge graph memory
- Extend memory with entities (people, projects, places, organisations, goals) and relationships (works_on, decided, prefers, deadline, related_to), with timestamps and source chat.
- Extract candidate entities/relations after each turn using the same **propose → validate → user approves** flow as existing memory. Never auto-write without approval unless I enable it.
- Add a `memory_graph_query` tool so Vero can answer questions like "what did I decide about X last month?" or "who is involved in project Y?".
- UI: a simple graph/list view to browse, edit, merge duplicates and delete entities.
- Store in SQL tables (entities, relations) scoped by `user_id`; embed entity descriptions for semantic lookup.

## Tests to include
- Research mode respects budget caps and cancel; citations map to real fetched sources.
- Thinking mode selection maps to the correct model and settings.
- Self-check runs at most once and records corrections.
- Graph memory: per-user isolation, approval flow, temporal queries, duplicate merging.
