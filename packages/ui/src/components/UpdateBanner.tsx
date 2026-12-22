import type { Updater } from "../lib/updates";

/** The corner card for update checks: the notice first, then a new version (M1-23). */
export function UpdateBanner({ updater }: { updater: Updater }) {
  const { state, dismissed } = updater;
  if (dismissed && state.kind !== "installing") return null;

  if (state.kind === "notice") {
    const n = state.notice;
    return (
      <aside className="update-card card stack" aria-label="Check for updates?">
        <strong>Check for Burrow updates?</strong>
        <div className="meta">
          Burrow connects to {n.destination} ({n.hosts.join(", ")}) to see if there&rsquo;s a
          newer version.
        </div>
        <div className="meta">What it sends: {n.sends}</div>
        <div className="meta">
          Burrow won&rsquo;t ask again for update checks. You can stop allowing them in Settings.
        </div>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn btn-sm" onClick={updater.dismiss}>
            Not now
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => void updater.allow()}>
            Allow update checks
          </button>
        </div>
      </aside>
    );
  }

  if (state.kind === "available") {
    return (
      <aside className="update-card card stack" aria-label="Update ready">
        <strong>Burrow {state.info.version} is available</strong>
        <div className="meta">
          Burrow downloads the update, then restarts. Your documents, chats and settings stay as they are.
        </div>
        {state.info.notes && <div className="meta update-notes">{state.info.notes}</div>}
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn btn-sm" onClick={updater.dismiss}>
            Later
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => void updater.install()}>
            Restart and update
          </button>
        </div>
      </aside>
    );
  }

  if (state.kind === "installing") {
    return (
      <aside className="update-card card stack" aria-label="Updating" role="status">
        <strong>Downloading Burrow {state.info.version}</strong>
        <div className="progress" aria-hidden="true">
          <span className="progress-indeterminate" />
        </div>
        <div className="meta">
          When the download finishes, Burrow restarts to install it. Your documents, chats and settings stay as they are.
        </div>
      </aside>
    );
  }

  // A failed check or download says so, with a way back — never a silent corner.
  if (state.kind === "error") {
    return (
      <aside className="update-card card stack" aria-label="Update problem" role="alert">
        <strong>Burrow couldn&rsquo;t update</strong>
        <div className="meta">{state.message}</div>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn btn-sm" onClick={updater.dismiss}>
            Dismiss
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => void updater.check(true)}>
            Try again
          </button>
        </div>
      </aside>
    );
  }

  return null;
}
