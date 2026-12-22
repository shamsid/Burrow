import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Answer, SourceList } from "../components/Answer";
import { FirstRun } from "../components/FirstRun";
import { BurrowMark, Icon } from "../components/Icons";
import { NavigationToggle, type ScreenNavigationProps } from "../components/NavigationToggle";
import { SourceViewer } from "../components/SourceViewer";
import { Switch } from "../components/Switch";
import {
  api,
  ApiError,
  type AnswerSources,
  type ChatMessage,
  type ChatNote,
  type ChatScope,
  type Citation,
  type Collection,
  type ModelsInfo,
} from "../lib/api";
import { chatTitle, fromLine, sameScope, scopeLabel } from "../lib/chat";

interface ChatScreenProps extends ScreenNavigationProps {
  /** The open chat, or null for a new one. */
  chatId: string | null;
  onChatId: (id: string | null) => void;
  collections: Collection[];
  fileCount: number;
  hasChatModel: boolean;
  onOpenModels: () => void;
  onOpenLibrary: () => void;
}

const SUGGESTIONS = ["Summarise the payment terms", "When does each contract renew?"];

/** The answer being written: what the stream has said so far. */
interface Live {
  chatId: string;
  /** The chat model answering, by name. */
  model: string | null;
  question: string;
  status: "searching" | "starting_model" | "writing";
  sources: AnswerSources | null;
  text: string;
  error: { code: string; message: string } | null;
}

/** What only the stream knows about an answer, kept for the session. */
interface Extra {
  notes: ChatNote[];
  tooLongFiles: string[];
  passages: number | null;
  files: number | null;
}

/** A change of chat model partway through a chat, shown before the answer that follows it. */
interface ModelSwitch {
  chatId: string;
  /** How many messages the chat had when the model changed. */
  at: number;
  name: string;
}

/** How close to the bottom, in pixels, still counts as reading the newest message. */
const NEAR_BOTTOM = 80;

const NOTE_TEXT: Partial<Record<ChatNote, string>> = {
  whole_document_too_many_files:
    "Whole document works with up to 10 files, so Burrow used the most relevant passages instead.",
  weak_match:
    "No passage matched your question closely, so check this answer against its sources.",
  stopped: "You stopped this answer.",
  cut_off: "The chat model stopped partway through. Ask again for the full answer.",
  search_model_not_running:
    "The search model isn't running, so sources were matched by their words only.",
  reranker_not_running: "The ranking model isn't running, so sources are in search order.",
};

export function ChatScreen({
  chatId,
  onChatId,
  collections,
  fileCount,
  hasChatModel,
  onOpenModels,
  onOpenLibrary,
  navigationOpen,
  onOpenNavigation,
}: ChatScreenProps) {
  const qc = useQueryClient();
  const [question, setQuestion] = useState("");
  const [draftScope, setDraftScope] = useState<ChatScope>({ type: "all" });
  const [draftWhole, setDraftWhole] = useState(false);
  const [live, setLive] = useState<Live | null>(null);
  const [extras, setExtras] = useState<Record<string, Extra>>({});
  const [viewer, setViewer] = useState<{ citations: Citation[]; index: number } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [switches, setSwitches] = useState<ModelSwitch[]>([]);
  const [modelProblem, setModelProblem] = useState<{ message: string; confirmId?: string } | null>(
    null,
  );
  const [switching, setSwitching] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  /** Whether the conversation follows new words: true until the reader scrolls up. */
  const follow = useRef(true);
  const [atBottom, setAtBottom] = useState(true);

  const modelsQ = useQuery({
    queryKey: ["models"],
    queryFn: api.models,
    // Watch a chat model that is starting, so the header says when it's ready.
    refetchInterval: (q) => (q.state.data?.servers?.chat?.state === "starting" ? 1500 : false),
  });
  const modelName = useCallback(
    (id: string | null) =>
      id ? (modelsQ.data?.models.find((m) => m.id === id)?.name ?? id) : null,
    [modelsQ.data],
  );

  const chatQ = useQuery({
    queryKey: ["chat", chatId],
    queryFn: () => api.chat(chatId as string),
    enabled: chatId !== null,
  });
  const chat = chatId ? chatQ.data : undefined;
  // The engine picks a chat model itself when the first one finishes downloading,
  // so the models list can know before the app's settings do.
  const canAsk = hasChatModel || Boolean(modelsQ.data?.chat_model_id);
  const setupNeeded = fileCount === 0 || !canAsk;
  const scope = chat?.scope ?? draftScope;
  const whole = chat?.whole_document ?? draftWhole;
  const shownLive = live && live.chatId === chatId ? live : null;
  const answering = shownLive !== null && shownLive.error === null;
  const messageCount = chat?.messages.length ?? 0;

  // Keep the newest words in view while they arrive, unless the reader scrolled up to read.
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (el && follow.current) el.scrollTop = el.scrollHeight;
  }, [chatId, messageCount, shownLive?.text, shownLive?.status, shownLive?.sources, shownLive?.error, switches]);

  useEffect(() => {
    follow.current = true;
    setAtBottom(true);
    setModelProblem(null);
  }, [chatId]);

  function onScroll() {
    const el = scrollRef.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight <= NEAR_BOTTOM;
    follow.current = near;
    setAtBottom(near);
  }

  function toLatest() {
    const el = scrollRef.current;
    follow.current = true;
    setAtBottom(true);
    if (el) el.scrollTop = el.scrollHeight;
  }

  const refresh = useCallback(
    async (id: string) => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["chat", id] }),
        qc.invalidateQueries({ queryKey: ["chats"] }),
      ]);
    },
    [qc],
  );

  async function send(text: string) {
    const q = text.trim();
    if (!q || answering) return;
    setProblem(null);
    let id = chatId;
    try {
      if (!id) {
        const created = await api.createChat(draftScope, draftWhole);
        id = created.id;
        qc.setQueryData(["chat", id], created);
        onChatId(id);
      }
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "The chat couldn't start. Try again.");
      return;
    }
    const chatKey = id;
    setQuestion("");
    setViewer(null);
    follow.current = true;
    setAtBottom(true);
    setLive({
      chatId: chatKey,
      model: modelName(modelsQ.data?.chat_model_id ?? null),
      question: q,
      status: "searching",
      sources: null,
      text: "",
      error: null,
    });
    let sources: AnswerSources | null = null;
    let stopped = false;
    try {
      await api.ask(chatKey, q, (event) => {
        if (event.type === "status") {
          setLive((l) => l && { ...l, status: event.state });
        } else if (event.type === "sources") {
          const { type: _type, ...rest } = event;
          sources = rest;
          setLive((l) => l && { ...l, sources: rest });
        } else if (event.type === "token") {
          setLive((l) => l && { ...l, status: "writing", text: l.text + event.text });
        } else if (event.type === "done") {
          const m = event.message;
          const s = sources as AnswerSources | null;
          setExtras((x) => ({
            ...x,
            [m.id]: {
              notes: m.notes ?? [],
              tooLongFiles: m.too_long_files ?? [],
              passages: s ? s.passages : null,
              files: s ? s.files : null,
            },
          }));
        } else if (event.type === "error") {
          if (event.code === "stopped") stopped = true;
          else setLive((l) => l && { ...l, error: { code: event.code, message: event.message } });
        }
      });
    } catch (e) {
      const message =
        e instanceof ApiError ? e.message : "Burrow stopped answering before the answer finished.";
      setLive((l) => l && { ...l, error: { code: "request_failed", message } });
      return;
    }
    await refresh(chatKey);
    setLive((l) => (l && (l.error === null || stopped) ? null : l));
  }

  async function changeScope(next: ChatScope) {
    if (!chatId) return setDraftScope(next);
    const updated = await api.updateChat(chatId, { scope: next });
    qc.setQueryData(["chat", chatId], updated);
    qc.invalidateQueries({ queryKey: ["chats"] });
  }

  async function changeWhole(next: boolean) {
    if (!chatId) return setDraftWhole(next);
    const updated = await api.updateChat(chatId, { whole_document: next });
    qc.setQueryData(["chat", chatId], updated);
  }

  /** Choose another chat model. The chat keeps its messages; the next answer uses the new model. */
  async function switchModel(id: string, confirmTooLarge = false) {
    setModelProblem(null);
    setSwitching(true);
    try {
      await api.useModel(id, confirmTooLarge);
    } catch (e) {
      if (e instanceof ApiError && e.code === "too_large")
        setModelProblem({ message: e.message, confirmId: id });
      else
        setModelProblem({
          message: e instanceof ApiError ? e.message : "The chat model couldn't be changed. Try again.",
        });
      return;
    } finally {
      setSwitching(false);
    }
    // Start the new model now, so it's ready by the time the next question is asked.
    void api.restartServer("chat").catch(() => {});
    if (chatId && messageCount > 0) {
      const name = modelName(id) ?? id;
      setSwitches((all) => [...all, { chatId, at: messageCount, name }]);
    }
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["models"] }),
      qc.invalidateQueries({ queryKey: ["settings"] }),
    ]);
  }

  async function searchAll(q: string) {
    await changeScope({ type: "all" });
    await send(q);
  }

  async function remove() {
    if (!chatId) return;
    await api.deleteChat(chatId);
    setConfirmDelete(false);
    setViewer(null);
    qc.invalidateQueries({ queryKey: ["chats"] });
    onChatId(null);
  }

  const openSource = (citations: Citation[]) => (c: Citation) =>
    setViewer({ citations, index: citations.findIndex((x) => x.number === c.number) });
  const openPassageId = viewer ? viewer.citations[viewer.index].passage_id : null;

  const composer = (
    <Composer
      question={question}
      onQuestion={setQuestion}
      onSend={() => send(question)}
      onStop={() => chatId && api.stopChat(chatId)}
      answering={answering}
      canAsk={canAsk}
      scope={scope}
      whole={whole}
      collections={collections}
      onScope={changeScope}
      onWhole={changeWhole}
    />
  );

  const empty = !chatId || (chat && chat.messages.length === 0 && !shownLive);
  const chatSwitches = switches.filter((w) => w.chatId === chatId);
  const switchBefore = (index: number) =>
    chatSwitches.filter((w) => w.at === index).map((w, i) => <SwitchNote key={`${index}-${i}`} name={w.name} />);

  return (
    <div className="chat-layout">
      <main className="main chat-main">
        <header className="page-header chat-header">
          <NavigationToggle navigationOpen={navigationOpen} onOpenNavigation={onOpenNavigation} />
          <div className="chat-header-lead">
            <ModelPicker
              info={modelsQ.data}
              disabled={answering || switching}
              onPick={(id) => switchModel(id)}
              onOpenModels={onOpenModels}
            />
            <h1 className="display">{chatId && chat ? chatTitle(chat) : "New chat"}</h1>
          </div>
          {chatId && chat && (
            <div className="chat-header-actions">
              <span className="header-chip">
                <Icon name="folderOpen" size={16} />
                Scope: {scopeLabel(chat.scope, collections)}
              </span>
              {confirmDelete ? (
                <span className="row" style={{ gap: 6 }}>
                  <span className="meta">Delete this chat?</span>
                  <button type="button" className="btn btn-sm btn-danger" onClick={remove}>
                    Delete
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => setConfirmDelete(false)}>
                    Cancel
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  className="btn btn-sm btn-danger-quiet header-delete"
                  onClick={() => setConfirmDelete(true)}
                >
                  <Icon name="delete" size={16} />
                  Delete
                </button>
              )}
            </div>
          )}
        </header>
        {modelProblem && (
          <div className="notice notice-danger chat-banner" role="alert">
            <span className="grow">{modelProblem.message}</span>
            {modelProblem.confirmId && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => switchModel(modelProblem.confirmId as string, true)}
              >
                Use it anyway
              </button>
            )}
            <button type="button" className="btn btn-sm btn-quiet" onClick={() => setModelProblem(null)}>
              Dismiss
            </button>
          </div>
        )}

        <div className="chat-scroll" ref={scrollRef} onScroll={onScroll} data-testid="conversation">
          {empty ? (
            setupNeeded ? (
              <div className="chat-column chat-welcome">
                <FirstRun
                  models={modelsQ.data}
                  checking={modelsQ.isPending}
                  checkFailed={modelsQ.isError}
                  modelReady={canAsk}
                  fileCount={fileCount}
                  onRetryCheck={() => void modelsQ.refetch()}
                  onOpenModels={onOpenModels}
                  onOpenLibrary={onOpenLibrary}
                />
              </div>
            ) : (
              <div className="chat-column stack chat-welcome">
                {/* The thread's h1 lives in the header; the welcome line is display text, not a second heading */}
                <p className="display display-lg" style={{ textAlign: "center", margin: 0 }}>
                  What would you like to know?
                </p>
                <p className="meta" style={{ textAlign: "center", margin: 0 }}>
                  Searching {scope.type === "all" ? "all files" : scopeLabel(scope, collections)}
                  {scope.type === "all" && ` · ${fileCount} ${fileCount === 1 ? "file" : "files"}`}
                </p>
                <div className="row" style={{ justifyContent: "center", flexWrap: "wrap" }}>
                  {SUGGESTIONS.map((s) => (
                    <button key={s} type="button" className="chip" onClick={() => setQuestion(s)}>
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            )
          ) : (
            <div className="chat-column stack conversation">
              {chatId && chatQ.isPending && (
                <p className="meta" role="status">
                  Opening chat…
                </p>
              )}
              {chatQ.error && (
                <div className="notice notice-danger" role="alert">
                  <span className="grow">This chat couldn't be opened. It may have been deleted.</span>
                  <button type="button" className="btn btn-sm" onClick={() => void chatQ.refetch()}>
                    Try again
                  </button>
                </div>
              )}
              {chat?.messages.map((m, i) => (
                <Fragment key={m.id}>
                  {switchBefore(i)}
                  {m.role === "user" ? (
                    <Question text={m.content} />
                  ) : (
                    <AnswerBlock
                      message={m}
                      modelName={modelName(m.model_id)}
                      extra={extras[m.id]}
                      question={previousQuestion(chat.messages, i)}
                      scopeIsAll={chat.scope.type === "all"}
                      busy={answering}
                      openPassageId={openPassageId}
                      onOpenSource={openSource(m.citations)}
                      onAskAgain={send}
                      onSearchAll={searchAll}
                    />
                  )}
                </Fragment>
              ))}
              {switchBefore(messageCount)}
              {shownLive && (
                <LiveAnswer
                  live={shownLive}
                  onOpenModels={onOpenModels}
                  onRetry={() => send(shownLive.question)}
                />
              )}
            </div>
          )}
        </div>

        <div className="chat-dock">
          <div className="chat-column stack" style={{ gap: 8 }}>
            {!atBottom && !empty && (
              <button type="button" className="btn btn-sm to-latest" onClick={toLatest}>
                Jump to latest
              </button>
            )}
            {problem && (
              <div className="notice notice-danger" role="alert">
                {problem}
              </div>
            )}
            {composer}
          </div>
        </div>
      </main>

      {viewer && (
        <SourceViewer
          citations={viewer.citations}
          index={viewer.index}
          onIndex={(index) => setViewer({ ...viewer, index })}
          onClose={() => setViewer(null)}
          onShowInLibrary={onOpenLibrary}
        />
      )}
    </div>
  );
}

function SwitchNote({ name }: { name: string }) {
  return (
    <div className="chat-divider" role="note">
      <span>Switched to {name}. New answers use this model.</span>
    </div>
  );
}

interface ModelPickerProps {
  info: ModelsInfo | undefined;
  disabled: boolean;
  onPick: (id: string) => void;
  onOpenModels: () => void;
}

/** The chat model's name in a pill; it opens a list of the models that are ready, to change it. */
function ModelPicker({ info, disabled, onPick, onOpenModels }: ModelPickerProps) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const listId = useId();

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (wrap.current && !wrap.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    // Put the keyboard on the chosen model, or the first one.
    const items = wrap.current?.querySelectorAll<HTMLElement>("[role=option]");
    const chosen = wrap.current?.querySelector<HTMLElement>("[aria-selected=true]");
    (chosen ?? items?.[0])?.focus();
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  if (!info) return null;
  // A half-answered models response must not take the whole chat screen down.
  const all = info.models ?? [];
  const ready = all.filter((m) => m.role === "chat" && m.status === "ready");
  const current = all.find((m) => m.id === info.chat_model_id);
  if (!current && ready.length === 0) {
    return (
      <button type="button" className="model-pill" onClick={onOpenModels}>
        <Icon name="memory" size={16} className="model-pill-icon" />
        Choose a chat model
      </button>
    );
  }
  const options = current && !ready.some((m) => m.id === current.id) ? [current, ...ready] : ready;
  const server = info.servers?.chat;
  const state =
    server?.state === "starting"
      ? "Starting…"
      : server?.state === "crashed" || server?.state === "failed"
        ? "Couldn't start"
        : null;

  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  const choose = (id: string) => {
    close();
    if (id !== current?.id) onPick(id);
  };
  const onListKey = (e: React.KeyboardEvent) => {
    const items = Array.from(wrap.current?.querySelectorAll<HTMLElement>("[role=option]") ?? []);
    const at = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape" || e.key === "Tab") {
      e.preventDefault();
      close();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      items[(at + step + items.length) % items.length]?.focus();
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      items[e.key === "Home" ? 0 : items.length - 1]?.focus();
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      (document.activeElement as HTMLElement | null)?.click();
    }
  };

  return (
    <div className="model-picker" ref={wrap}>
      <button
        ref={button}
        type="button"
        className="model-pill"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={`Chat model: ${current?.name ?? "none chosen"}`}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" && !open) {
            e.preventDefault();
            setOpen(true);
          }
        }}
      >
        <Icon name="memory" size={16} className="model-pill-icon" />
        <span className="model-pill-name">{current?.name ?? "Choose a chat model"}</span>
        <Icon name="expandMore" size={16} className="model-pill-caret" />
      </button>
      {state && <span className="meta">{state}</span>}
      {open && (
        <ul id={listId} role="listbox" aria-label="Chat models" className="model-menu" onKeyDown={onListKey}>
          {options.map((m) => {
            const selected = m.id === current?.id;
            return (
              <li
                key={m.id}
                role="option"
                aria-selected={selected}
                tabIndex={-1}
                className="model-option"
                onClick={() => choose(m.id)}
              >
                <span>{m.name}</span>
                {selected && <Icon name="check" size={16} />}
              </li>
            );
          })}
          <li
            role="option"
            aria-selected={false}
            tabIndex={-1}
            className="model-option model-option-more"
            onClick={() => {
              close();
              onOpenModels();
            }}
          >
            <span>Get more models…</span>
          </li>
        </ul>
      )}
    </div>
  );
}

/** Who is answering: Burrow, and the chat model doing the work. */
function AssistantHead({ model, detail }: { model: string | null; detail?: string | null }) {
  return (
    <div className="assistant-head">
      <span className="avatar" aria-hidden="true">
        <BurrowMark size={16} />
      </span>
      <span className="assistant-name">Burrow</span>
      {model && <span className="meta mono answer-model">· {model}</span>}
      {detail && <span className="meta answer-meta">· {detail}</span>}
    </div>
  );
}

function previousQuestion(messages: ChatMessage[], index: number): string | null {
  for (let i = index - 1; i >= 0; i--) if (messages[i].role === "user") return messages[i].content;
  return null;
}

function Question({ text }: { text: string }) {
  return <div className="question-bubble">{text}</div>;
}

interface AnswerBlockProps {
  message: ChatMessage;
  modelName: string | null;
  extra: Extra | undefined;
  question: string | null;
  scopeIsAll: boolean;
  busy: boolean;
  openPassageId: string | null;
  onOpenSource: (c: Citation) => void;
  onAskAgain: (question: string) => void;
  onSearchAll: (question: string) => void;
}

function AnswerBlock(props: AnswerBlockProps) {
  const { message: m, extra, question, busy, openPassageId, onOpenSource } = props;
  const [copied, setCopied] = useState(false);

  if (m.not_found) {
    return (
      <article className="answer-block">
        <AssistantHead model={props.modelName} />
        <h2 className="answer-title">Answer not found</h2>
        <p style={{ margin: 0 }}>{m.content}</p>
        <Notices dropped={m.passages_dropped} kept={extra?.passages ?? null} extra={extra} />
        <SourceList
          label="Possibly related"
          citations={m.citations}
          openPassageId={openPassageId}
          onOpenSource={onOpenSource}
        />
        <div className="answer-actions">
          <button
            type="button"
            className="btn btn-sm btn-quiet"
            onClick={async () => {
              await navigator.clipboard?.writeText(m.content);
              setCopied(true);
              window.setTimeout(() => setCopied(false), 1800);
            }}
          >
            <Icon name="contentCopy" size={16} />
            {copied ? "Copied" : "Copy answer"}
          </button>
        </div>
        {!props.scopeIsAll && question && (
          <div>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy}
              onClick={() => props.onSearchAll(question)}
            >
              Search all files instead
            </button>
          </div>
        )}
      </article>
    );
  }

  const files = extra?.files ?? new Set(m.citations.map((c) => c.file_id)).size;
  const passages = extra?.passages ?? m.citations.length;
  const from = passages > 0 ? fromLine(passages, Math.max(files, 1)) : null;
  return (
    <article className="answer-block">
      <AssistantHead model={props.modelName} detail={m.citations.length === 0 ? from : null} />
      <Answer
        content={m.content}
        citations={m.citations}
        openPassageId={openPassageId}
        onOpenSource={onOpenSource}
      />
      <Notices dropped={m.passages_dropped} kept={extra?.passages ?? null} extra={extra} />
      <SourceList
        citations={m.citations}
        note={from}
        openPassageId={openPassageId}
        onOpenSource={onOpenSource}
      />
      <div className="answer-actions">
        <button
          type="button"
          className="btn btn-sm btn-quiet"
          onClick={async () => {
            await navigator.clipboard?.writeText(m.content);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1800);
          }}
        >
          <Icon name="contentCopy" size={16} />
          {copied ? "Copied" : "Copy answer"}
        </button>
        {question && (
          <button
            type="button"
            className="btn btn-sm btn-quiet"
            disabled={busy}
            onClick={() => props.onAskAgain(question)}
          >
            <Icon name="refresh" size={16} />
            Ask again
          </button>
        )}
      </div>
    </article>
  );
}

function Notices({ dropped, kept, extra }: { dropped: number; kept: number | null; extra?: Extra }) {
  const lines: string[] = [];
  if (extra?.tooLongFiles.length) {
    const names = extra.tooLongFiles.join(", ");
    const verb = extra.tooLongFiles.length === 1 ? "is" : "are";
    lines.push(`${names} ${verb} too long to send whole. Burrow used the most relevant passages instead.`);
  }
  if (dropped > 0) {
    const count = kept !== null ? `${dropped} of ${kept + dropped}` : `${dropped}`;
    const were = dropped === 1 && kept === null ? "passage was" : "passages were";
    lines.push(
      `${count} ${were} left out. ` +
        "They didn't fit the model. Narrow the scope, or pick a model that reads more at once.",
    );
  }
  for (const note of extra?.notes ?? []) {
    const text = NOTE_TEXT[note];
    if (text) lines.push(text);
  }
  if (lines.length === 0) return null;
  return (
    <div className="stack" style={{ gap: 8 }}>
      {lines.map((line) => (
        <div key={line} className="notice notice-info">
          {line}
        </div>
      ))}
    </div>
  );
}

interface LiveAnswerProps {
  live: Live;
  onOpenModels: () => void;
  onRetry: () => void;
}

function LiveAnswer({ live, onOpenModels, onRetry }: LiveAnswerProps) {
  const status =
    live.status === "searching"
      ? "Searching your documents…"
      : live.status === "starting_model"
        ? "Starting the chat model…"
        : null;
  const from = live.sources
    ? live.sources.mode === "whole_document"
      ? `Reading ${live.sources.files} ${live.sources.files === 1 ? "file" : "files"} whole`
      : fromLine(live.sources.passages, live.sources.files)
    : null;
  const streaming = !live.error && live.text !== "";
  return (
    <div className="chat-turn">
      <Question text={live.question} />
      <article
        className={streaming ? "answer-block streaming" : "answer-block"}
        aria-live="polite"
        aria-busy={!live.error}
      >
        <AssistantHead model={live.model} detail={from} />
        {live.error ? (
          <div className="notice notice-danger" role="alert">
            <span className="grow">{live.error.message}</span>
            {live.error.code === "chat_model_not_running" ? (
              <button type="button" className="btn btn-sm" onClick={onOpenModels}>
                Open Models
              </button>
            ) : (
              <button type="button" className="btn btn-sm" onClick={onRetry}>
                Try again
              </button>
            )}
          </div>
        ) : live.text ? (
          <Answer content={live.text} citations={[]} openPassageId={null} onOpenSource={() => {}} />
        ) : (
          <p className="meta typing" role="status" style={{ margin: 0 }}>
            <span className="typing-dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            {status ?? "Writing…"}
          </p>
        )}
      </article>
    </div>
  );
}

interface ComposerProps {
  question: string;
  onQuestion: (q: string) => void;
  onSend: () => void;
  onStop: () => void;
  answering: boolean;
  canAsk: boolean;
  scope: ChatScope;
  whole: boolean;
  collections: Collection[];
  onScope: (scope: ChatScope) => void;
  onWhole: (whole: boolean) => void;
}

/** The tallest the question box grows before it scrolls, in pixels. */
const COMPOSER_MAX = 200;

function Composer(p: ComposerProps) {
  const box = useRef<HTMLTextAreaElement>(null);
  const [optionsOpen, setOptionsOpen] = useState(false);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, COMPOSER_MAX)}px`;
  }, [p.question]);

  const options: { value: string; label: string; scope: ChatScope }[] = [
    { value: "all", label: "All files", scope: { type: "all" } },
    ...p.collections.map((c) => ({
      value: `c:${c.id}`,
      label: c.name,
      scope: { type: "collection", id: c.id } as ChatScope,
    })),
  ];
  if (!options.some((o) => sameScope(o.scope, p.scope)))
    options.push({ value: "current", label: scopeLabel(p.scope, p.collections), scope: p.scope });
  const current = options.find((o) => sameScope(o.scope, p.scope))?.value ?? "all";

  return (
    <form
      className={optionsOpen ? "composer composer-full options-open" : "composer composer-full"}
      onSubmit={(e) => {
        e.preventDefault();
        if (!p.answering) p.onSend();
      }}
    >
      <label htmlFor="question" className="sr-only">
        Your question
      </label>
      <textarea
        id="question"
        ref={box}
        rows={2}
        placeholder="Ask about your documents…"
        value={p.question}
        onChange={(e) => p.onQuestion(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            if (!p.answering && p.canAsk && p.question.trim()) p.onSend();
          }
        }}
      />
      <div className="composer-bar">
        <button
          type="button"
          className="btn btn-sm btn-quiet composer-options-toggle"
          aria-expanded={optionsOpen}
          aria-controls="composer-options"
          onClick={() => setOptionsOpen((open) => !open)}
        >
          Options
          <Icon name={optionsOpen ? "expandLess" : "expandMore"} size={16} />
        </button>
        <div className="composer-options" id="composer-options">
        <label className="row composer-option">
          <span className="composer-option-text">Scope</span>
          <select
            className="select"
            value={current}
            disabled={p.answering}
            onChange={(e) => {
              const picked = options.find((o) => o.value === e.target.value);
              if (picked) p.onScope(picked.scope);
            }}
          >
            {options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <span className="row composer-option">
          <Switch checked={p.whole} label="Whole document" disabled={p.answering} onChange={p.onWhole} />
          <span className="composer-option-text" aria-hidden="true" onClick={() => !p.answering && p.onWhole(!p.whole)}>
            Whole document
          </span>
        </span>
        </div>
        <div className="composer-actions">
          {p.answering ? (
            <button type="button" className="btn composer-send" onClick={p.onStop}>
              <Icon name="stop" size={16} />
              Stop
            </button>
          ) : (
            <button
              type="submit"
              className="btn btn-primary composer-send"
              disabled={!p.canAsk || !p.question.trim()}
            >
              Ask
              <Icon name="arrowUpward" size={16} />
            </button>
          )}
        </div>
      </div>
    </form>
  );
}
