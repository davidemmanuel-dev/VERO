# Prompt 3 of 4 — New Ways to Interact with Vero

You are working on **Vero**, my self-hosted personal AI (FastAPI + SQLAlchemy backend, Next.js frontend, Claude Agent SDK as the brain). First read the repo, README.md and SECURITY.md, then add the features below, reusing existing chat, upload, permission and storage code.

## Rules
- Original code only. Security rules in SECURITY.md apply to everything new.
- Build feature by feature with tests; commit and push after each. Report results and known gaps.

## Features

### 1. Voice mode
- Push-to-talk and hands-free modes in the web app (mobile friendly).
- Speech-to-text and text-to-speech through a pluggable provider interface (e.g. a hosted STT/TTS API or local Whisper/Piper). Stream audio so replies start speaking quickly.
- Live transcript shown in the chat; interrupt Vero by speaking or tapping.
- Microphone access only after explicit user action; audio not stored unless I enable it.

### 2. Vision
- Send photos, screenshots and PDFs in chat; pass them to Claude as image/document input.
- Paste-from-clipboard and drag-and-drop. Resize/compress images client-side; strip EXIF location data before upload.
- Upload security: size limits, MIME + magic-byte checks, random storage IDs, per-user access.

### 3. Artifacts / canvas
- When Vero produces a document, table, chart, diagram or small web app, open it in a side panel next to the chat.
- Support Markdown docs, tables (CSV export), charts, Mermaid diagrams and HTML/JS mini-apps.
- I can edit directly or ask Vero to change it; keep version history with diff and restore.
- **Run HTML/JS artifacts in a sandboxed iframe** (`sandbox="allow-scripts"`, separate origin, strict CSP, no access to cookies or the parent page, no network by default).

### 4. Code runner
- Vero can write and run Python to analyse my files (CSV, Excel, JSON) and make charts.
- Execute in an isolated container per run: no network by default, read-only root filesystem, only the selected files mounted, CPU/memory/time limits, non-root user. Never in the API process.
- Return stdout, errors and generated files/charts into the chat; running code needs my approval unless I mark the session as trusted.

## Tests to include
- Voice: provider interface mocked; transcript and interruption flow.
- Vision: EXIF stripped, bad file types rejected, per-user access enforced.
- Artifacts: iframe sandbox attributes and CSP present; versioning and restore work.
- Code runner: network blocked, time/memory limits enforced, cannot read files outside the mount.
