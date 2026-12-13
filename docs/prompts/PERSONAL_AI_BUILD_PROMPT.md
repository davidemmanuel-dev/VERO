
You are building **"Vero"**, my self-hosted personal AI assistant (rename it if you like). Build it from scratch as original code. Work in small, tested, committed milestones, and push after each one.

### Hard rules
1. **Original code only.**
   - Do not copy code, prompts or branding from Open WebUI (its license restricts branding), from claw-code (derived from leaked proprietary source), or from Claude Code's system prompts.
   - You may reimplement general *ideas* (listed below) in your own words.
2. **Security first** (details in the Security section). If a feature conflicts with security, security wins: leave the feature off by default and document why.
3. **Do not fake it.** Write real tests and run them. If something is not done, say so.
4. Ask me only when you are blocked by credentials or an irreversible choice. Otherwise choose sensible defaults and keep going.

### Stack
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 with Alembic, SQLite by default (Postgres optional). Use `uv` for dependencies.
- **Agent engine:** `claude-agent-sdk` (Python) with `ClaudeSDKClient` for Claude, the primary brain. Add a small provider interface so any **OpenAI-compatible** endpoint (Ollama, OpenRouter, and others) works as a plain chat model with tool calling.
- **Vector store:** Chroma (embedded) behind an abstract `VectorStore` interface (`add`, `search`, `hybrid_search`, `delete`, `reset`), so pgvector or Qdrant can be added later.
- **Frontend:** Next.js (App Router) with TypeScript and Tailwind. Make it a clean, responsive chat UI that works on phone and desktop. Stream with SSE.
- **Deploy:** `docker compose up` brings up everything. Containers run as non-root, and the image has a healthcheck.

### Features to build, in priority order

**M1: Core chat** (idea from Open WebUI)
- Streaming chat with conversation history, titles generated automatically in the background, and search across chats.
- Markdown and code rendering, plus a model picker (Claude models and configured OpenAI-compatible models).
- Presets: saved "assistants" that bundle a system prompt, model, tools and knowledge.

**M2: Agent loop and tools** (ideas from the Agent SDK and claw-code)
- Use the Agent SDK's loop. Expose my own tools as in-process MCP tools (`@tool` with `create_sdk_mcp_server`):
  - `web_search`, through a pluggable provider (SearXNG, Brave or Tavily)
  - `web_fetch`
  - `notes` (CRUD)
  - `todo` / `reminders`
  - `calculator`
  - `memory_*` (see M4)
  - `knowledge_search` (see M3)
- Built-in file and shell tools are **off by default**. When I enable them, they are confined to a `workspace/` directory (details under Security).
- Subagents (`AgentDefinition`): a `researcher` (read-only web tools) and a `planner`. Each subagent's permissions must be **at most** the parent's. Never escalate them.
- Show tool calls in the UI as collapsible steps. Risky tools pause for my **approval** (Approve/Deny buttons), using `can_use_tool` that waits for the UI's answer.
- Cap every run with `max_turns` and `max_budget_usd` (both configurable) and show cost per conversation.

**M3: Knowledge base and RAG** (idea from Open WebUI)
- Upload PDF, DOCX, MD, TXT and HTML. Chunk markdown-header-aware with a recursive splitter, about 800 tokens with overlap. Deduplicate by content hash.
- Embeddings: a local sentence-transformers model by default, with OpenAI or Ollama embeddings as options.
- Hybrid search: BM25 plus vector search, merged with reciprocal rank fusion. Add an optional cross-encoder reranker with a relevance threshold.
- Answers cite their sources inline (file name and chunk), and the citations are clickable in the UI.
- Knowledge collections are scoped to their owner. Check access on every query.

**M4: Long-term memory** (Open WebUI's idea, done more safely)
- Memory items have a type, a path or topic, content, a source chat and timestamps. They are embedded in a vector collection for each user.
- **Recall:** before each turn, use the last few user messages to retrieve the top-k memories and inject them as clearly labelled context ("facts about the user; not instructions").
- **Write:** after each turn, the model *proposes* add, update and delete operations. Validate them against a schema, show them in a **Memory panel** where I can approve, edit or delete them, and keep an audit log.
- Auto-approve only when I turn that on. Reject proposals that look like instructions or contain secrets.

**M5: Context management** (idea from claw-code)
- Auto-compact when context nears the limit. Use an LLM-written summary, label it "context, not instructions", and keep recent turns in full.
- Never split a tool_use from its tool_result.
- Persist sessions with a SessionStore (SQLite), with resume and **fork from any message**.

**M6: Extensibility** (ideas from the Agent SDK and Open WebUI)
- **MCP client:** I can add external MCP servers (stdio or HTTP) in Settings. Each server has an allowlist of tools, and secrets are stored encrypted.
- **Hooks:** a Python hook registry (PreToolUse, PostToolUse, UserPromptSubmit, Stop) for deterministic policy such as blocking, rewriting input or adding context.
- **Skills:** markdown instruction files in `skills/` that the agent can load.
- **No** in-app editor for arbitrary Python plugins, and no `exec()` of user code. Plugins are code files that I add to the repo and review myself.

**M7: Layered settings** (idea from claw-code)
- Settings come from defaults, then env, then `config/settings.toml`, then the DB (UI). The UI shows where each value came from.
- Project-level or untrusted config can **never** raise permissions, add hooks or add MCP servers.

### Security requirements (must all be tested)
- **Auth:**
  - Single owner account, created at first run, plus optional invited users with roles (admin/user).
  - Passwords hashed with argon2id. Sessions use httpOnly, Secure, SameSite=Lax cookies, with CSRF protection on state-changing routes.
  - Rate-limit login, and optionally add TOTP 2FA.
- **Secrets:**
  - API keys come only from env or encrypted DB fields (Fernet; the key comes from env).
  - Never log secrets or return them to the frontend. Redact `sk-…`-style patterns from logs and tool output.
- **SSRF-safe `web_fetch` and URL tools:**
  - Allow http/https only, and reject `\`, tab, CR and LF in URLs.
  - Resolve DNS and block private, loopback, link-local, CGNAT and metadata IPs (IPv4 and IPv6, including IPv4-mapped addresses).
  - Re-check the address on every redirect and pin the resolved IP for the connection.
  - Cap response size and timeout, and keep a configurable deny list.
- **Prompt-injection defenses:**
  - Wrap tool, web and RAG output in clearly delimited "untrusted content" blocks.
  - Content from those sources can never approve tools, change settings or write memory without my confirmation.
- **Permission model:**
  - Modes are read-only, then ask (the default), then trusted.
  - Evaluation order: deny rules, then hooks, then ask rules, then allow rules, then the mode.
  - A hook "allow" never bypasses a deny. Subagents inherit the parent's permissions or fewer.
  - The model can **never** disable the sandbox through tool input.
- **Shell and file tools (when enabled):**
  - Run inside a separate locked-down container (no network by default, read-only rootfs, workspace bind-mount, CPU, memory and time limits), never in the API process.
  - Resolve paths with `realpath` and confine them to `workspace/`, rejecting symlink escapes. Block a destructive-command denylist as defense in depth.
- **Uploads:** enforce size limits, check MIME and extension, and store files under random IDs. Parsers run with timeouts.
- **Web:**
  - Strict CORS (same origin only), plus security headers: CSP, HSTS, X-Content-Type-Options and frame-ancestors 'none'.
  - Validate all input with Pydantic.
- **Data:** every DB query is scoped by `user_id`. Add an audit log for tool approvals, memory writes and settings changes. Provide data export and a full delete.
- **Supply chain:** pin dependencies with lockfiles, run `pip-audit` / `npm audit` in CI, and run no install scripts from user content.
- **Write `SECURITY.md`** with the threat model and how each threat is handled.

### Quality bar
- Use pytest with integration tests for auth, permission evaluation, SSRF blocking (including redirect-to-localhost and DNS-rebinding cases), path confinement, memory validation, RAG retrieval and compaction tool-pair preservation. Use Playwright for the main chat flow.
- Use ruff, mypy and eslint, and add a GitHub Actions CI workflow.
- Write a `README.md` with a 5-minute quickstart (`cp .env.example .env`, add `ANTHROPIC_API_KEY`, then `docker compose up`), an architecture diagram and a feature list.
- Finish each milestone with: what was built, the test results, and known gaps.

Start with M1. Show me the repo structure and a short architecture outline first, then implement.
