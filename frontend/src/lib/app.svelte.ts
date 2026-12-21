// Global client state: auth, theme, toasts, sync status.
import { get, post, setCsrf, setUnauthorizedHandler } from "./api";
import type { AuthState, Settings, SyncStatus } from "./types";

type Toast = { id: number; kind: "info" | "success" | "error"; text: string };

class AppState {
  auth = $state<AuthState | null>(null);
  toasts = $state<Toast[]>([]);
  sync = $state<SyncStatus | null>(null);
  theme = $state<Settings["theme"]>("dark");
  /** Bumped after a sync finishes so pages can reload their data. */
  dataVersion = $state(0);
  private toastId = 0;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    setUnauthorizedHandler(() => {
      if (this.auth) this.auth = { ...this.auth, authenticated: false };
      setCsrf(null);
    });
  }

  async loadAuth(): Promise<void> {
    const state = await get<AuthState>("/api/auth/state");
    if (!state.authenticated) setCsrf(null);
    this.auth = state;
  }

  setSession(csrf: string): void {
    setCsrf(csrf);
  }

  toast(text: string, kind: Toast["kind"] = "info"): void {
    const id = ++this.toastId;
    this.toasts = [...this.toasts, { id, kind, text }];
    setTimeout(() => (this.toasts = this.toasts.filter((t) => t.id !== id)), kind === "error" ? 6000 : 3500);
  }

  applyTheme(theme: Settings["theme"]): void {
    this.theme = theme;
    const resolved = theme === "system" ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : theme;
    document.documentElement.dataset.theme = resolved;
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", resolved === "light" ? "#f5f5f7" : "#09090b");
  }

  async startSync(): Promise<void> {
    try {
      await post("/api/sync");
    } catch (e) {
      this.toast(e instanceof Error ? e.message : "Synchronisation konnte nicht gestartet werden.", "error");
      return;
    }
    this.pollSync();
  }

  /** finished_at of the last sync this tab has seen; undefined until the first poll. */
  private seenFinish: number | null | undefined = undefined;

  async pollSync(): Promise<void> {
    if (this.pollTimer) clearTimeout(this.pollTimer);
    try {
      this.sync = await get<SyncStatus>("/api/sync/status");
      if (this.sync.running) {
        this.pollTimer = setTimeout(() => this.pollSync(), 1200);
        return;
      }
      // Compare finish times rather than watching running→stopped: a fast sync
      // can be over before the first poll.
      const first = this.seenFinish === undefined;
      const changed = this.sync.finished_at !== this.seenFinish;
      this.seenFinish = this.sync.finished_at;
      if (first || !changed) return;
      this.dataVersion++;
      const errors = Object.values(this.sync.errors);
      if (errors.length) this.toast(errors[0], "error");
      else this.toast("Synchronisation abgeschlossen", "success");
    } catch {
      /* ignore transient errors */
    }
  }
}

export const app = new AppState();
