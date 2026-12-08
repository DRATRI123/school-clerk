// Offline store core for the browser (PWA): pure outbox / overlay helpers and the sync
// run, written as plain ES modules so they run unchanged in the app and under
// `node --test` (tests/offline-core.test.mjs). Types are in core.d.mts.
//
// It mirrors backend/app/sync/client.py:
//   1. ask the server about outbox entries parked in conflict; drop the ones an
//      authorised user resolved and adopt the server's resolved record;
//   2. push pending entries; an entry is removed ONLY after the server answers
//      "applied" / "merged". Conflicts stay parked, rejected changes stay visible;
//   3. pull the change feed from the stored cursor.
// Network failures keep everything queued with exponential backoff; nothing is ever
// reported as synced without a server answer.
//
// Differences from the desktop client, because a browser cache is not a database:
//   * the records store holds the SERVER's copy only; local changes live in the outbox
//     and are laid over the server copy when read (overlay()), so a pull may always
//     refresh the server copy and a record is "synced" only when no entry is left;
//   * sensitive fields are never stored: pulls and pushes ask for masked values and
//     sanitize() masks anything that still looks clear; offline writes drop them;
//   * at most one entry per record is sent per batch, so a second edit of the same
//     record goes out with the version the server gave the first one.

/** Entity types kept on the device (others are not pulled). */
export const OFFLINE_ENTITIES = [
  "school",
  "employee",
  "service_event",
  "leave_policy",
  "leave_application",
  "leave_adjustment",
  "student",
  "student_certificate",
  "correspondence",
];

/** Fields the server encrypts and masks (registry.py `sensitive`). */
export const SENSITIVE = {
  employee: ["aadhaar", "pan", "bank_account_number"],
  student: ["aadhaar"],
};

/** Numbers assigned by the server on create (registry.py `assign_numbers`). */
export const SERVER_NUMBERED = {
  student_certificate: ["serial_number", "copy_number", "certificate_number", "academic_year"],
  correspondence: ["serial_number", "register_year"],
};

export const PUSH_BATCH = 100;
export const MAX_BACKOFF_SECONDS = 15 * 60;
const MASK = "•";

/** Same as app/core/crypto.py mask(): all but the last four characters hidden. */
export function maskValue(value, visible = 4) {
  if (value === null || value === undefined || value === "") return value;
  const s = String(value);
  if (s.length <= visible) return MASK.repeat(s.length);
  return MASK.repeat(s.length - visible) + s.slice(-visible);
}

/** A value that is already masked (only mask characters before the visible tail). */
export function isMasked(value, visible = 4) {
  if (value === null || value === undefined || value === "") return true;
  const s = String(value);
  const head = s.slice(0, Math.max(0, s.length - visible));
  return s.length <= visible ? /^•+$/.test(s) : head.length > 0 && [...head].every((c) => c === MASK);
}

/** Copy of a server record that is safe to keep on the device. */
export function sanitize(entity, data) {
  if (!data || typeof data !== "object") return data;
  const out = { ...data };
  for (const f of SENSITIVE[entity] ?? []) {
    if (f in out && !isMasked(out[f])) out[f] = maskValue(out[f]);
  }
  return out;
}

/** Fields of an offline write without the sensitive ones (entered online only). */
export function stripSensitive(entity, fields) {
  const out = { ...fields };
  for (const f of SENSITIVE[entity] ?? []) delete out[f];
  return out;
}

export function backoffSeconds(attempts) {
  return Math.min(2 ** attempts * 5, MAX_BACKOFF_SECONDS);
}

export const recordKey = (entity, id) => `${entity}|${id}`;

const LIVE = new Set(["pending", "sending", "conflict", "rejected"]);

/**
 * Queue a local change. A later edit of a record whose entry has not been sent yet is
 * folded into that entry (same change id, union of changed fields); an entry already
 * sent or parked is never modified, so its change id keeps meaning the same content.
 * Returns the entry to store.
 */
export function enqueueChange(outbox, { entity, recordId, op = "upsert", baseVersion = 0, fields = {}, now, newId }) {
  const clean = stripSensitive(entity, fields);
  const open = outbox
    .filter((e) => e.entity === entity && e.record_id === recordId && e.status === "pending")
    .sort(byCreated)
    .at(-1);
  if (open && op === "upsert" && open.op === "upsert") {
    return {
      ...open,
      fields: { ...open.fields, ...clean },
      changed_fields: [...new Set([...(open.changed_fields ?? Object.keys(open.fields)), ...Object.keys(clean)])],
      updated_at: now,
    };
  }
  return {
    change_id: newId,
    entity,
    record_id: recordId,
    op,
    base_version: baseVersion,
    fields: clean,
    changed_fields: Object.keys(clean),
    status: "pending",
    attempts: 0,
    next_attempt_at: null,
    last_error: null,
    conflict_id: null,
    created_at: now,
    updated_at: now,
  };
}

function byCreated(a, b) {
  return a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0;
}

/** Entries ready to push now: oldest first, at most one per record. */
export function selectBatch(outbox, now, limit = PUSH_BATCH) {
  const seen = new Set();
  const busy = new Set(outbox.filter((e) => e.status === "sending").map((e) => recordKey(e.entity, e.record_id)));
  const out = [];
  for (const e of [...outbox].sort(byCreated)) {
    const k = recordKey(e.entity, e.record_id);
    if (e.status === "conflict" || e.status === "rejected") {
      seen.add(k); // a later change of a parked record waits for the decision
      continue;
    }
    if (e.status !== "pending" || seen.has(k) || busy.has(k)) continue;
    seen.add(k);
    if (e.next_attempt_at && e.next_attempt_at > now) continue;
    out.push(e);
    if (out.length >= limit) break;
  }
  return out;
}

export function pushPayload(batch) {
  return {
    masked: true,
    changes: batch.map((e) => ({
      change_id: e.change_id,
      entity: e.entity,
      record_id: e.record_id,
      op: e.op,
      base_version: e.base_version,
      fields: e.fields,
      changed_fields: e.changed_fields,
    })),
  };
}

/**
 * Apply push results to the outbox. Returns the entries to store / delete, the server
 * records to keep, and counts. Entries without a result go back to pending.
 */
export function applyPushResults(outbox, batch, results, now) {
  const byId = new Map(batch.map((e) => [e.change_id, e]));
  const put = new Map();
  const del = [];
  const records = [];
  const report = { pushed: 0, merged: 0, conflicts: 0, rejected: 0 };
  for (const res of results) {
    const e = byId.get(res.change_id);
    if (!e) continue;
    byId.delete(res.change_id);
    if (res.status === "applied" || res.status === "merged") {
      report.pushed += 1;
      if (res.status === "merged") report.merged += 1;
      del.push(e.change_id);
      if (res.record) records.push({ entity: e.entity, data: res.record });
      // later local changes of this record were made on top of this one
      for (const o of outbox) {
        if (o.change_id !== e.change_id && o.entity === e.entity && o.record_id === e.record_id && o.status === "pending") {
          put.set(o.change_id, { ...(put.get(o.change_id) ?? o), base_version: res.version });
        }
      }
    } else if (res.status === "conflict") {
      report.conflicts += 1;
      put.set(e.change_id, {
        ...e,
        status: "conflict",
        conflict_id: res.conflict_id,
        last_error: `conflict: ${res.reason ?? ""} ${(res.fields ?? []).join(", ")}`.trim(),
        updated_at: now,
      });
      if (res.record) records.push({ entity: e.entity, data: res.record });
    } else {
      report.rejected += 1;
      put.set(e.change_id, { ...e, status: "rejected", last_error: res.error?.message ?? "rejected", updated_at: now });
    }
  }
  for (const e of byId.values()) put.set(e.change_id, { ...e, status: "pending", last_error: "no answer from the server", updated_at: now });
  return { put: [...put.values()], del, records, report };
}

/** Entries back to pending after a failed push, with exponential backoff. */
export function failBatch(batch, error, nowMs) {
  return batch.map((e) => {
    const attempts = (e.attempts ?? 0) + 1;
    return {
      ...e,
      status: "pending",
      attempts,
      last_error: error,
      next_attempt_at: new Date(nowMs + backoffSeconds(attempts) * 1000).toISOString(),
    };
  });
}

/** Records to keep / drop from one pull page. */
export function applyPullPage(page) {
  const put = [];
  const del = [];
  for (const ch of page.changes ?? []) {
    if (ch.op === "revoke" || ch.op === "delete" || !ch.data) del.push({ entity: ch.entity, id: ch.id });
    else put.push({ entity: ch.entity, data: ch.data });
  }
  return { put, del, cursor: page.cursor, hasMore: !!page.has_more };
}

export function statusCounts(outbox) {
  const c = { pending: 0, conflicts: 0, rejected: 0 };
  for (const e of outbox) {
    if (e.status === "pending" || e.status === "sending") c.pending += 1;
    else if (e.status === "conflict") c.conflicts += 1;
    else if (e.status === "rejected") c.rejected += 1;
  }
  return c;
}

const RANK = { synced: 0, pending: 1, rejected: 2, conflict: 3 };

/**
 * Server records with this device's unconfirmed changes laid over them. Every row gets
 * `_sync` ("synced" only when no entry for it is left), `_local` (true when the server
 * has never confirmed it) and `_provisional` (true for a server-numbered record that
 * has no server number yet). Deleted rows are left out.
 */
export function overlay(entity, records, outbox) {
  const rows = new Map(records.map((r) => [r.id, { ...r, _sync: "synced", _local: false, _provisional: false }]));
  const entries = outbox.filter((e) => e.entity === entity && LIVE.has(e.status)).sort(byCreated);
  for (const e of entries) {
    const base = rows.get(e.record_id);
    const st = e.status === "sending" ? "pending" : e.status;
    const row = base ?? { id: e.record_id, version: 0, _sync: st, _local: true, _provisional: false };
    const merged = { ...row, ...(e.op === "upsert" ? e.fields : {}), id: e.record_id };
    merged._sync = RANK[st] >= RANK[row._sync] ? st : row._sync;
    merged._local = row._local;
    merged._deleted = e.op === "delete";
    merged._error = e.last_error ?? row._error ?? null;
    merged._provisional = merged._local && entity in SERVER_NUMBERED;
    rows.set(e.record_id, merged);
  }
  return [...rows.values()].filter((r) => !r._deleted && !r.deleted_at);
}

/** "P-1a2b3c" style placeholder shown instead of a number the server has not assigned yet. */
export function provisionalLabel(row) {
  return `P-${String(row.id).replace(/-/g, "").slice(0, 6)}`;
}

/** Case-insensitive match over the given fields (offline list search). */
export function matches(row, q, fields) {
  const needle = (q ?? "").trim().toLowerCase();
  if (!needle) return true;
  return fields.some((f) => row[f] != null && String(row[f]).toLowerCase().includes(needle));
}

/**
 * One sync run. `store` is the device store (idb.ts, or an in-memory one in tests),
 * `transport` has get(path, query) / post(path, body) returning parsed JSON and
 * throwing on failure; `isNetworkError(e)` tells retryable failures apart.
 */
export async function runSync(store, transport, opts = {}) {
  const clock = opts.now ?? (() => Date.now());
  const iso = () => new Date(clock()).toISOString();
  const entities = opts.entities ?? OFFLINE_ENTITIES;
  const sig = [...entities].sort().join(",");
  const report = { ok: false, pushed: 0, merged: 0, conflicts: 0, rejected: 0, pulled: 0, resolved_conflicts: 0, error: null, started_at: iso() };
  try {
    await checkConflicts(store, transport, report, opts.isNetworkError ?? (() => false));
    await push(store, transport, report, clock, iso);
    await pull(store, transport, report, entities, sig, iso);
    report.ok = true;
  } catch (e) {
    const offline = opts.isNetworkError ? opts.isNetworkError(e) : false;
    report.error = `${offline ? "offline: " : ""}${e?.message ?? String(e)}`;
    report.offline = offline;
  }
  const meta = (await store.getMeta()) ?? {};
  await store.setMeta({
    ...meta,
    last_attempt_at: iso(),
    ...(report.ok ? { last_success_at: iso(), last_error: null } : { last_error: report.error }),
  });
  return report;
}

async function checkConflicts(store, transport, report, isNetworkError) {
  for (const e of await store.listOutbox()) {
    if (e.status !== "conflict" || !e.conflict_id) continue;
    let info;
    try {
      info = await transport.get(`/sync/conflicts/${e.conflict_id}`);
    } catch (err) {
      if (isNetworkError(err)) throw err;
      continue; // e.g. no longer visible to this user: stays parked for the user to discard
    }
    if (info?.status === "resolved") {
      if (info.record) await store.putRecords([{ entity: e.entity, data: sanitize(e.entity, info.record) }]);
      await store.deleteOutbox([e.change_id]);
      report.resolved_conflicts += 1;
    }
  }
}

async function push(store, transport, report, clock, iso) {
  // entries left "sending" by a closed tab: resending is safe (the server keeps a
  // receipt per change id and answers a repeat with the first result)
  const stale = (await store.listOutbox()).filter((e) => e.status === "sending");
  if (stale.length) await store.putOutbox(stale.map((e) => ({ ...e, status: "pending" })));
  for (let round = 0; round < 1000; round++) {
    const outbox = await store.listOutbox();
    const batch = selectBatch(outbox, iso());
    if (!batch.length) return;
    await store.putOutbox(batch.map((e) => ({ ...e, status: "sending" })));
    let response;
    try {
      response = await transport.post("/sync/push", pushPayload(batch));
    } catch (e) {
      await store.putOutbox(failBatch(batch, e?.message ?? String(e), clock()));
      throw e;
    }
    const after = await store.listOutbox();
    const r = applyPushResults(after, batch, response?.results ?? [], iso());
    if (r.records.length) await store.putRecords(r.records.map((x) => ({ entity: x.entity, data: sanitize(x.entity, x.data) })));
    if (r.put.length) await store.putOutbox(r.put);
    if (r.del.length) await store.deleteOutbox(r.del);
    for (const k of ["pushed", "merged", "conflicts", "rejected"]) report[k] += r.report[k];
    if (r.put.some((e) => e.status === "pending" && e.last_error === "no answer from the server")) return;
  }
}

async function pull(store, transport, report, entities, sig, iso) {
  let meta = (await store.getMeta()) ?? {};
  let cursor = meta.entities_sig === sig ? (meta.cursor ?? 0) : 0;
  for (let round = 0; round < 10000; round++) {
    const page = await transport.get("/sync/pull", { since: cursor, entities: entities.join(","), masked: true });
    const r = applyPullPage(page);
    if (r.put.length) await store.putRecords(r.put.map((x) => ({ entity: x.entity, data: sanitize(x.entity, x.data) })));
    if (r.del.length) await store.deleteRecords(r.del);
    report.pulled += r.put.length + r.del.length;
    cursor = r.cursor;
    meta = (await store.getMeta()) ?? {};
    await store.setMeta({ ...meta, cursor, entities_sig: sig, last_pull_at: iso() });
    if (!r.hasMore) return;
  }
}

/** In-memory store with the same interface as the IndexedDB one (tests, fallbacks). */
export function memoryStore() {
  let meta = null;
  const records = new Map();
  const outbox = new Map();
  const clone = (x) => (x == null ? x : JSON.parse(JSON.stringify(x)));
  return {
    async getMeta() {
      return clone(meta);
    },
    async setMeta(m) {
      meta = clone(m);
    },
    async listOutbox() {
      return [...outbox.values()].map(clone);
    },
    async putOutbox(entries) {
      for (const e of entries) outbox.set(e.change_id, clone(e));
    },
    async deleteOutbox(ids) {
      for (const id of ids) outbox.delete(id);
    },
    async putRecords(items) {
      for (const { entity, data } of items) records.set(recordKey(entity, data.id), { entity, data: clone(data) });
    },
    async deleteRecords(keys) {
      for (const { entity, id } of keys) records.delete(recordKey(entity, id));
    },
    async getRecord(entity, id) {
      return clone(records.get(recordKey(entity, id))?.data ?? null);
    },
    async listRecords(entity) {
      return [...records.values()].filter((r) => r.entity === entity).map((r) => clone(r.data));
    },
    async clear({ keepOutbox = false } = {}) {
      records.clear();
      meta = null;
      if (!keepOutbox) outbox.clear();
    },
  };
}
