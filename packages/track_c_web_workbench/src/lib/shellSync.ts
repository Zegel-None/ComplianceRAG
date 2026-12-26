export const SHELL_SYNC_EVENT = "cr:shell-sync";

export function notifyShellSync(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(SHELL_SYNC_EVENT));
  }
}
