## Repo description (the "About" box, under 350 characters)
> Vero — your private, self-hosted AI assistant. Smart, secure, and always under your control.

## Topics
`personal-ai` `ai-assistant` `self-hosted` `claude` `llm` `rag` `agent` `mcp` `privacy` `fastapi` `nextjs`

## README intro
# Vero

**Your private, self-hosted AI assistant: smart, capable and secure by design.**

Vero is a personal AI that runs on your own server. It uses Claude as its main brain and also works with any OpenAI-compatible or local model (Ollama, OpenRouter). Vero can research the web, read and cite your own documents, remember your preferences, and use tools to get things done. Nothing risky happens without your say-so.

### Features
- 💬 **Streaming chat**: model picker, saved assistant presets, chat search
- 🛠️ **Agent with tools**: web search, safe web fetch, notes, todos and reminders, calculator, plus helper agents for research and planning
- 📚 **Knowledge base**: upload PDFs, docs and notes, then get answers with clickable source citations (hybrid keyword and semantic search)
- 🧠 **Long-term memory**: Vero suggests what to remember, and you approve, edit or delete it
- ♾️ **Long conversations**: auto-summarizes old context, and lets you resume or branch any chat
- 🔌 **Extensible**: connect MCP servers, add hooks and skills

### Security first
- Approve or deny risky actions before they run
- Passwords hashed with argon2id, API keys stored encrypted, secrets never logged
- Protection against hidden instructions in web pages and documents, and against fetching internal network addresses (SSRF)
- File and shell tools are off by default; when you turn them on, they run in an isolated container
- An audit log of approvals, memory changes and settings changes; export or delete all your data at any time

### Quick start
```bash
cp .env.example .env   # add your ANTHROPIC_API_KEY
docker compose up
```
