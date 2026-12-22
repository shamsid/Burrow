import { useQuery } from "@tanstack/react-query";
import { getVersion } from "@tauri-apps/api/app";
import { isTauri } from "@tauri-apps/api/core";
import { useCallback, useEffect, useState } from "react";
import { Sidebar, type Screen } from "./components/Sidebar";
import { UpdateBanner } from "./components/UpdateBanner";
import { api, type Settings } from "./lib/api";
import { applyTheme } from "./lib/theme";
import { useUpdater } from "./lib/updates";
import { ChatScreen } from "./screens/ChatScreen";
import { LibraryScreen } from "./screens/LibraryScreen";
import { ModelsScreen } from "./screens/ModelsScreen";
import { SettingsScreen } from "./screens/SettingsScreen";

export const APP_VERSION = "0.1.0";

/** The installed version: release builds take it from the tag they were built from. */
const appVersion = () => (isTauri() ? getVersion() : Promise.resolve(APP_VERSION));

const DEFAULT_SETTINGS: Settings = {
  offline_mode: true,
  share_usage_data: false,
  ocr: true,
  new_chat_scope: "all",
  theme: "system",
  chat_model_id: null,
};

export function App() {
  const [screen, setScreen] = useState<Screen>("chats");
  const settingsQ = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const collectionsQ = useQuery({ queryKey: ["collections"], queryFn: api.collections });
  const chatsQ = useQuery({ queryKey: ["chats"], queryFn: api.chats });
  const [chatId, setChatId] = useState<string | null>(null);
  const [navigationOpen, setNavigationOpen] = useState(false);
  const versionQ = useQuery({ queryKey: ["app-version"], queryFn: appVersion, staleTime: Infinity });

  const settings = settingsQ.data?.settings ?? DEFAULT_SETTINGS;
  const collections = collectionsQ.data?.collections ?? [];
  const fileCount = collections.reduce((n, c) => n + c.file_count, 0);

  useEffect(() => applyTheme(settings.theme), [settings.theme]);
  const updater = useUpdater(settings.offline_mode, settingsQ.isSuccess);
  const navigate = useCallback((next: Screen) => {
    setScreen(next);
    setNavigationOpen(false);
  }, []);
  const closeNavigation = useCallback(() => setNavigationOpen(false), []);
  const openNavigation = useCallback(() => setNavigationOpen(true), []);
  const navigation = { navigationOpen, onOpenNavigation: openNavigation };

  // While the engine is still answering, say so. Rendering the shell with default
  // settings here would claim "Offline mode on, 0 files" before Burrow knows either.
  if (settingsQ.isPending) {
    return (
      <main className="main app-connecting">
        <div className="empty" role="status">
          <h1 className="display headline-md">Starting Burrow…</h1>
          <p style={{ margin: 0 }}>Loading your settings. Your files stay on this computer.</p>
        </div>
      </main>
    );
  }

  if (settingsQ.isError) {
    return (
      <main className="main app-connecting">
        <div className="empty" role="alert">
          <h1 className="display headline-md">Burrow couldn&rsquo;t start</h1>
          <p style={{ margin: 0 }}>
            Your chats and documents are safe. Try again, or quit and reopen Burrow.
          </p>
          <button type="button" className="btn" onClick={() => settingsQ.refetch()}>
            Try again
          </button>
        </div>
      </main>
    );
  }

  return (
    <div className="shell">
      <Sidebar
        active={screen}
        collections={collections}
        offline={settings.offline_mode}
        onNavigate={navigate}
        chats={chatsQ.data?.chats ?? []}
        activeChatId={chatId}
        onOpenChat={(id) => {
          setChatId(id);
          setScreen("chats");
          setNavigationOpen(false);
        }}
        onNewChat={() => {
          setChatId(null);
          setScreen("chats");
          setNavigationOpen(false);
        }}
        open={navigationOpen}
        onClose={closeNavigation}
      />
      <div className="workspace">
        {screen === "chats" && (
          <ChatScreen
            chatId={chatId}
            onChatId={setChatId}
            collections={collections}
            fileCount={fileCount}
            hasChatModel={settings.chat_model_id !== null}
            onOpenModels={() => navigate("models")}
            onOpenLibrary={() => navigate("library")}
            {...navigation}
          />
        )}
        {screen === "library" && (
          <LibraryScreen
            collections={collections}
            loading={collectionsQ.isPending}
            {...navigation}
          />
        )}
        {screen === "models" && <ModelsScreen {...navigation} />}
        {screen === "settings" && (
          <SettingsScreen
            settings={settings}
            version={versionQ.data ?? APP_VERSION}
            updater={updater}
            {...navigation}
          />
        )}
        <UpdateBanner updater={updater} />
      </div>
    </div>
  );
}
