import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { FolderIcon, PlusIcon } from "../components/Icons";
import { Modal } from "../components/Modal";
import { NavigationToggle, type ScreenNavigationProps } from "../components/NavigationToggle";
import { SearchPanel } from "../components/SearchPanel";
import {
    api,
    ApiError,
    type Collection,
    type DeletePreview,
    type ImportCounts,
    type ImportStatus,
    type LibraryFile,
} from "../lib/api";
import { canPickFiles, listenForDrops, pickFiles, pickFolder, type DropState } from "../lib/files";
import { addedDate, FILE_STATUS, fileSize, importSummary } from "../lib/format";

interface LibraryScreenProps extends ScreenNavigationProps {
  collections: Collection[];
  loading: boolean;
}

/** The collection filter's value for "every file". */
const ALL = "";

export function LibraryScreen({
  collections,
  loading,
  navigationOpen,
  onOpenNavigation,
}: LibraryScreenProps) {
  const qc = useQueryClient();
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const [toDelete, setToDelete] = useState<Collection | null>(null);
  const [selected, setSelected] = useState<string>(ALL);
  const [drop, setDrop] = useState<DropState>("idle");
  const [summary, setSummary] = useState<string | null>(null);
  const [typingPath, setTypingPath] = useState(false);
  const [pickError, setPickError] = useState<string | null>(null);
  const [fileToRemove, setFileToRemove] = useState<LibraryFile | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const onError = (err: Error) => setProblem(err.message || "That didn’t work. Try again.");
  const selectedRef = useRef(selected);
  selectedRef.current = selected;

  // Poll every second while files are being indexed, every five otherwise.
  const status = useQuery({
    queryKey: ["imports"],
    queryFn: api.importStatus,
    refetchInterval: (q) => (q.state.data?.active && !q.state.data.paused ? 1000 : 5000),
  });
  const active = status.data?.active ?? false;

  const files = useQuery({
    queryKey: ["files", selected],
    queryFn: () => api.files(selected || null),
    refetchInterval: active ? 1500 : false,
  });

  const refreshAll = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["imports"] }),
      qc.invalidateQueries({ queryKey: ["files"] }),
      qc.invalidateQueries({ queryKey: ["collections"] }),
    ]);
  };

  // When a batch finishes, refresh the file list and the counts by each collection.
  const wasActive = useRef(active);
  useEffect(() => {
    if (wasActive.current && !active) {
      void qc.invalidateQueries({ queryKey: ["collections"] });
      void qc.invalidateQueries({ queryKey: ["files"] });
    }
    wasActive.current = active;
  }, [active, qc]);

  const add = useMutation({
    mutationFn: (paths: string[]) => api.importPaths(paths, selectedRef.current || null),
    onMutate: () => setProblem(null),
    onSuccess: async (counts: ImportCounts) => {
      setSummary(importSummary(counts));
      setTypingPath(false);
      await refreshAll();
    },
  });

  // Files dropped anywhere on the window go into the collection in view.
  const addRef = useRef(add.mutate);
  addRef.current = add.mutate;
  useEffect(() => {
    let stop: (() => void) | undefined;
    let cancelled = false;
    void listenForDrops(setDrop, (paths) => addRef.current(paths)).then((unlisten) => {
      if (cancelled) unlisten();
      else stop = unlisten;
    });
    return () => {
      cancelled = true;
      stop?.();
    };
  }, []);

  const choose = async (kind: "files" | "folder") => {
    setPickError(null);
    if (!canPickFiles()) {
      setTypingPath(true);
      return;
    }
    try {
      const paths = kind === "files" ? await pickFiles() : await pickFolder();
      if (paths.length) add.mutate(paths);
    } catch (err) {
      // Without this, a picker that fails to open looks like a button that does nothing.
      setPickError(err instanceof Error ? err.message : String(err));
    }
  };

  const pause = useMutation({
    mutationFn: (paused: boolean) => (paused ? api.resumeImports() : api.pauseImports()),
    onSuccess: (data: ImportStatus) => qc.setQueryData(["imports"], data),
  });

  const retry = useMutation({ mutationFn: api.retryFile, onSuccess: refreshAll, onError });
  const removeFile = useMutation({
    mutationFn: api.removeFile,
    onSuccess: async () => {
      setFileToRemove(null);
      await refreshAll();
    },
  });

  const create = useMutation({
    mutationFn: (n: string) => api.createCollection(n),
    onSuccess: async (created: Collection) => {
      setName("");
      setNaming(false);
      setSelected(created.id);
      await qc.invalidateQueries({ queryKey: ["collections"] });
    },
    onError,
  });

  // M1-20: the dialog says how many files and chats go with the collection.
  const preview = useQuery({
    queryKey: ["delete-preview", toDelete?.id],
    queryFn: () => api.deletePreview(toDelete!.id),
    enabled: toDelete !== null,
    staleTime: 0,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.deleteCollection(id),
    onSuccess: async () => {
      if (toDelete?.id === selected) setSelected(ALL);
      setToDelete(null);
      await Promise.all([
        refreshAll(),
        qc.invalidateQueries({ queryKey: ["chats"] }),
        qc.invalidateQueries({ queryKey: ["chat-search"] }),
      ]);
    },
    onError,
  });

  const fileList = files.data?.files ?? [];
  const totalFiles = files.data?.total ?? 0;
  const inView = collections.find((c) => c.id === selected);
  const target = inView ? inView.name : "your library";
  const libraryEmpty = !loading && files.isSuccess && totalFiles === 0 && selected === ALL;
  const showProgress = status.data && (status.data.active || status.data.paused);
  const ready = fileList.filter((f) => f.status === "ready").length;
  const failed = fileList.filter((f) => f.status === "failed").length;
  const pages = fileList.reduce((sum, f) => sum + (f.page_count ?? 0), 0);
  const scanned = fileList.filter((f) => f.needs_ocr).length;
  const bytes = fileList.reduce((sum, f) => sum + (f.size_bytes ?? 0), 0);

  return (
    <main className="main">
      <header className="page-header">
        <NavigationToggle navigationOpen={navigationOpen} onOpenNavigation={onOpenNavigation} />
        <h1>Library</h1>
      </header>

      <div className="page-body stack" style={{ gap: 24 }}>
        {problem && (
          <div className="notice notice-danger" role="alert">
            <span className="grow">{problem}</span>
            <button type="button" className="btn btn-sm btn-quiet" onClick={() => setProblem(null)}>
              Dismiss
            </button>
          </div>
        )}
        <div className="page-toolbar">
          <div>
            <h2>Your documents</h2>
            <p>Burrow makes these files searchable on this computer, so you can ask about them in any chat.</p>
          </div>
          {!libraryEmpty && (
            <div className="actions">
              <button type="button" className="btn" onClick={() => setNaming(true)}>
                New collection
              </button>
              <button type="button" className="btn" onClick={() => void choose("folder")}>
                <FolderIcon />
                Add folder
              </button>
              <button type="button" className="btn btn-primary" onClick={() => void choose("files")}>
                <PlusIcon />
                Add files
              </button>
            </div>
          )}
        </div>

        {!libraryEmpty && files.isSuccess && (
          <div className="metric-grid" role="group" aria-label="Library summary">
            <div className="card metric">
              <span className="label">Indexed files</span>
              <span className="metric-value">{ready}</span>
              <span className="meta">
                {totalFiles} in {inView ? inView.name : "your library"}
                {failed > 0 ? ` · ${failed} need attention` : ""}
              </span>
            </div>
            <div className="card metric">
              <span className="label">Searchable pages</span>
              <span className="metric-value">{pages}</span>
              <span className="meta">
                {scanned > 0 ? `${scanned} ${scanned === 1 ? "file" : "files"} read from scans` : "All read as text"}
              </span>
            </div>
            <div className="card metric">
              <span className="label">Local storage</span>
              <span className="metric-value">{fileSize(bytes) || "0 B"}</span>
              <span className="meta">The files stay where they are on this computer</span>
            </div>
          </div>
        )}

        {naming && (
          <form
            className="card row"
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim()) create.mutate(name.trim());
            }}
          >
            <label htmlFor="collection-name" className="label">
              Name
            </label>
            <input
              id="collection-name"
              className="input grow"
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="For example, Lease agreements"
            />
            <button type="submit" className="btn btn-primary" disabled={!name.trim() || create.isPending}>
              Create
            </button>
            <button type="button" className="btn" onClick={() => setNaming(false)}>
              Cancel
            </button>
          </form>
        )}
        {create.error && (
          <div className="notice notice-danger" role="alert">
            {create.error instanceof ApiError ? create.error.message : "Couldn't create the collection."}
          </div>
        )}

        {pickError && (
          <div className="notice notice-danger" role="alert">
            The file picker didn&rsquo;t open: {pickError}. You can drop files on this window instead.
          </div>
        )}

        {typingPath && (
          <PathForm
            target={target}
            busy={add.isPending}
            onSubmit={(paths) => add.mutate(paths)}
            onCancel={() => setTypingPath(false)}
          />
        )}

        {add.error && (
          <div className="notice notice-danger" role="alert">
            {add.error instanceof ApiError ? add.error.message : "Couldn't add those files."}
          </div>
        )}
        {summary && !add.error && (
          <div className="notice notice-info row" role="status">
            <span className="grow">{summary}</span>
            <button type="button" className="btn btn-sm" onClick={() => setSummary(null)}>
              Dismiss
            </button>
          </div>
        )}

        {showProgress && (
          <ImportProgress
            status={status.data!}
            busy={pause.isPending}
            onToggle={() => pause.mutate(status.data!.paused)}
          />
        )}

        {libraryEmpty ? (
          <div className={`empty drop-zone library-empty${drop === "over" ? " is-over" : ""}`}>
            <span className="empty-icon">
              <FolderIcon size={32} />
            </span>
            <h2>Add your first documents</h2>
            <p className="library-empty-copy">
              Choose files or a folder, or drop them here. They stay on this computer.
            </p>
            <div className="row" style={{ justifyContent: "center", flexWrap: "wrap" }}>
              <button type="button" className="btn" onClick={() => void choose("folder")}>
                <FolderIcon />
                Add folder
              </button>
              <button type="button" className="btn btn-primary" onClick={() => void choose("files")}>
                <PlusIcon />
                Add files
              </button>
            </div>
            <p className="meta library-empty-copy" style={{ margin: 0 }}>
              PDF, Word, Markdown and TXT. Scanned pages can also be made searchable. Next, ask a
              question in Chats and open the cited pages in your answer.
            </p>
          </div>
        ) : (
          drop === "over" && (
            <div className="drop-zone drop-strip is-over" role="status">
              Drop to add to {target}
            </div>
          )
        )}

        {collections.length > 0 && (
          <div className="filter-bar" role="group" aria-label="Collections">
            <CollectionChip label="All files" selected={selected === ALL} onSelect={() => setSelected(ALL)} />
            {collections.map((c) => (
              <CollectionChip
                key={c.id}
                label={c.name}
                count={c.file_count}
                selected={selected === c.id}
                onSelect={() => setSelected(c.id)}
              />
            ))}
            <span className="grow" />
            {inView && (
              <button type="button" className="btn btn-sm btn-danger-quiet" onClick={() => setToDelete(inView)}>
                Delete {inView.name}…
              </button>
            )}
          </div>
        )}

        {!libraryEmpty && files.isSuccess && totalFiles > 0 && (
          <SearchPanel key={selected} collectionId={selected || null} target={target} />
        )}

        {!libraryEmpty && files.isSuccess && (
          <section className="stack" style={{ gap: 12 }} aria-labelledby="files-heading">
            <div className="section-title">
              <h2 id="files-heading">{inView ? inView.name : "All files"}</h2>
              <span className="meta mono">{totalFiles}</span>
            </div>
            {fileList.length === 0 ? (
              <p className="meta" style={{ margin: 0 }}>
                No files here yet. Files you add now go into {target}.
              </p>
            ) : (
              <div className="card table-card">
                <FileTable
                  files={fileList}
                  onRetry={(id) => retry.mutate(id)}
                  onRemove={(id) => {
                    removeFile.reset();
                    setFileToRemove(fileList.find((f) => f.id === id) ?? null);
                  }}
                />
              </div>
            )}
          </section>
        )}

        {!libraryEmpty && files.isSuccess && (
          <div className="drop-footer">
            <FolderIcon />
            <div className="grow">
              <strong>Drop files or a folder anywhere on this window to add them to {target}</strong>
              <span className="meta">They become searchable on this computer. You control what may leave it.</span>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => void choose("files")}>
              Browse files
            </button>
          </div>
        )}
      </div>

      {toDelete && (
        <Modal labelledBy="delete-title" onClose={() => setToDelete(null)}>
          <h2 id="delete-title" className="display headline-md">
            Delete {toDelete.name}?
          </h2>
          <p style={{ margin: 0 }}>
            {deleteSummary(toDelete.file_count, preview.data)} The original files on your disk stay
            where they are.
          </p>
          {remove.isError && (
            <div className="notice notice-danger" role="alert">
              {remove.error.message}
            </div>
          )}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setToDelete(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={remove.isPending || preview.isLoading}
              onClick={() => remove.mutate(toDelete.id)}
            >
              {remove.isPending ? "Deleting…" : "Delete collection"}
            </button>
          </div>
        </Modal>
      )}

      {fileToRemove && (
        <Modal labelledBy="remove-file-title" onClose={() => setFileToRemove(null)}>
          <h2 id="remove-file-title" className="display headline-md">
            Remove {fileToRemove.display_name}?
          </h2>
          <p style={{ margin: 0 }}>
            Burrow removes this file from search, and answers stop citing it. The original file
            stays where it is on your disk.
          </p>
          {removeFile.isError && (
            <div className="notice notice-danger" role="alert">
              {removeFile.error.message}
            </div>
          )}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setFileToRemove(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={removeFile.isPending}
              onClick={() => removeFile.mutate(fileToRemove.id)}
            >
              {removeFile.isPending ? "Removing…" : "Remove file"}
            </button>
          </div>
        </Modal>
      )}
    </main>
  );
}

function ImportProgress({
  status,
  busy,
  onToggle,
}: {
  status: ImportStatus;
  busy: boolean;
  onToggle: () => void;
}) {
  const finished = status.done + status.failed;
  const percent = status.total ? Math.round((finished / status.total) * 100) : 0;
  let line: string;
  if (status.paused) line = "Paused. Files already indexed stay searchable.";
  else if (status.waiting_for === "embedding_model" && !status.current)
    line =
      status.waiting_files === 1
        ? "1 file is read and waiting for the search model. It becomes searchable once the model is running."
        : `${status.waiting_files} files are read and waiting for the search model. They become searchable once the model is running.`;
  else if (status.current) line = `${FILE_STATUS[status.current.status].text}: ${status.current.name}`;
  else line = "Starting…";

  return (
    <section className="card stack" aria-label="Import progress">
      <div className="row">
        <strong className="grow">
          {status.total ? `Indexing ${finished} of ${status.total} files` : "Indexing"}
          {status.failed ? ` · ${status.failed} failed` : ""}
        </strong>
        <button type="button" className="btn btn-sm" onClick={onToggle} disabled={busy}>
          {status.paused ? "Resume" : "Pause"}
        </button>
      </div>
      <div
        className="progress"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-label="Files indexed"
      >
        <span style={{ width: `${percent}%` }} />
      </div>
      <p className="meta" style={{ margin: 0 }}>
        {line}
      </p>
    </section>
  );
}

function CollectionChip({
  label,
  count,
  selected,
  onSelect,
}: {
  label: string;
  count?: number;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button type="button" className="chip" aria-pressed={selected} onClick={onSelect}>
      {label}
      {count !== undefined && (
        <span className="count" aria-hidden="true">
          {count}
        </span>
      )}
    </button>
  );
}

function FileTable({
  files,
  onRetry,
  onRemove,
}: {
  files: LibraryFile[];
  onRetry: (id: string) => void;
  onRemove: (id: string) => void;
}) {
  return (
    <table className="files">
      <thead>
        <tr>
          <th className="label">Name</th>
          <th className="label">Pages</th>
          <th className="label">Status</th>
          <th className="label">Added</th>
          <th>
            <span className="sr-only">Actions</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {files.map((f) => {
          const shown = FILE_STATUS[f.status];
          return (
            <tr key={f.id}>
              <td>
                <div className="file-name" title={f.path}>
                  {f.display_name}
                </div>
                {f.size_bytes !== null && <div className="meta mono">{fileSize(f.size_bytes)}</div>}
                {f.status === "failed" && f.error_message && (
                  <div className="meta file-reason">{f.error_message}</div>
                )}
              </td>
              <td className="meta">{f.page_count ?? "–"}</td>
              <td>
                <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                  <span className={`badge ${shown.tone}`}>{shown.text}</span>
                  {f.status === "ready" && f.needs_ocr && <span className="badge badge-warn">Scanned</span>}
                </div>
              </td>
              <td className="meta">{addedDate(f.created_at)}</td>
              <td className="file-actions">
                {f.status === "failed" && (
                  <button type="button" className="btn btn-sm" onClick={() => onRetry(f.id)}>
                    Retry
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-sm btn-quiet"
                  onClick={() => onRemove(f.id)}
                  aria-label={`Remove ${f.display_name} from Burrow`}
                >
                  Remove
                </button>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** A browser can't hand over file paths, so in development they are typed in. */
function PathForm({
  target,
  busy,
  onSubmit,
  onCancel,
}: {
  target: string;
  busy: boolean;
  onSubmit: (paths: string[]) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState("");
  const formRef = useRef<HTMLFormElement>(null);
  const fieldRef = useRef<HTMLTextAreaElement>(null);
  // Browse files sits at the foot of the page, so bring the form into view.
  useEffect(() => {
    formRef.current?.scrollIntoView?.({ block: "center" });
    fieldRef.current?.focus({ preventScroll: true });
  }, []);
  const paths = value
    .split("\n")
    .map((p) => p.trim())
    .filter(Boolean);
  return (
    <form
      ref={formRef}
      className="card stack"
      onSubmit={(e) => {
        e.preventDefault();
        if (paths.length) onSubmit(paths);
      }}
    >
      <label htmlFor="import-paths" className="label">
        File or folder paths, one per line
      </label>
      <p className="meta" style={{ margin: 0 }}>
        The file picker and drag and drop work in the desktop app. In a browser, type full paths
        instead. They go into {target}.
      </p>
      <textarea
        ref={fieldRef}
        id="import-paths"
        className="input textarea"
        rows={3}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="/Users/you/Documents/Contracts"
      />
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button type="button" className="btn" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" className="btn btn-primary" disabled={!paths.length || busy}>
          Add
        </button>
      </div>
    </form>
  );
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** What deleting a collection removes, from the engine's preview when it has come. */
export function deleteSummary(fileCount: number, preview?: DeletePreview): string {
  if (!preview) {
    return `This removes its ${count(fileCount, "file", "files")} and the chats that used them from Burrow.`;
  }
  const parts = [
    `${count(preview.files, "file", "files")} with ${preview.files === 1 ? "its" : "their"} searchable text and previews`,
  ];
  parts.push(
    preview.chats > 0
      ? `${count(preview.chats, "chat", "chats")} that searched or quoted them`
      : "no chats",
  );
  const kept =
    preview.files_kept > 0
      ? ` ${count(preview.files_kept, "file stays", "files stay")} because another collection holds ${
          preview.files_kept === 1 ? "it" : "them"
        }.`
      : "";
  return `This removes ${parts.join(" and ")} from Burrow.${kept}`;
}
