// Browser offline store: the device copy of the workspace (IndexedDB), the outbox of
// changes made offline, and background sync through the existing /sync API.
// Pure logic lives in core.mjs (unit-tested with `node --test`); this module wires it to
// IndexedDB, the api() client and React.

import { useSyncExternalStore } from "react";

import { ApiError, api, currentWorkspaceId, loadSession } from "@/lib/api";

import {
  type LocalRow,
  type OutboxEntry,
  type ServerRecord,
  type SyncReport,
  type Transport,
  enqueueChange,
  overlay,
  runSync,
  statusCounts,
} from "./core.mjs";
import { hasIndexedDb, idbStore as store } from "./idb";

export { matches, provisionalLabel, SENSITIVE, SERVER_NUMBERED } from "./core.mjs";
export type { LocalRow, OutboxEntry } from "./core.mjs";

/** A failure worth retrying later (no connection, gateway down, service worker's offline answer). */
export function isNetworkError(e: unknown): boolean {
  if (e instanceof ApiError) return e.status === 0 || e.code === "offline" || e.status === 502 || e.status === 503 || e.status === 504;
  return e instanceof TypeError; // fetch() network failure
}

const browserOffline = () => typeof navigator !== "undefined" && navigator.onLine === false;

const transport: Transport = {
  get: (path, query) => api(path, { query }),
  post: (path, body) => api(path, { method: "POST", body }),
};

// ------------------------------------------------------------------ status ----
export type OfflineStatus = {
  pending: number;
  conflicts: number;
  rejected: number;
  syncing: boolean;
  /** null until the first sync attempt answers */
  online: boolean | null;
  lastPullAt: string | null;
  lastError: string | null;
};

const INITIAL: OfflineStatus = { pending: 0, conflicts: 0, rejected: 0, syncing: false, online: null, lastPullAt: null, lastError: null };
let status: OfflineStatus = INITIAL;
const listeners = new Set<() => void>();

function setStatus(patch: Partial<OfflineStatus>) {
  status = { ...status, ...patch };
  listeners.forEach((l) => l());
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useOfflineStatus(): OfflineStatus {
  return useSyncExternalStore(subscribe, () => status, () => INITIAL);
}

async function refreshCounts() {
  if (!hasIndexedDb()) return;
  const [outbox, meta] = await Promise.all([store.listOutbox(), store.getMeta()]);
  setStatus({ ...statusCounts(outbox), lastPullAt: meta?.last_pull_at ?? null });
}

// ------------------------------------------------------------------- owner ----
/**
 * The device store belongs to one user and one workspace. Anything left by another
 * user or workspace is wiped before it can be read or sent. Returns false when there
 * is no signed-in user (nothing may be read then).
 */
let ownerChecked: { key: string; done: Promise<void> } | null = null;

async function ensureOwner(): Promise<boolean> {
  const session = loadSession();
  const ws = currentWorkspaceId();
  if (!session || !ws || !hasIndexedDb()) return false;
  const key = `${session.user_id}|${ws}`;
  if (ownerChecked?.key !== key) {
    // checked once per owner and shared by concurrent callers, so a check can never
    // wipe a change queued by another caller a moment earlier
    ownerChecked = {
      key,
      done: (async () => {
        const meta = await store.getMeta();
        if (meta?.user_id !== session.user_id || meta?.workspace_id !== ws) {
          await store.clear(); // also drops an outbox without a known owner
          await store.setMeta({ user_id: session.user_id, workspace_id: ws });
        }
      })(),
    };
  }
  await ownerChecked.done;
  return true;
}

/**
 * Wipe the device copy. On sign-out and on a workspace switch everything goes; when a
 * session simply expires, unsent changes are kept (still tagged with their owner, so
 * they are wiped if anyone else signs in) and sent after the same user signs in again.
 */
export async function clearOffline({ keepOutbox = false } = {}) {
  if (!hasIndexedDb()) return;
  const meta = await store.getMeta();
  ownerChecked = null;
  await store.clear({ keepOutbox });
  if (keepOutbox && meta) await store.setMeta({ user_id: meta.user_id, workspace_id: meta.workspace_id });
  status = INITIAL;
  await refreshCounts();
}

/** Unsent changes (pending, conflicts and rejected) for the sign-out / switch warning. */
export async function unsentCount(): Promise<number> {
  if (!hasIndexedDb()) return 0;
  const c = statusCounts(await store.listOutbox());
  return c.pending + c.conflicts + c.rejected;
}

if (typeof window !== "undefined") {
  // a session that ends without the sign-out button (expired refresh token, other tab)
  window.addEventListener("scp-session", () => {
    if (!loadSession()) void clearOffline({ keepOutbox: true });
  });
}

// -------------------------------------------------------------------- sync ----
let running: Promise<SyncReport | null> | null = null;

/** One background sync (single flight per tab, and per browser where Web Locks exist). */
export function syncNow({ reconnected = false } = {}): Promise<SyncReport | null> {
  if (browserOffline()) {
    // no attempt (and no backoff growth) while the browser knows it is offline
    setStatus({ online: false });
    return Promise.resolve(null);
  }
  running ??= (async () => {
    try {
      if (!(await ensureOwner())) return null;
      setStatus({ syncing: true });
      if (reconnected) {
        // the connection is back: retry now instead of waiting out the backoff
        const waiting = (await store.listOutbox()).filter((e) => e.status === "pending" && e.next_attempt_at);
        if (waiting.length) await store.putOutbox(waiting.map((e) => ({ ...e, next_attempt_at: null })));
      }
      const go = () => runSync(store, transport, { isNetworkError });
      const report: SyncReport =
        typeof navigator !== "undefined" && navigator.locks
          ? await navigator.locks.request("scp-sync", go)
          : await go();
      setStatus({ online: report.ok || !report.offline, lastError: report.error });
      return report;
    } catch (e) {
      setStatus({ lastError: e instanceof Error ? e.message : String(e) });
      return null;
    } finally {
      setStatus({ syncing: false });
      await refreshCounts().catch(() => {});
      running = null;
    }
  })();
  return running;
}

// ------------------------------------------------------------ local writes ----
/**
 * Queue a change made while offline. The record id is generated on the device
 * (crypto.randomUUID) for new records; sensitive fields are dropped. The change shows
 * as "pending" until a push answers "applied" or "merged".
 */
export async function enqueue(change: {
  entity: string;
  recordId: string;
  baseVersion?: number;
  fields: Record<string, unknown>;
  op?: "upsert" | "delete";
}): Promise<OutboxEntry> {
  if (!(await ensureOwner())) throw new ApiError(401, "not_signed_in", "Not signed in");
  const entry = enqueueChange(await store.listOutbox(), {
    ...change,
    now: new Date().toISOString(),
    newId: crypto.randomUUID(),
  });
  await store.putOutbox([entry]);
  await refreshCounts();
  if (!browserOffline()) void syncNow();
  return entry;
}

export async function discardChange(changeId: string) {
  await store.deleteOutbox([changeId]);
  await refreshCounts();
}

export async function listOutbox(): Promise<OutboxEntry[]> {
  if (!(await ensureOwner())) return [];
  return store.listOutbox();
}

// ------------------------------------------------------------- local reads ----
/** Server copy of `entity` with this device's unconfirmed changes laid over it. */
export async function localRows<T extends ServerRecord = ServerRecord>(entity: string): Promise<LocalRow<T>[]> {
  if (!(await ensureOwner())) return [];
  const [records, outbox] = await Promise.all([store.listRecords(entity), store.listOutbox()]);
  return overlay(entity, records as T[], outbox);
}

export async function localRow<T extends ServerRecord = ServerRecord>(entity: string, id: string): Promise<LocalRow<T> | null> {
  if (!(await ensureOwner())) return null;
  const [record, outbox] = await Promise.all([store.getRecord(entity, id), store.listOutbox()]);
  return (overlay(entity, record ? [record as T] : [], outbox.filter((e) => e.record_id === id))[0] as LocalRow<T>) ?? null;
}

/** Rows fetched from the server, marked with this device's unconfirmed changes; with
 * `includeNew`, records created on this device and not yet confirmed are added first. */
export async function withLocal<T extends ServerRecord>(entity: string, rows: T[], opts: { includeNew?: (row: LocalRow<T>) => boolean } = {}): Promise<LocalRow<T>[]> {
  if (!(await ensureOwner())) return overlay(entity, rows, []);
  const outbox = await store.listOutbox();
  const ids = new Set(rows.map((r) => r.id));
  const merged = overlay(entity, rows, outbox);
  const known = merged.filter((r) => ids.has(r.id));
  const fresh = opts.includeNew ? merged.filter((r) => !ids.has(r.id) && opts.includeNew!(r)) : [];
  return [...fresh, ...known];
}

/** Last-seen server answer kept for offline use (no sensitive data: leave accounts). */
export async function saveSnapshot(kind: string, id: string, data: unknown) {
  if (!(await ensureOwner())) return;
  await store.putRecords([{ entity: `snapshot:${kind}`, data: { id, version: 0, saved_at: new Date().toISOString(), value: data } }]);
}

export async function loadSnapshot<T>(kind: string, id: string): Promise<{ value: T; saved_at: string } | null> {
  if (!(await ensureOwner())) return null;
  const r = await store.getRecord(`snapshot:${kind}`, id);
  return r ? { value: r.value as T, saved_at: r.saved_at as string } : null;
}

export async function savedAt(): Promise<string | null> {
  if (!(await ensureOwner())) return null;
  return (await store.getMeta())?.last_pull_at ?? null;
}

export type Offlineable<T> = { data: T; offlineAt: string | null };

/**
 * Run `online`; when the network is down, answer from the device instead. The result
 * says when the device copy was last refreshed (offlineAt), so the page can say so.
 * `local` may return null when the device has nothing; the network error is raised then.
 */
export async function withFallback<T>(
  online: () => Promise<T>,
  local: () => Promise<T | null>,
  opts: { localOnNotFound?: boolean } = {},
): Promise<Offlineable<T>> {
  if (!browserOffline() || !hasIndexedDb()) {
    try {
      return { data: await online(), offlineAt: null };
    } catch (e) {
      const notFound = opts.localOnNotFound && e instanceof ApiError && e.status === 404;
      if (!hasIndexedDb() || !(isNetworkError(e) || notFound)) throw e;
      const data = await local();
      if (data == null) throw e;
      return { data, offlineAt: notFound ? null : ((await savedAt()) ?? "") };
    }
  }
  const data = await local();
  if (data == null) throw new ApiError(0, "offline", "Server unreachable / સર્વર સાથે જોડાણ નથી");
  return { data, offlineAt: (await savedAt()) ?? "" };
}

/** Same as withFallback for callers that only need the data. */
export async function orLocal<T>(online: () => Promise<T>, local: () => Promise<T | null>): Promise<T> {
  return (await withFallback(online, local)).data;
}

/** Try the server; on a network failure queue the change instead. */
export async function saveOrQueue<T>(
  online: () => Promise<T>,
  change: Parameters<typeof enqueue>[0],
): Promise<{ result: T | null; queued: OutboxEntry | null }> {
  if (!browserOffline()) {
    try {
      return { result: await online(), queued: null };
    } catch (e) {
      if (!isNetworkError(e) || !hasIndexedDb()) throw e;
    }
  }
  if (!hasIndexedDb()) throw new ApiError(0, "offline", "Server unreachable / સર્વર સાથે જોડાણ નથી");
  return { result: null, queued: await enqueue(change) };
}
