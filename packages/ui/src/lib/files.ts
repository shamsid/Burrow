import { isTauri } from "@tauri-apps/api/core";

/**
 * The engine reads files where they are, so the screens only ever hand it
 * paths. In the desktop app those come from the system file dialogs and from
 * files dropped on the window; a browser can't give paths, so there the
 * library offers a path field for development.
 */

export const canPickFiles = () => isTauri();

const EXTENSIONS = ["pdf", "docx", "md", "markdown", "txt"];

export async function pickFiles(): Promise<string[]> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({
    multiple: true,
    title: "Add files to Burrow",
    filters: [{ name: "Documents", extensions: EXTENSIONS }],
  });
  return toList(picked);
}

export async function pickFolder(): Promise<string[]> {
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({ directory: true, multiple: true, title: "Add a folder to Burrow" });
  return toList(picked);
}

function toList(picked: string | string[] | null): string[] {
  if (!picked) return [];
  return Array.isArray(picked) ? picked : [picked];
}

export type DropState = "idle" | "over";

/**
 * Listen for files dragged onto the window. Calls `onState` while files hover
 * and `onDrop` with their paths. Returns a function that stops listening.
 */
export async function listenForDrops(
  onState: (state: DropState) => void,
  onDrop: (paths: string[]) => void,
): Promise<() => void> {
  if (!isTauri()) return () => {};
  const { getCurrentWebview } = await import("@tauri-apps/api/webview");
  return getCurrentWebview().onDragDropEvent((event) => {
    const payload = event.payload;
    if (payload.type === "enter" || payload.type === "over") onState("over");
    else if (payload.type === "leave") onState("idle");
    else if (payload.type === "drop") {
      onState("idle");
      if (payload.paths.length) onDrop(payload.paths);
    }
  });
}
