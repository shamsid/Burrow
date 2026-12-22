import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type ChatHit, type ChatSummary, type Collection } from "../lib/api";
import { chatTitle, groupChats } from "../lib/chat";
import { BurrowMark, Icon, type SymbolName } from "./Icons";

export type Screen = "chats" | "library" | "models" | "settings";

const NAV: { id: Screen; label: string; icon: SymbolName; activeIcon?: SymbolName }[] = [
  { id: "chats", label: "Chats", icon: "chat", activeIcon: "chatBubbleFill" },
  { id: "library", label: "Library", icon: "folderCopy" },
  { id: "models", label: "Models", icon: "deployedCode" },
  { id: "settings", label: "Settings", icon: "settings" },
];

interface SidebarProps {
  active: Screen;
  /** Kept for callers; collections live in the Library and the scope menu. */
  collections?: Collection[];
  offline: boolean;
  onNavigate: (screen: Screen) => void;
  chats: ChatSummary[];
  /** The chat open on the Chats screen, if any. */
  activeChatId: string | null;
  onOpenChat: (id: string) => void;
  onNewChat: () => void;
  /** Narrow screens present this same navigation as a modal drawer. */
  open?: boolean;
  onClose?: () => void;
}

export function Sidebar({
  active,
  offline,
  onNavigate,
  chats,
  activeChatId,
  onOpenChat,
  onNewChat,
  open = false,
  onClose = () => {},
}: SidebarProps) {
  const navRef = useRef<HTMLElement>(null);
  const closeRef = useRef(onClose);
  const compact = useMediaQuery("(max-width: 759px)");
  const [query, setQuery] = useState("");
  const typed = useDebounced(query.trim(), 200);
  const results = useQuery({
    queryKey: ["chat-search", typed],
    queryFn: () => api.searchChats(typed),
    enabled: typed.length > 0,
    staleTime: 5_000,
  });
  const searching = query.trim().length > 0;

  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!compact || !open || !navRef.current) return;
    const nav = navRef.current;
    const previous = document.activeElement as HTMLElement | null;
    const focusable = () =>
      Array.from(
        nav.querySelectorAll<HTMLElement>(
          'button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((el) => el.tabIndex !== -1);
    // Wait until the drawer's visible styles have committed before moving focus.
    const focusFrame = window.setTimeout(() => {
      nav.querySelector<HTMLElement>(".sidebar-close")?.focus();
    }, 0);
    const onKey = (event: KeyboardEvent) => {
      // An open dialog owns focus and Escape while it is open.
      if (document.querySelector(".dialog-backdrop")) return;
      if (event.key === "Escape") {
        event.preventDefault();
        closeRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusable();
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return;
      const active = document.activeElement;
      const outside = !active || !nav.contains(active);
      if (event.shiftKey && (outside || active === first)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (outside || active === last)) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      window.clearTimeout(focusFrame);
      document.removeEventListener("keydown", onKey);
      const target =
        previous?.isConnected && previous.tabIndex >= 0
          ? previous
          : document.querySelector<HTMLElement>(".nav-toggle");
      target?.focus();
    };
  }, [compact, open]);

  return (
    <>
      {compact && open && (
        <button
          type="button"
          className="sidebar-backdrop"
          aria-label="Close navigation"
          aria-hidden="true"
          tabIndex={-1}
          onClick={onClose}
        />
      )}
      <nav
        id="main-navigation"
        ref={navRef}
        className={open ? "sidebar is-open" : "sidebar"}
        aria-label="Main"
        role={compact && open ? "dialog" : "navigation"}
        aria-modal={compact && open ? true : undefined}
        aria-hidden={compact && !open ? true : undefined}
        inert={compact && !open ? true : undefined}
      >
      <div className="sidebar-top">
        <div className="sidebar-brand-row">
          <div className="wordmark">
            <span className="wordmark-mark" aria-hidden="true">
              <BurrowMark size={20} />
            </span>
            <span>Burrow</span>
            <span className="local-pill" title="Burrow runs on this computer">
              Local
            </span>
          </div>
          <button type="button" className="icon-btn sidebar-close" aria-label="Close navigation" onClick={onClose}>
            <Icon name="close" size={20} />
          </button>
        </div>

        <button type="button" className="btn btn-primary new-chat" onClick={onNewChat}>
          <Icon name="add" size={20} />
          New chat
        </button>

        <div className="nav-group">
          {NAV.map((item) => {
            const current = item.id === active;
            return (
              <button
                key={item.id}
                type="button"
                className="nav-item"
                aria-current={current ? "page" : undefined}
                onClick={() => onNavigate(item.id)}
              >
                <Icon name={current && item.activeIcon ? item.activeIcon : item.icon} size={20} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>

        <label className="chat-search">
          <span className="sr-only">Search chats</span>
          <Icon name="search" size={20} className="chat-search-icon" />
          <input
            className="input"
            type="search"
            placeholder="Search chats"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setQuery("");
            }}
          />
        </label>

        {searching ? (
          <div className="nav-group chat-list" aria-live="polite">
            <div className="label sidebar-label">Search results</div>
            {(typed !== query.trim() || results.isPending) && (
              <div className="meta chat-search-note" role="status">Searching…</div>
            )}
            {results.isError && (
              <div className="meta chat-search-note" role="alert">
                <span>Search didn&rsquo;t work.</span>{" "}
                <button type="button" className="btn btn-sm btn-quiet" onClick={() => void results.refetch()}>
                  Try again
                </button>
              </div>
            )}
            {results.data && results.data.chats.length === 0 && typed === query.trim() && (
              <div className="meta chat-search-note">No chats match your search.</div>
            )}
            {results.data?.chats.map((c) => (
              <SearchHit
                key={c.id}
                chat={c}
                current={active === "chats" && c.id === activeChatId}
                onOpen={() => onOpenChat(c.id)}
              />
            ))}
          </div>
        ) : (
          groupChats(chats).map((group) => (
            <div key={group.label} className="nav-group chat-list">
              <div className="label sidebar-label">{group.label}</div>
              {group.chats.map((c) => {
                const current = active === "chats" && c.id === activeChatId;
                return (
                  <button
                    key={c.id}
                    type="button"
                    className="chat-item"
                    aria-current={current ? "page" : undefined}
                    title={chatTitle(c)}
                    onClick={() => onOpenChat(c.id)}
                  >
                    <Icon name={current ? "description" : "chat"} size={16} />
                    <span className="chat-item-title">{chatTitle(c)}</span>
                  </button>
                );
              })}
            </div>
          ))
        )}
      </div>

      <button
        type="button"
        className={offline ? "offline-card" : "offline-card is-online"}
        onClick={() => onNavigate("settings")}
      >
        <span className="offline-card-head">
          <Icon name={offline ? "shieldLockFill" : "shield"} size={20} />
          <strong>{offline ? "Offline mode on" : "Offline mode off"}</strong>
        </span>
        <span className="offline-card-text">
          {offline
            ? "Nothing leaves this computer."
            : "You choose what may leave this computer."}
        </span>
      </button>
      </nav>
    </>
  );
}

function SearchHit({ chat, current, onOpen }: { chat: ChatHit; current: boolean; onOpen: () => void }) {
  return (
    <button
      type="button"
      className="chat-item chat-hit"
      aria-current={current ? "page" : undefined}
      title={chatTitle(chat)}
      onClick={onOpen}
    >
      <span className="chat-item-title">{chatTitle(chat)}</span>
      <span className="meta chat-hit-snippet">
        {chat.match.snippet.map((part, i) =>
          part.match ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>,
        )}
      </span>
    </button>
  );
}

function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() =>
    typeof window.matchMedia === "function" ? window.matchMedia(query).matches : false,
  );
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(query);
    const update = () => setMatches(media.matches);
    update();
    if (media.addEventListener) media.addEventListener("change", update);
    else media.addListener(update);
    return () => {
      if (media.removeEventListener) media.removeEventListener("change", update);
      else media.removeListener(update);
    };
  }, [query]);
  return matches;
}

function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}
