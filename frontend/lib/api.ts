// Typed client for the Vero API. Same-origin only; cookies carry the session.

export type User = { id: string; username: string; role: string };
export type AuthStatus = { setup_required: boolean; user: User | null };
export type LoginResult = { user: User | null; mfa_required: boolean; mfa_token: string | null };
export type Account = {
  id: string;
  username: string;
  role: string;
  created_at: string;
  totp_enabled: boolean;
  recovery_codes_left: number;
};
export type AdminUser = {
  id: string;
  username: string;
  role: string;
  created_at: string;
  totp_enabled: boolean;
};
export type Invite = {
  id: string;
  role: string;
  created_by: string | null;
  created_at: string;
  expires_at: string;
  used_at: string | null;
  status: "pending" | "used" | "expired";
};
export type ModelInfo = { id: string; provider: string; label: string };
export type ThinkingMode = "auto" | "quick" | "think" | "deep";
export type Chat = {
  id: string;
  title: string;
  model: string;
  preset_id: string | null;
  mode?: ThinkingMode;
  total_cost_usd: number;
  created_at: string;
  updated_at: string;
  // Temporary chat: no memory, not in the chat list or search, erased at expires_at.
  temporary?: boolean;
  // Private chat: answered only by a local model; no tools, web, memory, sharing or cloud voice.
  private?: boolean;
  expires_at?: string | null;
  // Chat this one was branched from ("Branch in new chat").
  forked_from?: string | null;
  // python_run may run here without asking each time.
  trust_code?: boolean;
};
export type Message = {
  id: number;
  seq: number;
  // Branches: the message this one follows, and every version of this message
  // (itself included, oldest first). More than one version: it was edited or retried.
  parent_id?: number | null;
  sibling_ids?: number[];
  role: "user" | "assistant";
  content: string;
  model: string | null;
  status: "complete" | "error" | "stopped" | "streaming";
  cost_usd: number | null;
  tool_steps?: ToolStep[];
  attachments?: AttachmentRef[];
  sources?: Source[];
  // The thinking mode of a reply, and a summary of its reasoning (if asked for).
  mode?: ThinkingMode | null;
  // How Auto mode chose the mode ("auto: quick, rules: small talk").
  route?: string | null;
  reasoning?: string | null;
  // Self-check: a review of the reply (and the original, if it was revised).
  check?: SelfCheck | null;
  // While the reply is being reviewed (this page only).
  checking?: boolean;
  created_at: string;
};
export type SelfCheck = {
  status: "ok" | "revised" | "failed";
  issues: { kind: string; note: string }[];
  original?: string;
};
export type GraphKind = "person" | "project" | "place" | "organisation" | "goal" | "other";
export type GraphPredicate = "works_on" | "decided" | "prefers" | "deadline" | "related_to";
export type GraphEntity = {
  id: string;
  name: string;
  kind: GraphKind;
  description: string;
  status: "pending" | "active";
  source: "user" | "assistant";
  flagged: boolean;
  conversation_id: string | null;
  created_at: string;
  updated_at: string;
};
export type GraphRelation = {
  id: string;
  subject_id: string;
  predicate: GraphPredicate;
  object_id: string | null;
  value: string;
  reason: string;
  because_id: string | null;
  happened_at: string | null;
  status: "pending" | "active";
  source: "user" | "assistant";
  flagged: boolean;
  conversation_id: string | null;
  created_at: string;
};
export type GraphOverview = {
  available: boolean;
  entities: GraphEntity[];
  relations: GraphRelation[];
  duplicates: [string, string][];
};
export type TaskRun = {
  id: string;
  task_id: string;
  trigger: "schedule" | "retry" | "manual" | "event";
  attempt: number;
  status: "running" | "ok" | "error";
  output: string;
  error: string | null;
  cost_usd: number | null;
  actions: number;
  message_id: number | null;
  started_at: string;
  finished_at: string | null;
};
export type ScheduledTask = {
  id: string;
  name: string;
  prompt: string;
  kind: "cron" | "once" | "event";
  schedule: string;
  schedule_label: string;
  timezone: string;
  tools: string[];
  model: string | null;
  review: "daily" | "weekly" | null;
  /** Only the local model runs it: no tools, never the cloud. */
  private: boolean;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  retries: number;
  conversation_id: string | null;
  last_run: TaskRun | null;
  /** null: the user's default channels. */
  notify_channels: NotifyChannel[] | null;
  /** A "when …" task: what it waits for. */
  trigger: TaskTrigger | null;
};
export type TaskTrigger = { type: "reply" | "watcher"; id: string; repeat?: boolean };
export type ReviewSetting = {
  enabled: boolean;
  time: string;
  day: string | null;
  timezone: string;
  /** Written by the local model. */
  private: boolean;
  task_id: string;
};
export type Reviews = { daily?: ReviewSetting; weekly?: ReviewSetting; morning?: ReviewSetting };
export type Goal = {
  id: string;
  title: string;
  why: string;
  target_date: string | null;
  status: "active" | "done" | "dropped";
  sensitive: boolean;
  progress: { at: string; text: string }[];
  last_progress_at: string | null;
  created_at: string;
};
export type SuggestionAction =
  | { type: "add_todo"; title: string }
  | { type: "snooze_todo"; todo_id: string }
  | { type: "close_follow_up"; follow_up_id: string }
  | { type: "open"; panel: "tasks" | "goals" };
export type Suggestion = {
  id: string;
  kind: string;
  title: string;
  body: string;
  action: SuggestionAction | null;
  sensitive: boolean;
  created_at: string;
};
export type FollowUp = {
  id: string;
  who: string;
  what: string;
  nudge_after_days: number;
  email: string | null;
  replied_at: string | null;
  done: boolean;
  /** A reply is told at once, with a call if calls are on. */
  urgent: boolean;
  created_at: string;
  done_at: string | null;
};
export type SuggestionKind = { kind: string; label: string; muted: boolean; accepted: number; dismissed: number };
export type PendingAction = {
  id: string;
  task_id: string | null;
  task_name: string | null;
  conversation_id: string | null;
  tool: string;
  input: Record<string, unknown>;
  risk: string;
  tainted: boolean;
  status: "pending" | "running" | "done" | "failed" | "denied";
  result: string | null;
  created_at: string;
  decided_at: string | null;
};
export type TaskBody = {
  request?: string;
  schedule?: string;
  prompt?: string;
  name?: string;
  timezone?: string;
  model?: string | null;
  private?: boolean;
  tools?: string[];
  /** Instead of a schedule: run when this happens. */
  when?: TaskTrigger;
};
export type Integrations = {
  google: { available: boolean; connected: boolean; email: string | null; services: string[]; scopes: string[] };
};
export type TelegramStatus = {
  available: boolean;
  mode: "polling" | "webhook";
  bot_username: string | null;
  paired: boolean;
  username: string | null;
  paired_at: string | null;
};
export type DeviceJob = { name: string; label: string; default_on: boolean };
export type LaunchItem = { name: string; target: string };
export type Device = {
  id: string;
  name: string;
  jobs: string[];
  launch_list: LaunchItem[];
  kind: "pc" | "phone";
  /** Phones only. */
  alerts: boolean;
  previews: boolean;
  paused: boolean;
  online: boolean;
  last_seen_at: string | null;
  created_at: string;
};
export type DeviceActivity = { id: string; device: string; job: string; status: string; created_at: string };
export type DevicesOverview = { devices: Device[]; jobs: DeviceJob[]; recent: DeviceActivity[] };
export type DeviceChange = {
  name?: string;
  jobs?: string[];
  paused?: boolean;
  launch_list?: LaunchItem[];
  alerts?: boolean;
  previews?: boolean;
};

export type RemoteApprovalStatus = {
  available: boolean;
  enabled: boolean;
  pin_set: boolean;
  phone_verified: boolean;
  locked_until: string | null;
  pin_min: number;
  pin_max: number;
};
export type GoogleService = "email" | "calendar" | "drive";
export type SyncKind = "obsidian" | "notion" | "drive";
export type SyncSource = {
  id: string;
  kind: SyncKind;
  name: string;
  vault: string | null;
  folder: string;
  knowledge_base_id: string | null;
  interval_minutes: number;
  enabled: boolean;
  next_sync_at: string | null;
  last_synced_at: string | null;
  last_status: "ok" | "error" | null;
  last_error: string | null;
  last_result: Record<string, number> | null;
  items: number;
};
export type SyncOverview = {
  available: { obsidian: string[]; notion: boolean; drive: boolean };
  sources: SyncSource[];
};
export type SyncBody = {
  kind: SyncKind;
  name?: string;
  vault?: string;
  folder?: string;
  token?: string;
  interval_minutes?: number;
};
export type WatchKind = "change" | "price" | "keyword";
export type Watcher = {
  id: string;
  name: string;
  url: string;
  kind: WatchKind;
  threshold: number | null;
  keyword: string | null;
  near: string | null;
  interval_minutes: number;
  enabled: boolean;
  next_check_at: string | null;
  last_checked_at: string | null;
  last_value: string | null;
  last_status: "ok" | "error" | null;
  last_error: string | null;
  failures: number;
  unseen: number;
  notify_channels: NotifyChannel[] | null;
  urgent: boolean;
};
export type WatcherBody = {
  url?: string;
  kind?: WatchKind;
  name?: string;
  threshold?: number | null;
  keyword?: string | null;
  near?: string | null;
  interval_minutes?: number;
  enabled?: boolean;
  /** Vero calls when it sees what it watches for (if calls are on). */
  urgent?: boolean;
};
export type WatchEvent = {
  id: string;
  watcher_id: string;
  watcher_name: string | null;
  kind: "changed" | "price" | "keyword" | "paused";
  summary: string;
  value: string | null;
  seen: boolean;
  created_at: string;
};
export type AttachmentRef = { id: string; name: string; kind: string };
export type Source = {
  n: number;
  chunk_id: number;
  document_id: string;
  document_name: string;
  page: number | null;
};
export type KnowledgeBase = {
  id: string;
  name: string;
  description: string;
  /** Never searched or embedded for a cloud model. */
  sensitive: boolean;
  created_at: string;
  documents: number;
};
export type Doc = {
  id: string;
  name: string;
  kind: string;
  size_bytes: number;
  status: "processing" | "ready" | "failed";
  error: string | null;
  chars: number;
  pages: number | null;
  knowledge_base_id: string | null;
  conversation_id: string | null;
  created_at: string;
};
export type Passage = {
  chunk_id: number;
  document_id: string;
  document_name: string;
  page: number | null;
  text: string;
};
export type Storage = {
  used_bytes: number;
  quota_bytes: number;
  upload_max_bytes: number;
  accepted: string[];
  vector_search: boolean;
  ocr: boolean;
};
export type ToolStep = {
  id: string;
  name: string;
  input: Record<string, unknown>;
  parent: string | null;
  status: "running" | "done" | "error";
  output: string | null;
};
export type PendingApproval = {
  approval_id: string;
  tool: string;
  risk?: "safe" | "web" | "write" | "exec";
  // Only "Allow once" is possible (commands, file writes, forgetting a memory).
  once_only?: boolean;
  // Readable description when the input alone isn't (e.g. the memory to forget).
  summary?: string | null;
  input: Record<string, unknown>;
  tool_use_id: string | null;
};
export type Memory = {
  id: string;
  content: string;
  status: "pending" | "active";
  source: "user" | "assistant";
  flagged: boolean;
  /** Only a local model (Private chats) ever sees it. */
  sensitive: boolean;
  conversation_id: string | null;
  created_at: string;
  updated_at: string;
  /** A suggestion that updates a saved memory: saving it replaces that one. */
  replaces_id?: string | null;
  replaces_content?: string | null;
};
export type MemoryList = { available: boolean; enabled: boolean; max_items: number; items: Memory[] };

export type Risk = "safe" | "web" | "write" | "exec";

// Skills: saved instruction sets. "server" ones are shared by the operator (read-only).
export type Skill = {
  id: string | null;
  name: string;
  description: string;
  instructions: string;
  enabled: boolean;
  source: "mine" | "server" | "connection";
  updated_at: string | null;
  // Prompts from MCP connections: which connection, and what they ask for.
  connection?: string | null;
  arguments?: { name: string; description: string; required: boolean }[];
  /** Written by Vero (/learn): not used until you read it and press Save. */
  suggested?: boolean;
};
export type SkillList = { available: boolean; max_items: number; items: Skill[] };
export type SkillInput = { name: string; description: string; instructions: string };

// MCP connections (owner only). A tool is usable only while "approved".
export type McpTool = {
  name: string;
  tool: string;
  kind: "tool" | "prompt";
  description: string;
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown> | null;
  risk: Risk;
  state: "approved" | "new" | "changed";
};
export type McpServer = {
  name: string;
  transport: "program" | "remote";
  enabled: boolean;
  status: "off" | "connecting" | "sign_in" | "ready" | "error";
  error: string | null;
  users: "owners" | "all";
  risk: Risk;
  auth: "none" | "oauth";
  signed_in: boolean;
  sign_in_url: string | null;
  sandboxed: boolean;
  sampling: {
    mode: "ask" | "auto";
    per_hour: number;
    max_tokens: number;
    max_usd_per_day: number;
    used_this_hour: number;
    spent_today: number;
  } | null;
  tools: McpTool[];
  skipped: string[];
};
export type McpOverview = { config_path: string; error: string | null; servers: McpServer[] };
export type HooksStatus = {
  path: string;
  error: string | null;
  loaded: boolean;
  rules: Record<string, Record<string, unknown>[]>;
};
export type PermissionMode = "read_only" | "ask" | "trusted";

// -- layered settings (M7) --------------------------------------------------------------
export type PrefSource = "default" | "server" | "workspace" | "you";
export type PrefItem = {
  key: string;
  label: string;
  group: string;
  help: string;
  kind: "choice" | "bool" | "int" | "model" | "shortcuts" | "text";
  choices: (string | number)[];
  ordered: boolean;
  personal: boolean;
  low: number;
  high: number;
  default: unknown;
  value: unknown;
  source: PrefSource;
  locked_by: "server" | "workspace" | null;
  max: unknown;
  max_by: "server" | "workspace" | null;
  mine: boolean;
};
export type WorkspacePref = { value: unknown; has_value: boolean; locked: boolean; max: unknown };
export type ServerPrefs = {
  path: string;
  error: string | null;
  defaults: Record<string, unknown>;
  locked: Record<string, unknown>;
  max: Record<string, unknown>;
  workspace: Record<string, WorkspacePref>;
};
export type ShortcutAction = { action: string; label: string; default: string };
export type Prefs = { items: PrefItem[]; shortcut_actions: ShortcutAction[]; server: ServerPrefs | null };

export type ShareLink = {
  id: string;
  conversation_id: string;
  title: string;
  scope: "members" | "public";
  created_at: string;
  expires_at: string;
  revoked: boolean;
  views: number;
  owner: string | null;
  url: string | null;
};
export type SharedChat = {
  title: string;
  shared_by: string;
  created_at: string;
  expires_at: string;
  messages: { role: "user" | "assistant"; content: string; created_at: string | null; attachments: string[] }[];
};
export type ToolInfo = { name: string; description: string; risk: "safe" | "web" | "write" | "exec" };
export type PermissionRule = {
  id: string;
  effect: "allow" | "deny" | "ask";
  tool: string;
  domain: string | null;
  created_at: string;
};
export type ToolSettings = {
  mode: PermissionMode;
  tools: ToolInfo[];
  rules: PermissionRule[];
  subagents: string[];
  /** False while the owner keeps the mode below Trusted: allow rules are then ignored. */
  allow_rules: boolean;
};
export type ChatDetail = Chat & {
  messages: Message[];
  // Compaction: Vero sees this summary instead of the messages up to summary_upto_id.
  summary?: string | null;
  summary_upto_id?: number | null;
  forked_from_title?: string | null;
  // A reply is being written right now (follow it with followReply).
  streaming?: boolean;
};
export type Preset = {
  id: string;
  name: string;
  system_prompt: string;
  model: string | null;
  tools: string[];
  knowledge: string[];
  mode?: ThinkingMode | null;
  updated_at: string;
};
export type SearchHit = {
  conversation_id: string;
  title: string;
  message_id: number | null;
  snippet: string;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

function csrfToken(): string {
  const m = document.cookie.match(/(?:^|;\s*)vero_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

export async function ensureCsrf(): Promise<void> {
  if (!csrfToken()) await fetch("/api/auth/csrf", { credentials: "same-origin" });
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (method !== "GET") headers["x-csrf-token"] = csrfToken();
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    // The browser couldn't connect at all (Vero stopped, or the network dropped).
    throw new ApiError(0, NOT_ANSWERING);
  }
  if (!res.ok) throw new ApiError(res.status, await errorText(res));
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

async function errorText(res: Response): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail)) return data.detail.map((d: { msg: string }) => d.msg).join("; ");
  } catch {
    /* not JSON */
  }
  // No JSON detail: the web server answered for an api that is down or broken.
  if (res.status >= 502 && res.status <= 504) return NOT_ANSWERING;
  if (res.status >= 500) return "Something went wrong on Vero's side. Try again in a moment.";
  return `Request failed (${res.status})`;
}

const NOT_ANSWERING = "Vero isn't answering right now. Check that it's running, then try again.";

export type ArtifactKind = "markdown" | "table" | "chart" | "mermaid" | "html";
export type Artifact = {
  id: string;
  conversation_id: string;
  kind: ArtifactKind;
  title: string;
  version: number;
  created_at: string;
  updated_at: string;
};
export type ArtifactVersionInfo = {
  number: number;
  title: string;
  source: "vero" | "user" | "restore";
  restored_from: number | null;
  created_at: string;
  size: number;
};
export type ArtifactDetail = Artifact & { content: string; versions: ArtifactVersionInfo[] };
export type ArtifactVersion = ArtifactVersionInfo & { content: string };

export const api = {
  status: () => request<AuthStatus>("GET", "/api/auth/status"),
  setup: (username: string, password: string, setup_token: string) =>
    request<User>("POST", "/api/auth/setup", { username, password, setup_token }),
  login: (username: string, password: string) =>
    request<LoginResult>("POST", "/api/auth/login", { username, password }),
  loginMfa: (mfa_token: string, code: string) =>
    request<LoginResult>("POST", "/api/auth/login/mfa", { mfa_token, code }),
  register: (invite_code: string, username: string, password: string) =>
    request<User>("POST", "/api/auth/register", { invite_code, username, password }),
  account: () => request<Account>("GET", "/api/account"),
  changePassword: (current_password: string, new_password: string) =>
    request<void>("POST", "/api/account/password", { current_password, new_password }),
  totpSetup: (password: string) =>
    request<{ secret: string; otpauth_uri: string }>("POST", "/api/account/2fa/setup", { password }),
  totpEnable: (code: string) =>
    request<{ recovery_codes: string[] }>("POST", "/api/account/2fa/enable", { code }),
  totpDisable: (password: string, code: string) =>
    request<void>("POST", "/api/account/2fa/disable", { password, code }),
  newRecoveryCodes: (password: string, code: string) =>
    request<{ recovery_codes: string[] }>("POST", "/api/account/2fa/recovery-codes", {
      password,
      code,
    }),
  deleteAccount: (password: string, code: string | null) =>
    request<void>("POST", "/api/account/delete", {
      password,
      ...(code ? { code } : {}),
      confirm: "DELETE",
    }),
  users: () => request<AdminUser[]>("GET", "/api/admin/users"),
  setRole: (id: string, role: "admin" | "user") =>
    request<AdminUser>("PATCH", `/api/admin/users/${id}`, { role }),
  removeUser: (id: string) => request<void>("DELETE", `/api/admin/users/${id}`),
  invites: () => request<Invite[]>("GET", "/api/admin/invites"),
  createInvite: (role: "admin" | "user") =>
    request<Invite & { code: string }>("POST", "/api/admin/invites", { role }),
  revokeInvite: (id: string) => request<void>("DELETE", `/api/admin/invites/${id}`),
  logout: () => request<void>("POST", "/api/auth/logout"),
  models: () =>
    request<{ models: ModelInfo[]; default: string | null; local?: string[]; private_model?: string | null }>(
      "GET",
      "/api/models",
    ),
  chats: () => request<Chat[]>("GET", "/api/chats"),
  chat: (id: string) => request<ChatDetail>("GET", `/api/chats/${id}`),
  createChat: (body: {
    model?: string;
    preset_id?: string;
    temporary?: boolean;
    private?: boolean;
    mode?: ThinkingMode;
  }) =>
    request<Chat>("POST", "/api/chats", body),
  patchChat: (id: string, body: Partial<Pick<Chat, "title" | "model" | "preset_id" | "mode" | "trust_code">>) =>
    request<Chat>("PATCH", `/api/chats/${id}`, body),
  deleteChat: (id: string) => request<void>("DELETE", `/api/chats/${id}`),
  artifacts: (chatId: string) => request<Artifact[]>("GET", `/api/chats/${chatId}/artifacts`),
  artifact: (id: string) => request<ArtifactDetail>("GET", `/api/artifacts/${id}`),
  artifactVersion: (id: string, n: number) => request<ArtifactVersion>("GET", `/api/artifacts/${id}/versions/${n}`),
  saveArtifact: (id: string, content: string, baseVersion: number, title?: string) =>
    request<ArtifactDetail>("PUT", `/api/artifacts/${id}`, {
      content,
      base_version: baseVersion,
      ...(title ? { title } : {}),
    }),
  restoreArtifact: (id: string, n: number) =>
    request<ArtifactDetail>("POST", `/api/artifacts/${id}/restore`, { number: n }),
  deleteArtifact: (id: string) => request<void>("DELETE", `/api/artifacts/${id}`),
  selectBranch: (id: string, messageId: number) =>
    request<ChatDetail>("POST", `/api/chats/${id}/branch`, { message_id: messageId }),
  forkChat: (id: string, messageId?: number) =>
    request<Chat>("POST", `/api/chats/${id}/fork`, messageId ? { message_id: messageId } : {}),
  compactChat: (id: string) =>
    request<{ summary: string; summary_upto_id: number; total_cost_usd: number }>(
      "POST",
      `/api/chats/${id}/compact`,
    ),
  search: (q: string) => request<SearchHit[]>("GET", `/api/search?q=${encodeURIComponent(q)}`),
  presets: () => request<Preset[]>("GET", "/api/presets"),
  createPreset: (body: Omit<Preset, "id" | "updated_at">) =>
    request<Preset>("POST", "/api/presets", body),
  updatePreset: (id: string, body: Partial<Omit<Preset, "id" | "updated_at">>) =>
    request<Preset>("PATCH", `/api/presets/${id}`, body),
  deletePreset: (id: string) => request<void>("DELETE", `/api/presets/${id}`),
  toolSettings: () => request<ToolSettings>("GET", "/api/tools"),
  setMode: (mode: PermissionMode) => request<void>("PUT", "/api/tools/mode", { mode }),
  addRule: (body: { effect: PermissionRule["effect"]; tool: string; domain?: string | null }) =>
    request<PermissionRule>("POST", "/api/tools/rules", body),
  deleteRule: (id: string) => request<void>("DELETE", `/api/tools/rules/${id}`),
  storage: () => request<Storage>("GET", "/api/knowledge/storage"),
  knowledgeBases: () => request<KnowledgeBase[]>("GET", "/api/knowledge"),
  createKnowledgeBase: (name: string, description = "") =>
    request<KnowledgeBase>("POST", "/api/knowledge", { name, description }),
  patchKnowledgeBase: (id: string, body: { name?: string; description?: string; sensitive?: boolean }) =>
    request<KnowledgeBase>("PATCH", `/api/knowledge/${id}`, body),
  deleteKnowledgeBase: (id: string) => request<void>("DELETE", `/api/knowledge/${id}`),
  documents: (kbId: string) => request<Doc[]>("GET", `/api/knowledge/${kbId}/documents`),
  document: (id: string) => request<Doc>("GET", `/api/documents/${id}`),
  deleteDocument: (id: string) => request<void>("DELETE", `/api/documents/${id}`),
  passage: (chunkId: number) => request<Passage>("GET", `/api/chunks/${chunkId}`),
  memories: () => request<MemoryList>("GET", "/api/memory"),
  setMemoryEnabled: (enabled: boolean) => request<void>("PUT", "/api/memory/settings", { enabled }),
  addMemory: (content: string) => request<Memory>("POST", "/api/memory", { content }),
  editMemory: (id: string, content: string) => request<Memory>("PATCH", `/api/memory/${id}`, { content }),
  setMemorySensitive: (id: string, sensitive: boolean) =>
    request<Memory>("PATCH", `/api/memory/${id}`, { sensitive }),
  approveMemory: (id: string, content?: string) =>
    request<Memory>("POST", `/api/memory/${id}/approve`, content === undefined ? {} : { content }),
  rejectMemory: (id: string) => request<void>("POST", `/api/memory/${id}/reject`),
  deleteMemory: (id: string) => request<void>("DELETE", `/api/memory/${id}`),
  clearMemories: () => request<void>("DELETE", "/api/memory"),
  integrations: () => request<Integrations>("GET", "/api/integrations"),
  startGoogle: (services: GoogleService[]) =>
    request<{ url: string }>("POST", "/api/integrations/google/start", { services }),
  telegram: () => request<TelegramStatus>("GET", "/api/telegram"),
  pairTelegram: () => request<{ code: string; expires_at: string; link: string | null }>("POST", "/api/telegram/pair"),
  unpairTelegram: () => request<void>("DELETE", "/api/telegram"),
  setupTelegram: () => request<{ ok: boolean }>("POST", "/api/telegram/setup"),
  devices: () => request<DevicesOverview>("GET", "/api/devices"),
  devicePairingCode: (kind: Device["kind"] = "pc") =>
    request<{ code: string; expires_at: string }>("POST", "/api/devices/pairing-code", { kind }),
  changeDevice: (id: string, body: DeviceChange) => request<Device>("PATCH", `/api/devices/${id}`, body),
  removeDevice: (id: string) => request<void>("DELETE", `/api/devices/${id}`),
  disconnectAllDevices: () => request<{ removed: number }>("POST", "/api/devices/disconnect-all"),
  remoteApproval: () => request<RemoteApprovalStatus>("GET", "/api/remote-approval"),
  setRemoteApprovalPin: (pin: string, password: string, code?: string) =>
    request<void>("PUT", "/api/remote-approval/pin", { pin, password, code: code || null }),
  clearRemoteApprovalPin: () => request<void>("DELETE", "/api/remote-approval/pin"),
  setRemoteApproval: (enabled: boolean) => request<void>("PUT", "/api/remote-approval", { enabled }),
  syncSources: () => request<SyncOverview>("GET", "/api/sync"),
  addSyncSource: (body: SyncBody) => request<SyncSource>("POST", "/api/sync", body),
  editSyncSource: (id: string, body: { name?: string; interval_minutes?: number; enabled?: boolean }) =>
    request<SyncSource>("PATCH", `/api/sync/${id}`, body),
  deleteSyncSource: (id: string) => request<void>("DELETE", `/api/sync/${id}`),
  syncNow: (id: string) => request<SyncSource>("POST", `/api/sync/${id}/run`),
  disconnectGoogle: () => request<{ revoked: boolean }>("DELETE", "/api/integrations/google"),
  tasks: () => request<ScheduledTask[]>("GET", "/api/tasks"),
  goals: () => request<Goal[]>("GET", "/api/goals"),
  createGoal: (body: { title: string; why?: string; target_date?: string | null; sensitive?: boolean }) =>
    request<Goal>("POST", "/api/goals", body),
  editGoal: (
    id: string,
    body: { title?: string; why?: string; target_date?: string | null; status?: Goal["status"]; sensitive?: boolean },
  ) => request<Goal>("PATCH", `/api/goals/${id}`, body),
  goalProgress: (id: string, text: string) => request<Goal>("POST", `/api/goals/${id}/progress`, { text }),
  deleteGoal: (id: string) => request<void>("DELETE", `/api/goals/${id}`),
  followUps: () => request<FollowUp[]>("GET", "/api/follow-ups"),
  createFollowUp: (body: { who: string; what: string; nudge_after_days?: number; email?: string; urgent?: boolean }) =>
    request<FollowUp>("POST", "/api/follow-ups", body),
  editFollowUp: (id: string, body: { who?: string; what?: string; nudge_after_days?: number; done?: boolean; urgent?: boolean }) =>
    request<FollowUp>("PATCH", `/api/follow-ups/${id}`, body),
  deleteFollowUp: (id: string) => request<void>("DELETE", `/api/follow-ups/${id}`),
  todayAgenda: (tz: string) =>
    request<{ connected: boolean; events: { text: string; prep: string[] }[] }>(
      "GET",
      `/api/today/agenda?tz=${encodeURIComponent(tz)}`,
    ),
  checkFollowUpReplies: () =>
    request<{ replied: number; connected: boolean }>("POST", "/api/follow-ups/check"),
  suggestions: () => request<Suggestion[]>("GET", "/api/suggestions"),
  acceptSuggestion: (id: string) =>
    request<{ type: string; panel?: string | null; gone?: boolean }>("POST", `/api/suggestions/${id}/accept`),
  dismissSuggestion: (id: string) => request<void>("POST", `/api/suggestions/${id}/dismiss`),
  suggestionKinds: () => request<SuggestionKind[]>("GET", "/api/suggestions/kinds"),
  muteSuggestionKind: (kind: string, muted: boolean) =>
    request<SuggestionKind[]>("PUT", `/api/suggestions/kinds/${kind}`, { muted }),
  reviews: () => request<Reviews>("GET", "/api/reviews"),
  setReview: (
    kind: "daily" | "weekly" | "morning",
    body: { enabled: boolean; time: string; day?: string | null; timezone: string; private?: boolean },
  ) =>
    request<Reviews>("PUT", `/api/reviews/${kind}`, body),
  createTask: (body: TaskBody) => request<ScheduledTask>("POST", "/api/tasks", body),
  editTask: (id: string, body: TaskBody & { enabled?: boolean }) =>
    request<ScheduledTask>("PATCH", `/api/tasks/${id}`, body),
  deleteTask: (id: string) => request<void>("DELETE", `/api/tasks/${id}`),
  runTask: (id: string) => request<TaskRun>("POST", `/api/tasks/${id}/run`),
  taskRuns: (id: string) => request<TaskRun[]>("GET", `/api/tasks/${id}/runs`),
  actions: (status = "pending") => request<PendingAction[]>("GET", `/api/actions?status=${status}`),
  approveAction: (id: string) => request<PendingAction>("POST", `/api/actions/${id}/approve`),
  denyAction: (id: string) => request<PendingAction>("POST", `/api/actions/${id}/deny`),
  watchers: () => request<Watcher[]>("GET", "/api/watchers"),
  createWatcher: (body: WatcherBody) => request<Watcher>("POST", "/api/watchers", body),
  editWatcher: (id: string, body: WatcherBody) => request<Watcher>("PATCH", `/api/watchers/${id}`, body),
  deleteWatcher: (id: string) => request<void>("DELETE", `/api/watchers/${id}`),
  checkWatcher: (id: string) => request<Watcher>("POST", `/api/watchers/${id}/check`),
  watchEvents: (unseen = false) => request<WatchEvent[]>("GET", `/api/watch-events${unseen ? "?unseen=true" : ""}`),
  markWatchEventsSeen: (watcher?: string) =>
    request<void>("POST", "/api/watch-events/seen", watcher ? { watcher } : {}),
  graph: () => request<GraphOverview>("GET", "/api/graph"),
  addGraphEntity: (body: { name: string; kind: GraphKind; description?: string }) =>
    request<GraphEntity>("POST", "/api/graph/entities", body),
  editGraphEntity: (id: string, body: Partial<{ name: string; kind: GraphKind; description: string }>) =>
    request<GraphEntity>("PATCH", `/api/graph/entities/${id}`, body),
  approveGraphEntity: (id: string) => request<GraphEntity>("POST", `/api/graph/entities/${id}/approve`),
  deleteGraphEntity: (id: string) => request<void>("DELETE", `/api/graph/entities/${id}`),
  mergeGraphEntities: (keep: string, drop: string) => request<GraphEntity>("POST", "/api/graph/merge", { keep, drop }),
  addGraphRelation: (body: {
    subject_id: string;
    predicate: GraphPredicate;
    object_id?: string | null;
    value?: string;
    when?: string | null;
    reason?: string;
    because?: string | null;
  }) => request<GraphRelation>("POST", "/api/graph/relations", body),
  editGraphRelation: (
    id: string,
    body: Partial<{ predicate: GraphPredicate; value: string; when: string; clear_when: boolean }>,
  ) => request<GraphRelation>("PATCH", `/api/graph/relations/${id}`, body),
  approveGraphRelation: (id: string) => request<GraphRelation>("POST", `/api/graph/relations/${id}/approve`),
  rejectGraphRelation: (id: string) => request<void>("POST", `/api/graph/relations/${id}/reject`),
  deleteGraphRelation: (id: string) => request<void>("DELETE", `/api/graph/relations/${id}`),
  skills: () => request<SkillList>("GET", "/api/skills"),
  createSkill: (body: SkillInput) => request<Skill>("POST", "/api/skills", body),
  updateSkill: (id: string, body: Partial<SkillInput> & { enabled?: boolean }) =>
    request<Skill>("PATCH", `/api/skills/${id}`, body),
  deleteSkill: (id: string) => request<void>("DELETE", `/api/skills/${id}`),
  acceptSkill: (id: string) => request<Skill>("POST", `/api/skills/${id}/accept`),
  mcp: () => request<McpOverview>("GET", "/api/mcp"),
  approveMcpTool: (server: string, tool: string, approve: boolean) =>
    request<McpOverview>("POST", "/api/mcp/approvals", { server, tool, approve }),
  reconnectMcp: (server: string) => request<void>("POST", `/api/mcp/${encodeURIComponent(server)}/reconnect`),
  hooks: () => request<HooksStatus>("GET", "/api/hooks"),
  reloadExtensions: () => request<unknown>("POST", "/api/extensions/reload"),
  signOutMcp: (server: string) => request<void>("POST", `/api/mcp/${encodeURIComponent(server)}/sign-out`),
  toggleSharedSkill: (name: string, enabled: boolean) =>
    request<Skill>("PUT", `/api/skills/shared/${encodeURIComponent(name)}`, { enabled }),
  prefs: () => request<Prefs>("GET", "/api/settings"),
  setPref: (key: string, value: unknown) =>
    request<Prefs>("PUT", `/api/settings/${encodeURIComponent(key)}`, { value }),
  resetPref: (key: string) => request<Prefs>("DELETE", `/api/settings/${encodeURIComponent(key)}`),
  setWorkspacePref: (key: string, body: Partial<WorkspacePref>) =>
    request<Prefs>("PUT", `/api/settings/workspace/${encodeURIComponent(key)}`, body),
  resetWorkspacePref: (key: string) =>
    request<Prefs>("DELETE", `/api/settings/workspace/${encodeURIComponent(key)}`),
  createShare: (chatId: string, days?: number) =>
    request<ShareLink>("POST", `/api/chats/${chatId}/shares`, days ? { days } : {}),
  shares: (all = false) => request<ShareLink[]>("GET", `/api/shares${all ? "?all=true" : ""}`),
  revokeShare: (id: string) => request<void>("DELETE", `/api/shares/${id}`),
  openShare: (token: string) => request<SharedChat>("GET", `/api/share/${encodeURIComponent(token)}`),
  decideApproval: (chatId: string, approvalId: string, decision: "allow" | "deny", remember = false) =>
    request<void>("POST", `/api/chats/${chatId}/approvals/${approvalId}`, { decision, remember }),
};

// The web server holds each request body in memory up to 10 MB, so bigger files go
// up in chunks; the API alone decides the size limit.
const ONE_SHOT_MAX = 8 * 1024 * 1024;

/** Upload one file: small files in one request, larger ones in chunks. */
export async function uploadFile(
  target: { kbId: string } | { chatId: string },
  file: File,
  onProgress?: (fraction: number) => void,
): Promise<Doc> {
  if (file.size > ONE_SHOT_MAX) return uploadChunked(target, file, onProgress);
  const path =
    "kbId" in target ? `/api/knowledge/${target.kbId}/documents` : `/api/chats/${target.chatId}/attachments`;
  const res = await fetch(`${path}?name=${encodeURIComponent(file.name)}`, {
    method: "POST",
    headers: { "content-type": "application/octet-stream", "x-csrf-token": csrfToken() },
    credentials: "same-origin",
    body: file,
  });
  if (!res.ok) throw new ApiError(res.status, await errorText(res));
  return (await res.json()) as Doc;
}

async function uploadChunked(
  target: { kbId: string } | { chatId: string },
  file: File,
  onProgress?: (fraction: number) => void,
): Promise<Doc> {
  const where = "kbId" in target ? { knowledge_base_id: target.kbId } : { conversation_id: target.chatId };
  const session = await request<{ id: string; chunk_bytes: number }>("POST", "/api/uploads", {
    name: file.name,
    size: file.size,
    ...where,
  });
  try {
    let offset = 0;
    while (offset < file.size) {
      const res = await fetch(`/api/uploads/${session.id}?offset=${offset}`, {
        method: "PUT",
        headers: { "content-type": "application/octet-stream", "x-csrf-token": csrfToken() },
        credentials: "same-origin",
        body: file.slice(offset, offset + session.chunk_bytes),
      });
      if (!res.ok) throw new ApiError(res.status, await errorText(res));
      offset = ((await res.json()) as { received: number }).received;
      onProgress?.(offset / file.size);
    }
    return await request<Doc>("POST", `/api/uploads/${session.id}/complete`);
  } catch (e) {
    void request<void>("DELETE", `/api/uploads/${session.id}`).catch(() => undefined);
    throw e;
  }
}

export const fileUrl = (docId: string) => `/api/documents/${docId}/file`;

/** POST the export request and save the JSON file the API returns. */
export async function downloadExport(): Promise<void> {
  const res = await fetch("/api/account/export", {
    method: "POST",
    headers: { "x-csrf-token": csrfToken() },
    credentials: "same-origin",
  });
  if (!res.ok) throw new ApiError(res.status, await errorText(res));
  const disposition = res.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "vero-export.json";
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export type StreamEvent =
  | {
      event: "start";
      data: { conversation_id: string; user_message_id: number; model: string; mode?: ThinkingMode; route?: string | null };
    }
  | { event: "reasoning"; data: { text: string } }
  | { event: "checking"; data: Record<string, never> }
  | { event: "checked"; data: { check: SelfCheck; text: string } }
  | { event: "delta"; data: { text: string } }
  | {
      event: "done";
      data: { message_id: number; cost_usd: number | null; total_cost_usd: number;
        sources?: Source[];
        memory_proposals?: string[];
        graph_proposals?: string[];
        route?: string | null;
        // The month's budget, when it is near or past its limit.
        budget?: BudgetInfo | null;
      };
    }
  | { event: "error"; data: { message: string } }
  // Stopped with the Stop button (perhaps in another tab); what was written is kept.
  | { event: "stopped"; data: Record<string, never> }
  | { event: "tool_start"; data: ToolStep }
  | { event: "tool_end"; data: { id: string; status: "done" | "error"; output: string | null } }
  | { event: "approval"; data: PendingApproval }
  | { event: "approval_done"; data: { approval_id: string; decision: string } }
  | { event: "compacting"; data: Record<string, never> }
  | { event: "compacted"; data: { summary: string; summary_upto_id: number } }
  | { event: "notice"; data: { message: string } };

/** Where a reply goes: continue the chat, a new version after a reply (edit), or a retry. */
export type TurnTarget =
  | { kind: "continue" }
  | { kind: "edit"; parentId: number | null }
  | { kind: "retry"; messageId: number };

/** POST a message and parse the text/event-stream reply incrementally. */
export type VoiceStatus = { stt: boolean; tts: "off" | "browser" | "server"; max_seconds: number; keep_recordings: boolean; read_aloud: boolean; wake?: boolean; live?: boolean };

export type ResearchStatus = { available: boolean; web: boolean; max_questions: number; max_sources: number; max_budget_usd: number };
export const researchApi = {
  status: () => request<ResearchStatus>("GET", "/api/research"),
};

export type VoiceWord = { id: string; heard: string; meant: string };
export const voiceApi = {
  status: () => request<VoiceStatus>("GET", "/api/voice"),
  words: () => request<VoiceWord[]>("GET", "/api/voice/words"),
  addWord: (heard: string, meant: string) => request<VoiceWord>("POST", "/api/voice/words", { heard, meant }),
  deleteWord: (id: string) => request<void>("DELETE", `/api/voice/words/${encodeURIComponent(id)}`),
  /** A WAV recording to text. partial: a live transcript of a recording still going on. */
  async transcribe(audio: Blob, opts: { conversationId?: string | null; partial?: boolean; signal?: AbortSignal } = {}) {
    const q = new URLSearchParams();
    if (opts.conversationId) q.set("conversation_id", opts.conversationId);
    if (opts.partial) q.set("partial", "true");
    const res = await fetch(`/api/voice/transcribe?${q}`, {
      method: "POST",
      headers: { "content-type": audio.type || "audio/wav", "x-csrf-token": csrfToken() },
      credentials: "same-origin",
      body: audio,
      signal: opts.signal,
    });
    if (!res.ok) throw new ApiError(res.status, await errorText(res));
    return (await res.json()) as { text: string; kept: boolean };
  },
  async speak(text: string, signal: AbortSignal, conversationId?: string | null): Promise<ArrayBuffer> {
    const q = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
    const res = await fetch(`/api/voice/speak${q}`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-csrf-token": csrfToken() },
      credentials: "same-origin",
      body: JSON.stringify({ text }),
      signal,
    });
    if (!res.ok) throw new ApiError(res.status, await errorText(res));
    return res.arrayBuffer();
  },
};

export type NotifyChannel = "push" | "email" | "telegram";
export type AppNotification = {
  id: string;
  kind: string;
  title: string;
  body: string;
  link: string;
  created_at: string;
  read: boolean;
  delivered: Record<string, string>;
};
export type NotifySettings = {
  available: NotifyChannel[];
  channels: NotifyChannel[];
  quiet_start: string | null;
  quiet_end: string | null;
  timezone: string;
  email: string | null;
  email_verified: boolean;
  telegram_paired: boolean;
  push_key: string;
  browsers: { id: string; label: string }[];
  /** Urgent calls: the server has a call provider; your confirmed number and choices. */
  calls_available: boolean;
  phone: string | null;
  phone_verified: boolean;
  calls_enabled: boolean;
  call_at_night: boolean;
  call_name: string;
  /** Say what it's about (off: only "something needs you"). */
  call_details: boolean;
  previews: boolean;
};
/** An urgent or important alert, or a missed call, not yet acknowledged. */
export type NeedsYou = {
  id: string;
  kind: string;
  level: "normal" | "important" | "urgent";
  title: string;
  body: string;
  link: string;
  created_at: string;
  call: "placed" | "answered" | "missed" | "unknown" | null;
  can_call_again: boolean;
};

export type UsageRow = { cost_usd: number; calls: number; input_tokens: number; output_tokens: number };
export type BudgetInfo = {
  cap_usd: number;
  spent_usd: number;
  percent: number;
  state: "off" | "ok" | "warn" | "over";
  action: "stop" | "downgrade";
  warn_percent: number;
};
export type UsageDashboard = {
  days: number;
  since: string;
  scope: "me" | "all";
  can_see_all: boolean;
  budget: BudgetInfo;
  month_spent_usd: number;
  totals: UsageRow & { tool_calls: number; errors: number; avg_latency_ms: number };
  per_day: (UsageRow & { day: string })[];
  per_feature: (UsageRow & { feature: string; label: string })[];
  per_model: (UsageRow & { model: string; label: string })[];
  per_chat: (UsageRow & { id: string | null; title: string })[];
  per_user: (UsageRow & { name: string })[];
  cache: { read_tokens: number; write_tokens: number; uncached_tokens: number; hit_rate: number; saved_usd: number | null; disabled: boolean };
  routes: { at: string; route: string; model: string }[];
};
export const usageApi = {
  get: (days: number, scope: "me" | "all") =>
    request<UsageDashboard>("GET", `/api/usage?days=${days}&scope=${scope}`),
};

export type ToolPolicyRow = {
  tool: string;
  description: string;
  risk: string;
  action: string;
  protected: boolean; // send / delete / pay / book: always asks
  effect: "ask" | "deny" | "allow" | null;
};
export type ConnectionRow = {
  kind: "google" | "notion" | "telegram" | "mcp";
  id: string;
  name: string;
  scopes: string[];
  created_at: string | null;
  last_used_at: string | null;
  expires_at: string | null;
  status: "active" | "expired" | "revoked";
  owner_only: boolean;
};
export type AuditGroup = "all" | "signin" | "approvals" | "connections" | "settings" | "alerts";
export type AuditRow = { id: number; at: string; action: string; user: string | null; detail: Record<string, unknown> };
export const securityApi = {
  audit: (group: AuditGroup, before?: number) =>
    request<AuditRow[]>(
      "GET",
      `/api/security/audit?group=${group}&limit=50${before !== undefined ? `&before=${before}` : ""}`,
    ),
  connections: () => request<ConnectionRow[]>("GET", "/api/security/connections"),
  revoke: (kind: string, id: string) =>
    request<void>("DELETE", `/api/security/connections/${kind}/${encodeURIComponent(id)}`),
  toolPolicy: () => request<ToolPolicyRow[]>("GET", "/api/security/tool-policy"),
  setToolPolicy: (tool: string, effect: "ask" | "deny" | "allow" | "default") =>
    request<ToolPolicyRow>("PUT", `/api/security/tool-policy/${encodeURIComponent(tool)}`, { effect }),
};

export const notifyApi = {
  list: () => request<{ items: AppNotification[]; unread: number }>("GET", "/api/notifications"),
  markRead: () => request<void>("POST", "/api/notifications/read"),
  settings: () => request<NotifySettings>("GET", "/api/notifications/settings"),
  save: (
    body: Partial<
      Pick<
        NotifySettings,
        "channels" | "quiet_start" | "quiet_end" | "timezone" | "calls_enabled" | "call_at_night" | "call_name" | "call_details" | "previews"
      >
    >,
  ) =>
    request<NotifySettings>("PUT", "/api/notifications/settings", body),
  subscribe: (body: { endpoint: string; p256dh: string; auth: string; label: string }) =>
    request<void>("POST", "/api/notifications/push", body),
  unsubscribe: (endpoint: string) => request<void>("POST", "/api/notifications/push/remove", { endpoint }),
  removeBrowser: (id: string) => request<void>("DELETE", `/api/notifications/push/${encodeURIComponent(id)}`),
  setEmail: (email: string) => request<void>("POST", "/api/notifications/email", { email }),
  verifyEmail: (code: string) => request<void>("POST", "/api/notifications/email/verify", { code }),
  setPhone: (phone: string) => request<void>("POST", "/api/notifications/phone", { phone }),
  verifyPhone: (code: string) => request<void>("POST", "/api/notifications/phone/verify", { code }),
  removePhone: () => request<void>("DELETE", "/api/notifications/phone"),
  testCall: () => request<void>("POST", "/api/notifications/phone/test"),
  needs: () => request<NeedsYou[]>("GET", "/api/notifications/needs"),
  ack: (id: string) => request<void>("POST", `/api/notifications/${encodeURIComponent(id)}/ack`),
  callAgain: (id: string) => request<void>("POST", `/api/notifications/${encodeURIComponent(id)}/call-again`),
  test: () => request<void>("POST", "/api/notifications/test"),
  setChannels: (kind: "task" | "watcher", id: string, channels: NotifyChannel[] | null) =>
    request<void>("PUT", `/api/notifications/channels/${kind}/${encodeURIComponent(id)}`, { channels }),
};

/** Events that end a reply: nothing follows them. */
const FINAL_EVENTS = new Set(["done", "error", "stopped"]);
/** The server sends a comment every 15 s while a reply is quiet; this much silence means
 * the connection died without telling us (a phone that slept, a network switch). */
const STALL_MS = 40_000;
/** How long to keep trying to reach a reply again before giving up. */
const RESUME_GIVE_UP_MS = 5 * 60_000;

/** The reply ended a while ago and its events are gone: reload the chat instead. */
export class ReplyGoneError extends Error {
  constructor() {
    super("The reply is no longer streaming.");
    this.name = "ReplyGoneError";
  }
}

type Cursor = { last: number; final: boolean };

/** Reads one text/event-stream response, passing events on and remembering the id of the
 * last one. Resolves when the response ends; rejects with AbortError if `signal` fires or
 * the connection goes quiet for too long. */
async function readStream(
  res: Response,
  cursor: Cursor,
  onEvent: (ev: StreamEvent) => void,
  signal: AbortSignal | undefined,
): Promise<void> {
  if (!res.body) return;
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let stalled = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const arm = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      stalled = true;
      void reader.cancel().catch(() => undefined);
    }, STALL_MS);
  };
  const onAbort = () => void reader.cancel().catch(() => undefined);
  signal?.addEventListener("abort", onAbort);
  // Back on screen after a while: check at once instead of waiting for the watchdog.
  let hiddenAt = 0;
  const onVisible = () => {
    if (document.visibilityState === "hidden") hiddenAt = Date.now();
    else if (hiddenAt && Date.now() - hiddenAt > 10_000) {
      stalled = true;
      void reader.cancel().catch(() => undefined);
    }
  };
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", onVisible);
  let buffer = "";
  try {
    arm();
    for (;;) {
      const { value, done } = await reader.read();
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      if (done) break;
      arm();
      buffer += value;
      let idx: number;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        const id = /^id: (\d+)$/m.exec(block);
        if (id) {
          const n = Number(id[1]);
          if (n <= cursor.last) continue; // already seen (a replay overlapping)
          cursor.last = n;
        }
        const parsed = parseSseBlock(block);
        if (parsed) {
          if (FINAL_EVENTS.has(parsed.event)) cursor.final = true;
          onEvent(parsed);
        }
      }
    }
  } catch (err) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    if (!stalled) throw err; // a broken connection: the caller picks the reply up again
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
    if (typeof document !== "undefined") document.removeEventListener("visibilitychange", onVisible);
  }
}

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      reject(new DOMException("Aborted", "AbortError"));
    });
  });

/** Keeps following a reply until it ends, reconnecting after lost connections from the
 * last event seen. Rejects with ReplyGoneError if the server no longer has it. */
async function keepFollowing(
  chatId: string,
  cursor: Cursor,
  onEvent: (ev: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const started = Date.now();
  let wait = 500;
  while (!cursor.final) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    let res: Response | null = null;
    try {
      res = await fetch(`/api/chats/${encodeURIComponent(chatId)}/stream?after=${cursor.last}`, {
        credentials: "same-origin",
        headers: { accept: "text/event-stream" },
        signal,
      });
    } catch (err) {
      if (signal?.aborted) throw err;
      res = null; // offline: try again shortly
    }
    if (res?.status === 204) throw new ReplyGoneError();
    if (res && !res.ok && res.status !== 502 && res.status !== 503 && res.status !== 504)
      throw new ApiError(res.status, await errorText(res));
    if (res?.ok) {
      try {
        await readStream(res, cursor, onEvent, signal);
        wait = 500;
      } catch (err) {
        if (signal?.aborted) throw err;
      }
      if (cursor.final) return;
      // The server closed the stream without an ending: the reply finished (or was
      // stopped) between two events we saw. The next request finds out which.
    }
    if (Date.now() - started > RESUME_GIVE_UP_MS) throw new ReplyGoneError();
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      await Promise.race([
        new Promise<void>((r) => window.addEventListener("online", () => r(), { once: true })),
        sleep(10_000, signal),
      ]);
    } else await sleep(wait, signal);
    wait = Math.min(wait * 2, 8_000);
  }
}

export async function streamMessage(
  chatId: string,
  content: string,
  model: string | undefined,
  onEvent: (ev: StreamEvent) => void,
  signal?: AbortSignal,
  attachments: string[] = [],
  target: TurnTarget = { kind: "continue" },
  artifactId?: string,
  research = false,
  spoken = false,
): Promise<void> {
  const retry = target.kind === "retry";
  const url = retry ? `/api/chats/${chatId}/messages/${target.messageId}/retry` : `/api/chats/${chatId}/messages`;
  // So "tomorrow at 9" means 9 where the person is.
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const body = retry
    ? { ...(model ? { model } : {}), ...(timezone ? { timezone } : {}) }
    : {
        content,
        ...(timezone ? { timezone } : {}),
        ...(model ? { model } : {}),
        ...(attachments.length ? { attachments } : {}),
        ...(target.kind === "edit" ? { parent_id: target.parentId } : {}),
        ...(artifactId ? { artifact_id: artifactId } : {}),
        ...(research ? { research: true } : {}),
        // Said aloud and answered aloud: a short, quick, conversational reply.
        ...(spoken && !research ? { spoken: true } : {}),
      };
  const res = await fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json", "x-csrf-token": csrfToken() },
    credentials: "same-origin",
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) throw new ApiError(res.status, await errorText(res));
  const cursor: Cursor = { last: 0, final: false };
  try {
    await readStream(res, cursor, onEvent, signal);
  } catch (err) {
    if (signal?.aborted) throw err;
  }
  // The connection dropped mid-reply: the reply carries on at the server; catch up.
  if (!cursor.final) await keepFollowing(chatId, cursor, onEvent, signal);
}

/** Follow a reply that is already being written (e.g. after opening its chat again),
 * from its first event. Aborting `signal` only stops following, not the reply. */
export async function followReply(
  chatId: string,
  onEvent: (ev: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  await keepFollowing(chatId, { last: 0, final: false }, onEvent, signal);
}

/** Stop the reply being written in a chat; the part written so far is kept. */
export async function stopReply(chatId: string): Promise<void> {
  await request<void>("POST", `/api/chats/${encodeURIComponent(chatId)}/stop`);
}

export function parseSseBlock(block: string): StreamEvent | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!data.length) return null;
  try {
    return { event, data: JSON.parse(data.join("\n")) } as StreamEvent;
  } catch {
    return null;
  }
}
