import { engineInfo } from "./engine";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** A machine-readable reason, such as "too_large" or "offline_mode". */
    readonly code?: string,
    /** The rest of the engine's reason, such as a notice's destination. */
    readonly detail?: Record<string, unknown>,
  ) {
    super(message);
  }
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const { baseUrl, token } = await engineInfo();
  const res = await fetch(baseUrl + path, {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...init.headers,
    },
  });
  if (!res.ok) {
    let message = res.statusText;
    let code: string | undefined;
    let extra: Record<string, unknown> | undefined;
    try {
      const body = await res.json();
      const detail = body.detail;
      if (typeof detail === "string") message = detail;
      else if (detail && typeof detail.message === "string") {
        message = detail.message;
        code = detail.code;
        extra = detail;
      } else message = body.error ?? message;
    } catch {
      /* keep the status text */
    }
    throw new ApiError(res.status, message, code, extra);
  }
  return res;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await send(path, init);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** Read a Server-Sent Events body, calling onEvent for each complete event. */
export async function readEvents(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: ChatEvent) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const flush = (block: string) => {
    let type = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) type = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    if (data.length) onEvent({ type, ...JSON.parse(data.join("\n")) } as ChatEvent);
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let end = buffer.indexOf("\n\n");
    while (end >= 0) {
      flush(buffer.slice(0, end));
      buffer = buffer.slice(end + 2);
      end = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) flush(buffer);
}

export type FitLabel = "runs_well" | "runs_slowly" | "too_large" | null;

export interface Hardware {
  memory_mb: number;
  chip: string;
  free_disk_mb: number;
  os: string;
  arch: string;
  engine: "mlx" | "llama.cpp";
}

/** Where a model stands on this computer. "waiting" means the download waits for a connection. */
export type ModelStatus =
  | "available"
  | "queued"
  | "downloading"
  | "verifying"
  | "waiting"
  | "paused"
  | "ready"
  | "failed";

export interface CatalogueModel {
  id: string;
  name: string;
  role: "chat" | "embedding" | "reranker";
  blurb: string;
  format: "gguf" | "mlx";
  size_bytes: number;
  memory_needed_mb: number | null;
  fit_label: FitLabel;
  context_length: number | null;
  built_in: boolean;
  status: ModelStatus;
  downloaded_bytes: number;
  error: string | null;
  in_use: boolean;
}

export type ServerRole = "embedding" | "reranker" | "chat";

export interface ServerState {
  state: "stopped" | "starting" | "running" | "crashed" | "failed";
  error: string | null;
  model_id: string | null;
  engine: "llama.cpp" | "mlx" | null;
}

export interface ModelsInfo {
  memory_mb: number;
  free_disk_mb: number;
  offline_mode: boolean;
  chat_model_id: string | null;
  recommended_chat_model: string | null;
  runtime: { llama_server: boolean; mlx: boolean };
  servers: Record<ServerRole, ServerState>;
  models: CatalogueModel[];
}

export interface Collection {
  id: string;
  name: string;
  description: string | null;
  file_count: number;
  created_at: number;
  updated_at: number;
}

export interface Settings {
  offline_mode: boolean;
  share_usage_data: boolean;
  ocr: boolean;
  new_chat_scope: "all" | "last_collection";
  theme: "light" | "dark" | "system";
  chat_model_id: string | null;
}

export type FileStatus =
  | "queued"
  | "parsing"
  | "ocr"
  | "chunking"
  | "embedding"
  | "ready"
  | "failed";

export interface LibraryFile {
  id: string;
  path: string;
  display_name: string;
  mime_type: string | null;
  size_bytes: number | null;
  status: FileStatus;
  error_step: string | null;
  error_message: string | null;
  page_count: number | null;
  needs_ocr: boolean;
  title: string | null;
  created_at: number;
  indexed_at: number | null;
  collection_ids: string[];
}

export interface ImportStatus {
  paused: boolean;
  active: boolean;
  total: number;
  done: number;
  failed: number;
  current: { file_id: string; name: string; status: FileStatus } | null;
  waiting_for: "embedding_model" | null;
  waiting_files: number;
}

export interface ImportCounts {
  queued: number;
  unchanged: number;
  already_queued: number;
  unsupported: number;
  missing: number;
}

/** One passage that search found (M1-06, M1-07). */
export interface SearchHit {
  passage_id: string;
  file_id: string;
  file_name: string;
  text: string;
  heading_path: string | null;
  kind: "text" | "table" | "figure" | "transcript";
  page_start: number | null;
  page_end: number | null;
  is_ocr: boolean;
  /** Reranker relevance from 0 to 1, or null when the reranker didn't run. */
  score: number | null;
  fused_score: number;
  matched_by: ("keyword" | "meaning")[];
}

export interface SearchResult {
  query: string;
  scope: "all" | "collection" | "files";
  mode: "hybrid" | "keyword" | "meaning" | "none";
  reranked: boolean;
  /** False when nothing passed the relevance threshold (M1-10). */
  found: boolean;
  results: SearchHit[];
  /** The nearest passages, offered when nothing was found. */
  related: SearchHit[];
  notes: ("search_model_not_running" | "reranker_not_running")[];
  took_ms: number;
}

export interface SearchScope {
  collectionId?: string | null;
  fileIds?: string[];
}

/** Which files a chat reads (M1-05). */
export type ChatScope =
  | { type: "all" }
  | { type: "collection"; id: string }
  | { type: "files"; ids: string[] };

/** A numbered source in an answer (M1-08). Messages keep passage ids, not copies. */
export interface Citation {
  number: number;
  passage_id: string;
  file_id: string;
  file_name: string;
  heading_path: string | null;
  page_start: number | null;
  page_end: number | null;
  is_ocr: boolean;
  score: number | null;
  excerpt: string;
}

export type ChatNote =
  | "search_model_not_running"
  | "reranker_not_running"
  | "whole_document_too_long"
  | "whole_document_too_many_files"
  | "weak_match"
  | "stopped"
  | "cut_off";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  /** The fixed "couldn't find this" answer; its citations are the nearest passages (M1-10). */
  not_found: boolean;
  /** Passages left out because they didn't fit the model (M1-11). */
  passages_dropped: number;
  model_id: string | null;
  created_at: number;
  citations: Citation[];
  /** Only on an answer just written, not on saved ones. */
  notes?: ChatNote[];
  too_long_files?: string[];
}

export interface ChatSummary {
  id: string;
  title: string | null;
  scope: ChatScope;
  whole_document: boolean;
  message_count: number;
  created_at: number;
  updated_at: number;
}

export interface SnippetPart {
  text: string;
  /** A word that matched the search. */
  match: boolean;
}

/** A chat found by history search (M1-17), with its best matching message. */
export interface ChatHit extends ChatSummary {
  match: {
    message_id: string;
    role: "user" | "assistant";
    hits: number;
    snippet: SnippetPart[];
  };
}

/** Somewhere Burrow can connect to, and what it sends there (M1-19). */
export interface NetworkPurpose {
  id: string;
  label: string;
  destination: string;
  hosts: string[];
  sends: string;
  /** When the person allowed it after reading the notice, or null. */
  allowed_since: number | null;
}

export interface NetworkInfo {
  offline_mode: boolean;
  purposes: NetworkPurpose[];
  recent: { purpose: string; host: string; allowed: boolean; at: number }[];
}

/** The notice the engine returns, with code "notice_needed", before the first connection. */
export interface NetworkNotice {
  purpose: string;
  destination: string;
  hosts: string[];
  sends: string;
}

/** The network gate's answer before an update check or download (M1-23). */
export type UpdatePermission =
  | { allowed: true }
  | { allowed: false; reason: "offline_mode" | "not_set_up" | "host_not_allowed" }
  | { allowed: false; reason: "notice_needed"; notice: NetworkNotice };

export function noticeFrom(err: unknown): NetworkNotice | null {
  if (!(err instanceof ApiError) || err.code !== "notice_needed" || !err.detail) return null;
  const d = err.detail;
  return {
    purpose: String(d.purpose),
    destination: String(d.destination),
    hosts: Array.isArray(d.hosts) ? d.hosts.map(String) : [],
    sends: String(d.sends ?? ""),
  };
}

export interface DeletePreview {
  /** Files removed from Burrow (only in this collection). */
  files: number;
  /** Files that stay because another collection holds them too. */
  files_kept: number;
  chats: number;
}

export interface Chat extends ChatSummary {
  messages: ChatMessage[];
  answering: boolean;
}

export interface AnswerSources {
  mode: "search" | "whole_document";
  passages: number;
  files: number;
  passages_dropped: number;
  notes: ChatNote[];
  too_long_files: string[];
}

/** One event of a streamed answer (M1-16). */
export type ChatEvent =
  | { type: "status"; state: "searching" | "starting_model" }
  | ({ type: "sources" } & AnswerSources)
  | { type: "token"; text: string }
  | { type: "done"; message: ChatMessage; chat: ChatSummary }
  | {
      type: "error";
      code: "chat_model_not_running" | "context_too_small" | "stopped" | string;
      message: string;
    };

/** The cited passage in place, for the source viewer. */
export interface PassageContext {
  passage_id: string;
  file: {
    id: string;
    name: string;
    path: string;
    page_count: number | null;
    mime_type: string | null;
  };
  page_start: number | null;
  page_end: number | null;
  passages: {
    id: string;
    text: string;
    kind: string;
    heading_path: string | null;
    page_start: number | null;
    page_end: number | null;
    is_ocr: boolean;
    cited: boolean;
  }[];
}

const chatPath = (id: string) => `/v1/chats/${encodeURIComponent(id)}`;

export const api = {
  chats: () => request<{ chats: ChatSummary[] }>("/v1/chats"),
  searchChats: (query: string) =>
    request<{ chats: ChatHit[] }>(`/v1/chats?q=${encodeURIComponent(query)}`),
  chat: (id: string) => request<Chat>(chatPath(id)),
  createChat: (scope: ChatScope, wholeDocument = false) =>
    request<Chat>("/v1/chats", {
      method: "POST",
      body: JSON.stringify({ scope, whole_document: wholeDocument }),
    }),
  updateChat: (
    id: string,
    change: { title?: string; scope?: ChatScope; whole_document?: boolean },
  ) => request<Chat>(chatPath(id), { method: "PATCH", body: JSON.stringify(change) }),
  deleteChat: (id: string) => request<void>(chatPath(id), { method: "DELETE" }),
  stopChat: (id: string) =>
    request<{ stopped: boolean }>(`${chatPath(id)}/stop`, { method: "POST" }),
  /** Ask a question; the answer arrives through onEvent as it's written. */
  ask: async (id: string, content: string, onEvent: (event: ChatEvent) => void) => {
    const res = await send(`${chatPath(id)}/messages`, {
      method: "POST",
      body: JSON.stringify({ content }),
    });
    if (!res.body) throw new ApiError(0, "The engine sent no answer");
    await readEvents(res.body, onEvent);
  },
  passageContext: (passageId: string) =>
    request<PassageContext>(`/v1/passages/${encodeURIComponent(passageId)}/context`),

  system: () =>
    request<{ hardware: Hardware; recommended_chat_model: string | null }>("/v1/system"),
  models: () => request<ModelsInfo>("/v1/models"),
  downloadModel: (id: string, confirmTooLarge = false) =>
    request<{ queued: string[] }>(`/v1/models/${encodeURIComponent(id)}/download`, {
      method: "POST",
      body: JSON.stringify({ confirm_too_large: confirmTooLarge }),
    }),
  pauseModel: (id: string) =>
    request<void>(`/v1/models/${encodeURIComponent(id)}/pause`, { method: "POST" }),
  retryDownloads: () => request<void>("/v1/models/retry", { method: "POST" }),
  removeModel: (id: string) =>
    request<void>(`/v1/models/${encodeURIComponent(id)}`, { method: "DELETE" }),
  useModel: (id: string, confirmTooLarge = false) =>
    request<{ chat_model_id: string }>(`/v1/models/${encodeURIComponent(id)}/use`, {
      method: "POST",
      body: JSON.stringify({ confirm_too_large: confirmTooLarge }),
    }),
  restartServer: (role: ServerRole) =>
    request<{ servers: Record<ServerRole, ServerState> }>(
      `/v1/models/servers/${role}/restart`,
      { method: "POST" },
    ),
  collections: () => request<{ collections: Collection[] }>("/v1/collections"),
  createCollection: (name: string) =>
    request<Collection>("/v1/collections", { method: "POST", body: JSON.stringify({ name }) }),
  deletePreview: (id: string) =>
    request<DeletePreview>(`/v1/collections/${encodeURIComponent(id)}/delete-preview`),
  deleteCollection: (id: string) =>
    request<void>(`/v1/collections/${encodeURIComponent(id)}`, { method: "DELETE" }),
  importPaths: (paths: string[], collectionId: string | null) =>
    request<ImportCounts>("/v1/imports", {
      method: "POST",
      body: JSON.stringify({ paths, collection_id: collectionId }),
    }),
  importStatus: () => request<ImportStatus>("/v1/imports"),
  pauseImports: () => request<ImportStatus>("/v1/imports/pause", { method: "POST" }),
  resumeImports: () => request<ImportStatus>("/v1/imports/resume", { method: "POST" }),
  files: (collectionId: string | null) =>
    request<{ files: LibraryFile[]; total: number }>(
      collectionId ? `/v1/files?collection_id=${encodeURIComponent(collectionId)}` : "/v1/files",
    ),
  retryFile: (id: string) =>
    request<{ file_id: string }>(`/v1/files/${encodeURIComponent(id)}/retry`, { method: "POST" }),
  removeFile: (id: string) =>
    request<void>(`/v1/files/${encodeURIComponent(id)}`, { method: "DELETE" }),
  search: (query: string, scope: SearchScope = {}, limit?: number) =>
    request<SearchResult>("/v1/search", {
      method: "POST",
      body: JSON.stringify({
        query,
        collection_id: scope.collectionId ?? null,
        file_ids: scope.fileIds ?? [],
        ...(limit ? { limit } : {}),
      }),
    }),
  network: () => request<NetworkInfo>("/v1/network"),
  allowNetwork: (purpose: string) =>
    request<void>(`/v1/network/consents/${encodeURIComponent(purpose)}`, { method: "POST" }),
  stopNetwork: (purpose: string) =>
    request<void>(`/v1/network/consents/${encodeURIComponent(purpose)}`, { method: "DELETE" }),
  updatePermission: (url: string) =>
    request<UpdatePermission>("/v1/updates/permission", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  settings: () => request<{ settings: Settings }>("/v1/settings"),
  putSetting: (key: keyof Settings, value: Settings[keyof Settings]) =>
    request<{ key: string; value: unknown }>(`/v1/settings/${key}`, {
      method: "PUT",
      body: JSON.stringify({ value }),
    }),
};
