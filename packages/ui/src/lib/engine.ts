import { invoke, isTauri } from "@tauri-apps/api/core";

/** Where the engine listens and the session token it expects. */
export interface EngineInfo {
  baseUrl: string;
  token: string;
}

let cached: Promise<EngineInfo> | null = null;

/**
 * In the desktop app the shell starts the engine and hands over its port and
 * token through the `engine_info` command. In a browser during development,
 * set VITE_ENGINE_URL and VITE_ENGINE_TOKEN for an engine you started yourself.
 */
export function engineInfo(): Promise<EngineInfo> {
  if (!cached) {
    cached = (async () => {
      if (isTauri()) {
        const info = await invoke<{ port: number; token: string }>("engine_info");
        return { baseUrl: `http://127.0.0.1:${info.port}`, token: info.token };
      }
      const baseUrl = import.meta.env.VITE_ENGINE_URL ?? "http://127.0.0.1:8765";
      const token = import.meta.env.VITE_ENGINE_TOKEN ?? "dev-token";
      return { baseUrl, token };
    })();
    cached.catch(() => {
      cached = null;
    });
  }
  return cached;
}
