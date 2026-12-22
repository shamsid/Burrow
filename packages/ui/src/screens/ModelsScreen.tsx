import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { FitBadge } from "../components/FitBadge";
import { Modal } from "../components/Modal";
import { NavigationToggle, type ScreenNavigationProps } from "../components/NavigationToggle";
import {
    api,
    noticeFrom,
    type CatalogueModel,
    type ModelsInfo,
    type NetworkNotice,
    type ServerRole,
    type ServerState,
} from "../lib/api";
import { diskLabel, gigabytes, memoryLabel, percent, progressLabel } from "../lib/format";

const BUSY = new Set(["queued", "downloading", "verifying", "waiting"]);

/** Poll quickly while something moves, slowly otherwise. */
function refetchEvery(data: ModelsInfo | undefined): number {
  if (!data) return 2000;
  const moving =
    data.models.some((m) => BUSY.has(m.status)) ||
    Object.values(data.servers ?? {}).some((s) => s.state === "starting");
  return moving ? 1000 : 5000;
}

type Confirming = { model: CatalogueModel; action: "download" | "use" };

export function ModelsScreen({ navigationOpen, onOpenNavigation }: ScreenNavigationProps) {
  const qc = useQueryClient();
  const system = useQuery({ queryKey: ["system"], queryFn: api.system });
  const models = useQuery({
    queryKey: ["models"],
    queryFn: api.models,
    refetchInterval: (q) => refetchEvery(q.state.data),
  });
  const [problem, setProblem] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<Confirming | null>(null);
  const [removing, setRemoving] = useState<CatalogueModel | null>(null);
  // M1-19: the notice shown before Burrow first connects anywhere for a purpose.
  const [notice, setNotice] = useState<{ notice: NetworkNotice; run: () => Promise<unknown> } | null>(
    null,
  );

  // The engine chooses the chat model when the first one finishes downloading:
  // refresh the settings then, so the Chats screen knows it can ask.
  const chosen = models.data?.chat_model_id;
  useEffect(() => {
    if (chosen !== undefined) void qc.invalidateQueries({ queryKey: ["settings"] });
  }, [chosen, qc]);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["models"] });
    void qc.invalidateQueries({ queryKey: ["settings"] });
  };
  const onError = (err: Error) => {
    setProblem(err.message);
  };
  const act = useMutation({
    mutationFn: async (run: () => Promise<unknown>) => run(),
    onMutate: () => setProblem(null),
    onSuccess: refresh,
    onError: (err: Error, run) => {
      const needed = noticeFrom(err);
      if (needed) setNotice({ notice: needed, run });
      else onError(err);
    },
  });
  const offlineOff = useMutation({
    mutationFn: () => api.putSetting("offline_mode", false),
    onSuccess: () => {
      setProblem(null);
      refresh();
    },
    onError,
  });

  const hw = system.data?.hardware;
  const info = models.data;
  const all = info?.models ?? [];
  const chat = all.filter((m) => m.role === "chat");
  const search = all.filter((m) => m.role !== "chat");
  const byId = new Map(all.map((m) => [m.id, m]));
  const activeChat = info?.chat_model_id ? byId.get(info.chat_model_id) : undefined;
  const recommendedChat = chat.find((m) => m.id === info?.recommended_chat_model);
  const showRecommendedStart =
    info !== undefined &&
    info.chat_model_id === null &&
    !info.offline_mode &&
    recommendedChat?.status === "available";

  const download = (m: CatalogueModel, confirm = false) =>
    act.mutate(() => api.downloadModel(m.id, confirm));
  const use = (m: CatalogueModel, confirm = false) => act.mutate(() => api.useModel(m.id, confirm));

  const crashed = info
    ? (Object.entries(info.servers) as [ServerRole, ServerState][]).filter(
        ([, s]) => s.state === "crashed" || s.state === "failed",
      )
    : [];
  const smaller = (current: CatalogueModel | undefined) =>
    chat
      .filter((m) => current && m.id !== current.id && m.size_bytes < current.size_bytes)
      .sort((a, b) => b.size_bytes - a.size_bytes)[0];

  const needsDownload = chat.some((m) => m.status !== "ready");

  return (
    <main className="main">
      <header className="page-header">
        <NavigationToggle navigationOpen={navigationOpen} onOpenNavigation={onOpenNavigation} />
        <h1>Models</h1>
      </header>

      <div className="page-body stack" style={{ gap: 24 }}>
        <div className="page-toolbar">
          <div>
            <h2>Models on this computer</h2>
            <p>Burrow runs these models itself. Only models that fit this computer are offered by default.</p>
          </div>
        </div>

        {hw && (
          <div className="metric-grid" role="group" aria-label="This computer">
            <div className="card metric">
              <span className="label">Chat model</span>
              <span className="metric-value">{activeChat?.name ?? "None yet"}</span>
              <span className="meta">{chatStateLine(info, activeChat)}</span>
            </div>
            <div className="card metric">
              <span className="label">Memory</span>
              <span className="metric-value">{memoryLabel(hw.memory_mb)}</span>
              <span className="meta">{hw.chip}</span>
            </div>
            <div className="card metric">
              <span className="label">Disk</span>
              <span className="metric-value">{diskLabel(hw.free_disk_mb)}</span>
              <span>
                <span className="badge">Engine: {hw.engine === "mlx" ? "MLX" : "llama.cpp"}</span>
              </span>
            </div>
          </div>
        )}

        {info?.offline_mode && needsDownload && (
          <div className="notice notice-info row" role="status">
            <div className="grow">
              <strong>Offline mode is on</strong>
              <div className="meta">
                Burrow can&rsquo;t download models while it&rsquo;s on. Downloads come only from
                Hugging Face, and your documents never leave this computer.
              </div>
            </div>
            <button
              type="button"
              className="btn btn-sm"
              disabled={offlineOff.isPending}
              onClick={() => offlineOff.mutate()}
            >
              Turn off offline mode
            </button>
          </div>
        )}

        {showRecommendedStart && recommendedChat && (
          <section className="notice notice-info row" aria-labelledby="recommended-start-title">
            <div className="grow">
              <strong id="recommended-start-title">Start with {recommendedChat.name}</strong>
              <div className="meta">
                Recommended for this computer · {gigabytes(recommendedChat.size_bytes)} download.
                The search and ranking models download with it.
              </div>
            </div>
            <button
              type="button"
              className="btn btn-primary"
              disabled={act.isPending}
              onClick={() =>
                recommendedChat.fit_label === "too_large"
                  ? setConfirming({ model: recommendedChat, action: "download" })
                  : download(recommendedChat)
              }
            >
              Download recommended model
            </button>
          </section>
        )}

        {info && !info.runtime.llama_server && !info.runtime.mlx && (
          <div className="notice" role="status">
            <div>
              <strong>The model server isn&rsquo;t installed</strong>
              <div className="meta">
                Models can download, but they can&rsquo;t run without llama.cpp&rsquo;s model server,
                which Burrow doesn&rsquo;t include yet. Install llama.cpp (on a Mac:{" "}
                <code>brew install llama.cpp</code>), then quit and reopen Burrow.
              </div>
            </div>
          </div>
        )}

        {crashed.map(([role, s]) => {
          const current = s.model_id ? byId.get(s.model_id) : undefined;
          const name = current?.name ?? "The model";
          const lower = role === "chat" ? smaller(current) : undefined;
          return (
            <div key={role} className="notice notice-danger row" role="alert">
              <div className="grow">
                <strong>
                  {s.state === "crashed" ? `${name} stopped unexpectedly` : `${roleName(role)} couldn’t start`}
                </strong>
                <div className="meta">
                  {s.state === "crashed"
                    ? "This computer may be low on memory. Your chats and documents are safe."
                    : s.error}
                </div>
              </div>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => act.mutate(() => api.restartServer(role))}
              >
                Restart model
              </button>
              {lower && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => (lower.status === "ready" ? use(lower) : download(lower))}
                >
                  Use a smaller model
                </button>
              )}
            </div>
          );
        })}

        {problem && (
          <div className="notice notice-danger" role="alert">
            <span className="grow">{problem}</span>
          </div>
        )}

        <section className="stack" style={{ gap: 12 }} aria-labelledby="chat-models">
          <div className="section-title">
            <h2 id="chat-models">Chat models</h2>
            {chat.length > 0 && <span className="meta mono">{chat.length}</span>}
          </div>
          {models.isPending && <p className="meta">Checking this computer&hellip;</p>}
          <div className="model-grid">
            {chat.map((m) => (
              <article key={m.id} className={m.in_use ? "card model-card is-active" : "card model-card"}>
                <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                  <h3 className="grow">{m.name}</h3>
                  {m.in_use && <span className="badge badge-good">In use</span>}
                  {m.id === info?.recommended_chat_model && !m.in_use && (
                    <span className="badge">Recommended</span>
                  )}
                </div>
                <p className="blurb">{m.blurb}</p>
                <div className="model-card-foot">
                  <FitBadge fit={m.fit_label} />
                  <span className="meta mono">{gigabytes(m.size_bytes)}</span>
                  <span className="grow" />
                  <ChatAction
                    model={m}
                    busy={act.isPending}
                    onDownload={() =>
                      m.fit_label === "too_large"
                        ? setConfirming({ model: m, action: "download" })
                        : download(m)
                    }
                    onPause={() => act.mutate(() => api.pauseModel(m.id))}
                    onUse={() =>
                      m.fit_label === "too_large" ? setConfirming({ model: m, action: "use" }) : use(m)
                    }
                    onRemove={() => setRemoving(m)}
                  />
                </div>
                <DownloadState model={m} onRetry={() => act.mutate(() => api.retryDownloads())} />
              </article>
            ))}
          </div>
        </section>

        <section className="stack" style={{ gap: 12 }} aria-labelledby="search-models">
          <div className="section-title">
            <h2 id="search-models">Search and ranking models</h2>
          </div>
          <p className="meta" style={{ margin: 0 }}>
            These models download automatically with your first chat model. Interrupted downloads
            resume where they stopped.
          </p>
          <div className="model-grid">
            {search.map((m) => (
              <article key={m.id} className="card model-card">
                <div className="row" style={{ gap: 8 }}>
                  <h3 className="grow">{m.name}</h3>
                  <SearchState model={m} server={info?.servers[m.role as ServerRole]} />
                </div>
                <p className="blurb">{m.blurb}</p>
                {(m.status === "failed" || m.status === "paused") && (
                  <div className="model-card-foot">
                    <span className="grow" />
                    <button type="button" className="btn btn-sm" onClick={() => download(m)}>
                      {m.status === "failed" ? "Try again" : "Resume"}
                    </button>
                  </div>
                )}
                <DownloadState model={m} onRetry={() => act.mutate(() => api.retryDownloads())} />
              </article>
            ))}
          </div>
        </section>
      </div>

      {confirming && (
        <Modal labelledBy="too-large-title" onClose={() => setConfirming(null)}>
          <h2 id="too-large-title" className="display headline-md">
            {confirming.model.name} is too large for this computer
          </h2>
          <p style={{ margin: 0 }}>
            It needs about {Math.ceil((confirming.model.memory_needed_mb ?? 0) / 1024)} GB of
            memory, and this computer has {Math.round((info?.memory_mb ?? 0) / 1024)} GB. It may
            answer very slowly or stop, and other apps may slow down.
          </p>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setConfirming(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => {
                const { model, action } = confirming;
                setConfirming(null);
                if (action === "download") download(model, true);
                else use(model, true);
              }}
            >
              {confirming.action === "download" ? "Download anyway" : "Use anyway"}
            </button>
          </div>
        </Modal>
      )}

      {notice && (
        <Modal labelledBy="notice-title" onClose={() => setNotice(null)}>
          <h2 id="notice-title" className="display headline-md">
            Download from {notice.notice.destination}?
          </h2>
          <p style={{ margin: 0 }}>
            To download models, Burrow connects to {notice.notice.hosts.join(" and ")}.
          </p>
          <p className="meta" style={{ margin: 0 }}>
            <strong>What it sends:</strong> {notice.notice.sends}
          </p>
          <p className="meta" style={{ margin: 0 }}>
            Burrow won&rsquo;t ask again for downloads. You can stop allowing them in Settings.
          </p>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setNotice(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                const { notice: n, run } = notice;
                setNotice(null);
                act.mutate(async () => {
                  await api.allowNetwork(n.purpose);
                  void qc.invalidateQueries({ queryKey: ["network"] });
                  return run();
                });
              }}
            >
              Allow and download
            </button>
          </div>
        </Modal>
      )}

      {removing && (
        <Modal labelledBy="remove-title" onClose={() => setRemoving(null)}>
          <h2 id="remove-title" className="display headline-md">
            Remove {removing.name}?
          </h2>
          <p style={{ margin: 0 }}>
            This deletes its {gigabytes(removing.size_bytes)} of model files. Your chats and
            documents stay. You can download it again later.
          </p>
          {info?.chat_model_id === removing.id && (
            <p className="notice" style={{ margin: 0 }}>
              This is the model your chats use. Pick another chat model before asking again.
            </p>
          )}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setRemoving(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => {
                const id = removing.id;
                setRemoving(null);
                act.mutate(() => api.removeModel(id));
              }}
            >
              Remove model
            </button>
          </div>
        </Modal>
      )}
    </main>
  );
}

function roleName(role: ServerRole): string {
  return { embedding: "The search model", reranker: "The ranking model", chat: "The chat model" }[
    role
  ];
}

/** How the chosen chat model stands: loaded, starting, or waiting for a question. */
function chatStateLine(info: ModelsInfo | undefined, model: CatalogueModel | undefined): string {
  if (!info || !model) return "Download one below to start asking";
  if (model.status !== "ready") return "Still downloading";
  const state = info.servers.chat.state;
  if (state === "running") return "Loaded in memory and ready";
  if (state === "starting") return "Loading into memory…";
  if (state === "crashed" || state === "failed") return "Stopped. See the note above";
  return "Loads when you ask a question";
}

function ChatAction(props: {
  model: CatalogueModel;
  busy: boolean;
  onDownload: () => void;
  onPause: () => void;
  onUse: () => void;
  onRemove: () => void;
}) {
  const { model: m, busy } = props;
  const label = `${m.name}`;
  if (m.status === "ready" && m.in_use) {
    return (
      <button type="button" className="btn btn-sm" aria-label={`Remove ${label}`} onClick={props.onRemove}>
        Remove
      </button>
    );
  }
  if (m.status === "ready") {
    return (
      <button type="button" className="btn btn-sm btn-primary" aria-label={`Use ${label}`}
        disabled={busy} onClick={props.onUse}>
        Use
      </button>
    );
  }
  if (BUSY.has(m.status)) {
    return (
      <button type="button" className="btn btn-sm" aria-label={`Pause ${label}`} onClick={props.onPause}>
        Pause
      </button>
    );
  }
  if (m.status === "paused") {
    return (
      <button type="button" className="btn btn-sm" aria-label={`Resume ${label}`} disabled={busy}
        onClick={props.onDownload}>
        Resume
      </button>
    );
  }
  if (m.status === "failed") {
    return (
      <button type="button" className="btn btn-sm" aria-label={`Try ${label} again`} disabled={busy}
        onClick={props.onDownload}>
        Try again
      </button>
    );
  }
  return (
    <button type="button" className="btn btn-sm" aria-label={`Download ${label}`} disabled={busy}
      onClick={props.onDownload}>
      {m.fit_label === "too_large" ? "Try anyway…" : "Download"}
    </button>
  );
}

function DownloadState({ model: m, onRetry }: { model: CatalogueModel; onRetry: () => void }) {
  if (m.status === "waiting") {
    return (
      <div className="notice row" role="status">
        <div className="grow">
          <strong>Download paused at {progressLabel(m.downloaded_bytes, m.size_bytes)}</strong>
          <div className="meta">{m.error}</div>
        </div>
        <button type="button" className="btn btn-sm" onClick={onRetry}>
          Retry
        </button>
      </div>
    );
  }
  if (m.status === "paused") {
    return (
      <div className="meta">
        Paused at {progressLabel(m.downloaded_bytes, m.size_bytes)}
        {m.error ? `. ${m.error}` : ""}
      </div>
    );
  }
  if (m.status === "failed") {
    return (
      <div className="meta" role="alert" style={{ color: "var(--danger)" }}>
        {m.error ?? "The download didn’t finish."}
      </div>
    );
  }
  if (m.status === "downloading" || m.status === "queued" || m.status === "verifying") {
    const pct = percent(m.downloaded_bytes, m.size_bytes);
    const text =
      m.status === "queued"
        ? "Waiting to download"
        : m.status === "verifying"
          ? "Checking the download"
          : `Downloading · ${pct}%`;
    return (
      <div className="stack" style={{ gap: 6 }}>
        <div className="progress progress-row" role="progressbar" aria-valuemin={0}
          aria-valuemax={100} aria-valuenow={pct} aria-label={`${m.name} download`}>
          <span style={{ width: `${pct}%` }} />
        </div>
        <span className="meta">{text}</span>
      </div>
    );
  }
  return null;
}

function SearchState({ model: m, server }: { model: CatalogueModel; server?: ServerState }) {
  if (m.status === "ready") {
    if (server?.state === "starting") return <span className="badge">Starting</span>;
    if (server?.state === "running") return <span className="badge badge-good">Running</span>;
    return <span className="badge badge-good">Ready</span>;
  }
  if (m.status === "available") {
    return <span className="meta">Downloads with your first chat model</span>;
  }
  return null;
}
