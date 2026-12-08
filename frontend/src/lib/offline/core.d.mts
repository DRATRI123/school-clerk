// Types for core.mjs (kept as plain JS so `node --test` runs it without a build step).

export type EntryStatus = "pending" | "sending" | "conflict" | "rejected";
export type SyncState = "synced" | "pending" | "conflict" | "rejected";

export type OutboxEntry = {
  change_id: string;
  entity: string;
  record_id: string;
  op: "upsert" | "delete";
  base_version: number;
  fields: Record<string, unknown>;
  changed_fields: string[];
  status: EntryStatus;
  attempts: number;
  next_attempt_at: string | null;
  last_error: string | null;
  conflict_id: string | null;
  created_at: string;
  updated_at: string;
};

export type ServerRecord = { id: string; version: number; updated_at?: string | null; deleted_at?: string | null; [k: string]: any };

export type LocalRow<T = ServerRecord> = T & {
  _sync: SyncState;
  _local: boolean;
  _provisional: boolean;
  _deleted?: boolean;
  _error?: string | null;
};

export type Meta = {
  workspace_id?: string;
  user_id?: string;
  cursor?: number;
  entities_sig?: string;
  last_pull_at?: string;
  last_success_at?: string;
  last_attempt_at?: string;
  last_error?: string | null;
};

export interface OfflineStore {
  getMeta(): Promise<Meta | null>;
  setMeta(m: Meta): Promise<void>;
  listOutbox(): Promise<OutboxEntry[]>;
  putOutbox(entries: OutboxEntry[]): Promise<void>;
  deleteOutbox(ids: string[]): Promise<void>;
  putRecords(items: { entity: string; data: ServerRecord }[]): Promise<void>;
  deleteRecords(keys: { entity: string; id: string }[]): Promise<void>;
  getRecord(entity: string, id: string): Promise<ServerRecord | null>;
  listRecords(entity: string): Promise<ServerRecord[]>;
  clear(opts?: { keepOutbox?: boolean }): Promise<void>;
}

export interface Transport {
  get(path: string, query?: Record<string, string | number | boolean>): Promise<any>;
  post(path: string, body: unknown): Promise<any>;
}

export type SyncReport = {
  ok: boolean;
  offline?: boolean;
  pushed: number;
  merged: number;
  conflicts: number;
  rejected: number;
  pulled: number;
  resolved_conflicts: number;
  error: string | null;
  started_at: string;
};

export declare const OFFLINE_ENTITIES: string[];
export declare const SENSITIVE: Record<string, string[]>;
export declare const SERVER_NUMBERED: Record<string, string[]>;
export declare const PUSH_BATCH: number;
export declare const MAX_BACKOFF_SECONDS: number;

export declare function maskValue<T>(value: T, visible?: number): T | string;
export declare function isMasked(value: unknown, visible?: number): boolean;
export declare function sanitize<T extends ServerRecord>(entity: string, data: T): T;
export declare function stripSensitive(entity: string, fields: Record<string, unknown>): Record<string, unknown>;
export declare function backoffSeconds(attempts: number): number;
export declare function recordKey(entity: string, id: string): string;
export declare function enqueueChange(
  outbox: OutboxEntry[],
  change: {
    entity: string;
    recordId: string;
    op?: "upsert" | "delete";
    baseVersion?: number;
    fields?: Record<string, unknown>;
    now: string;
    newId: string;
  },
): OutboxEntry;
export declare function selectBatch(outbox: OutboxEntry[], now: string, limit?: number): OutboxEntry[];
export declare function pushPayload(batch: OutboxEntry[]): { masked: true; changes: Record<string, unknown>[] };
export declare function applyPushResults(
  outbox: OutboxEntry[],
  batch: OutboxEntry[],
  results: any[],
  now: string,
): {
  put: OutboxEntry[];
  del: string[];
  records: { entity: string; data: ServerRecord }[];
  report: { pushed: number; merged: number; conflicts: number; rejected: number };
};
export declare function failBatch(batch: OutboxEntry[], error: string, nowMs: number): OutboxEntry[];
export declare function applyPullPage(page: any): {
  put: { entity: string; data: ServerRecord }[];
  del: { entity: string; id: string }[];
  cursor: number;
  hasMore: boolean;
};
export declare function statusCounts(outbox: OutboxEntry[]): { pending: number; conflicts: number; rejected: number };
export declare function overlay<T extends ServerRecord = ServerRecord>(entity: string, records: T[], outbox: OutboxEntry[]): LocalRow<T>[];
export declare function provisionalLabel(row: { id: string }): string;
export declare function matches(row: Record<string, any>, q: string | null | undefined, fields: string[]): boolean;
export declare function runSync(
  store: OfflineStore,
  transport: Transport,
  opts?: { now?: () => number; entities?: string[]; isNetworkError?: (e: unknown) => boolean },
): Promise<SyncReport>;
export declare function memoryStore(): OfflineStore;
