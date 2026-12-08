// Unit tests for the browser offline store core:  node --test tests/
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  applyPullPage,
  applyPushResults,
  enqueueChange,
  failBatch,
  isMasked,
  maskValue,
  memoryStore,
  overlay,
  runSync,
  sanitize,
  selectBatch,
  statusCounts,
  stripSensitive,
} from "../src/lib/offline/core.mjs";

let n = 0;
const uid = () => `00000000-0000-4000-8000-${String(++n).padStart(12, "0")}`;
const T0 = Date.parse("2026-12-08T10:00:00Z");

class NetworkError extends Error {}

/** A small stand-in for /sync/push, /sync/pull and /sync/conflicts with the server's rules. */
function fakeServer() {
  const rows = new Map(); // key -> {entity, data}
  const log = []; // {seq, entity, id}
  const receipts = new Map();
  const conflicts = new Map();
  let down = false;
  const pushes = [];
  const key = (e, id) => `${e}|${id}`;
  const write = (entity, data) => {
    rows.set(key(entity, data.id), { entity, data });
    log.push({ seq: log.length + 1, entity, id: data.id });
  };
  const view = (entity, data, masked) => (masked && entity === "employee" && data.aadhaar ? { ...data, aadhaar: maskValue(data.aadhaar) } : { ...data });
  const server = {
    rows,
    pushes,
    conflicts,
    set down(v) {
      down = v;
    },
    seed(entity, data) {
      write(entity, { version: 1, ...data });
    },
    edit(entity, id, fields) {
      const cur = rows.get(key(entity, id)).data;
      write(entity, { ...cur, ...fields, version: cur.version + 1 });
    },
    transport: {
      async get(path, q = {}) {
        if (down) throw new NetworkError("Failed to fetch");
        if (path === "/sync/pull") {
          const wanted = q.entities ? new Set(String(q.entities).split(",")) : null;
          const page = log.filter((l) => l.seq > Number(q.since)).slice(0, 2);
          const latest = new Map();
          for (const l of page) latest.set(key(l.entity, l.id), l);
          const changes = [...latest.values()]
            .filter((l) => !wanted || wanted.has(l.entity))
            .map((l) => ({ seq: l.seq, entity: l.entity, id: l.id, op: "upsert", data: view(l.entity, rows.get(key(l.entity, l.id)).data, q.masked) }));
          const cursor = page.length ? page.at(-1).seq : Number(q.since);
          return { changes, cursor, has_more: log.some((l) => l.seq > cursor) };
        }
        const m = path.match(/^\/sync\/conflicts\/(.+)$/);
        if (m) return conflicts.get(m[1]);
        throw new Error(`unexpected GET ${path}`);
      },
      async post(path, body) {
        if (down) throw new NetworkError("Failed to fetch");
        assert.equal(path, "/sync/push");
        pushes.push(body);
        const results = body.changes.map((c) => {
          if (receipts.has(c.change_id)) return { ...receipts.get(c.change_id), duplicate: true };
          const cur = rows.get(key(c.entity, c.record_id))?.data;
          let res;
          if (c.fields.days === "999") res = { status: "rejected", error: { code: "insufficient_balance", message: "Not enough EL" } };
          else if (!cur) {
            const data = { id: c.record_id, version: 1, ...c.fields };
            if (c.entity === "correspondence") data.serial_number = 42;
            write(c.entity, data);
            res = { status: "applied", version: 1, record: view(c.entity, data, body.masked) };
          } else if (c.base_version < cur.version) {
            const id = uid();
            conflicts.set(id, { id, status: "open" });
            res = { status: "conflict", conflict_id: id, reason: "concurrent_edit", fields: Object.keys(c.fields), version: cur.version, record: view(c.entity, cur, body.masked) };
          } else {
            const data = { ...cur, ...c.fields, version: cur.version + 1 };
            write(c.entity, data);
            res = { status: "applied", version: data.version, record: view(c.entity, data, body.masked) };
          }
          res = { ...res, change_id: c.change_id, entity: c.entity, record_id: c.record_id };
          receipts.set(c.change_id, res);
          return res;
        });
        return { results };
      },
    },
  };
  return server;
}

const opts = (clock = { t: T0 }) => ({ now: () => clock.t, isNetworkError: (e) => e instanceof NetworkError, entities: ["employee", "leave_application", "correspondence"] });

async function queue(store, change) {
  const entry = enqueueChange(await store.listOutbox(), { now: new Date(T0 + n).toISOString(), newId: uid(), ...change });
  await store.putOutbox([entry]);
  return entry;
}

test("masking matches the server and never keeps clear sensitive values", () => {
  assert.equal(maskValue("123412341234"), "••••••••1234");
  assert.equal(maskValue("12"), "••");
  assert.ok(isMasked("••••••••1234") && !isMasked("123412341234"));
  const s = sanitize("employee", { id: "x", version: 1, aadhaar: "123412341234", pan: "••••••234F", name_en: "A" });
  assert.deepEqual([s.aadhaar, s.pan, s.name_en], ["••••••••1234", "••••••234F", "A"]);
  assert.deepEqual(stripSensitive("employee", { aadhaar: "1", pan: "2", bank_account_number: "3", mobile: "4" }), { mobile: "4" });
  assert.deepEqual(stripSensitive("student", { aadhaar: "1", gr_number: "7" }), { gr_number: "7" });
});

test("edits of an unsent entry are folded in; sent or parked entries are never changed", () => {
  const rid = uid();
  const a = enqueueChange([], { entity: "employee", recordId: rid, baseVersion: 3, fields: { mobile: "1", aadhaar: "999" }, now: "t1", newId: "c1" });
  assert.deepEqual(a.fields, { mobile: "1" });
  const b = enqueueChange([a], { entity: "employee", recordId: rid, baseVersion: 3, fields: { designation: "Clerk" }, now: "t2", newId: "c2" });
  assert.equal(b.change_id, "c1");
  assert.deepEqual(b.fields, { mobile: "1", designation: "Clerk" });
  assert.deepEqual(b.changed_fields.sort(), ["designation", "mobile"]);
  const c = enqueueChange([{ ...b, status: "sending" }], { entity: "employee", recordId: rid, baseVersion: 3, fields: { mobile: "2" }, now: "t3", newId: "c3" });
  assert.equal(c.change_id, "c3");
});

test("a batch holds one entry per record and skips backed-off and parked records", () => {
  const r1 = uid();
  const r2 = uid();
  const r3 = uid();
  const mk = (id, rec, created, extra = {}) => ({ change_id: id, entity: "employee", record_id: rec, status: "pending", created_at: created, ...extra });
  const outbox = [
    mk("a", r1, "1"),
    mk("b", r1, "2"),
    mk("c", r2, "3", { next_attempt_at: "2999-01-01T00:00:00Z" }),
    mk("d", r3, "4", { status: "conflict" }),
    mk("e", r3, "5"),
  ];
  assert.deepEqual(selectBatch(outbox, "2026-12-08T00:00:00Z").map((e) => e.change_id), ["a"]);
  const failed = failBatch([outbox[0]], "Failed to fetch", T0);
  assert.equal(failed[0].attempts, 1);
  assert.equal(failed[0].next_attempt_at, new Date(T0 + 10_000).toISOString());
});

test("push results: only applied/merged remove an entry; later edits get the new base version", () => {
  const rid = uid();
  const e1 = { change_id: "c1", entity: "employee", record_id: rid, status: "sending", base_version: 0, fields: {}, created_at: "1" };
  const e2 = { change_id: "c2", entity: "employee", record_id: rid, status: "pending", base_version: 0, fields: {}, created_at: "2" };
  const e3 = { change_id: "c3", entity: "employee", record_id: uid(), status: "sending", base_version: 2, fields: {}, created_at: "3" };
  const e4 = { change_id: "c4", entity: "employee", record_id: uid(), status: "sending", base_version: 2, fields: {}, created_at: "4" };
  const r = applyPushResults(
    [e1, e2, e3, e4],
    [e1, e3, e4],
    [
      { change_id: "c1", status: "applied", version: 1, record: { id: rid, version: 1 } },
      { change_id: "c3", status: "conflict", conflict_id: "k1", reason: "concurrent_edit_strict", fields: ["basic_pay"] },
    ],
    "now",
  );
  assert.deepEqual(r.del, ["c1"]);
  const put = Object.fromEntries(r.put.map((e) => [e.change_id, e]));
  assert.equal(put.c2.base_version, 1);
  assert.equal(put.c3.status, "conflict");
  assert.equal(put.c3.conflict_id, "k1");
  assert.equal(put.c4.status, "pending"); // no answer: stays queued, never synced
  assert.deepEqual(r.report, { pushed: 1, merged: 0, conflicts: 1, rejected: 0 });
});

test("overlay: a record is synced only with no entry left; offline-numbered records are provisional", () => {
  const rid = uid();
  const newId = uid();
  const corr = uid();
  const records = [{ id: rid, version: 2, name_en: "Server", mobile: "1" }];
  const outbox = [
    { change_id: "a", entity: "employee", record_id: rid, op: "upsert", status: "pending", fields: { mobile: "2" }, created_at: "1" },
    { change_id: "b", entity: "employee", record_id: newId, op: "upsert", status: "rejected", fields: { name_en: "New" }, last_error: "bad", created_at: "2" },
    { change_id: "c", entity: "correspondence", record_id: corr, op: "upsert", status: "pending", fields: { party: "DEO" }, created_at: "3" },
  ];
  const rows = overlay("employee", records, outbox);
  const byId = Object.fromEntries(rows.map((r) => [r.id, r]));
  assert.equal(byId[rid]._sync, "pending");
  assert.equal(byId[rid].mobile, "2");
  assert.equal(byId[rid].name_en, "Server");
  assert.equal(byId[newId]._sync, "rejected");
  assert.equal(byId[newId]._local, true);
  assert.equal(byId[newId]._provisional, false);
  assert.equal(overlay("employee", records, [])[0]._sync, "synced");
  const [c] = overlay("correspondence", [], outbox);
  assert.ok(c._provisional && c._local && c._sync === "pending");
  assert.equal(overlay("correspondence", [{ id: corr, version: 1, serial_number: 7 }], [])[0]._provisional, false);
  assert.deepEqual(statusCounts(outbox), { pending: 2, conflicts: 0, rejected: 1 });
});

test("pull pages: revoked and deleted rows are dropped", () => {
  const r = applyPullPage({
    changes: [
      { entity: "employee", id: "1", op: "upsert", data: { id: "1", version: 1 } },
      { entity: "employee", id: "2", op: "delete", data: { id: "2", version: 3, deleted_at: "x" } },
      { entity: "report_definition", id: "3", op: "revoke", data: null },
    ],
    cursor: 9,
    has_more: false,
  });
  assert.equal(r.put.length, 1);
  assert.deepEqual(r.del.map((d) => d.id), ["2", "3"]);
  assert.equal(r.cursor, 9);
});

test("sync run: offline keeps the outbox, reconnect pushes then pulls; nothing synced before the server says so", async () => {
  const server = fakeServer();
  const store = memoryStore();
  const clock = { t: T0 };
  const existing = uid();
  server.seed("employee", { id: existing, name_en: "Server copy", aadhaar: "123412341234" });
  server.seed("school", { id: uid(), name_en: "Not wanted" });

  let report = await runSync(store, server.transport, opts(clock));
  assert.ok(report.ok);
  assert.equal((await store.getRecord("employee", existing)).aadhaar, "••••••••1234");
  assert.deepEqual(await store.listRecords("school"), []); // entity filter
  assert.ok(server.pushes.length === 0);

  // offline: a new employee, an edit and a leave application
  server.down = true;
  const created = uid();
  await queue(store, { entity: "employee", recordId: created, fields: { name_en: "Offline", aadhaar: "555566667777" } });
  await queue(store, { entity: "employee", recordId: existing, baseVersion: 1, fields: { mobile: "9" } });
  await queue(store, { entity: "leave_application", recordId: uid(), fields: { employee_id: existing, days: "999" } });
  report = await runSync(store, server.transport, opts(clock));
  assert.equal(report.ok, false);
  assert.equal(report.offline, true);
  let outbox = await store.listOutbox();
  assert.equal(outbox.length, 3);
  assert.ok(outbox.every((e) => e.status === "pending" && e.attempts === 1 && e.next_attempt_at));
  assert.ok(outbox.every((e) => !("aadhaar" in e.fields)));
  assert.equal(overlay("employee", await store.listRecords("employee"), outbox).find((r) => r.id === existing)._sync, "pending");

  // back online, but still inside the backoff window: nothing is sent
  server.down = false;
  report = await runSync(store, server.transport, opts(clock));
  assert.equal(server.pushes.length, 0);
  assert.equal((await store.listOutbox()).length, 3);

  clock.t += 60_000;
  report = await runSync(store, server.transport, opts(clock));
  assert.ok(report.ok, report.error);
  assert.equal(report.pushed, 2);
  assert.equal(report.rejected, 1);
  outbox = await store.listOutbox();
  assert.deepEqual(outbox.map((e) => e.status), ["rejected"]);
  assert.match(outbox[0].last_error, /Not enough EL/);
  const rows = overlay("employee", await store.listRecords("employee"), outbox);
  assert.ok(rows.every((r) => r._sync === "synced"));
  assert.equal(rows.find((r) => r.id === existing).mobile, "9");
  assert.equal(server.pushes[0].masked, true);
});

test("sync run: a second edit waits for the first and is sent on the version the server gave it", async () => {
  const server = fakeServer();
  const store = memoryStore();
  const rid = uid();
  await queue(store, { entity: "employee", recordId: rid, fields: { name_en: "First" } });
  const [first] = await store.listOutbox();
  await store.putOutbox([{ ...first, status: "sending" }]); // a closed tab left it "sending"
  await queue(store, { entity: "employee", recordId: rid, fields: { mobile: "2" } }); // new entry: first is not pending
  const report = await runSync(store, server.transport, opts());
  assert.ok(report.ok, report.error);
  assert.equal(report.pushed, 2);
  assert.deepEqual(server.pushes.map((p) => p.changes.map((c) => c.base_version)), [[0], [1]]);
  assert.equal(server.rows.get(`employee|${rid}`).data.version, 2);
  assert.deepEqual(await store.listOutbox(), []);
});

test("sync run: conflicts stay parked until resolved on the server, then the resolved record is adopted", async () => {
  const server = fakeServer();
  const store = memoryStore();
  const rid = uid();
  server.seed("employee", { id: rid, name_en: "A", basic_pay: "100" });
  await runSync(store, server.transport, opts());
  server.edit("employee", rid, { basic_pay: "200" }); // another device
  await queue(store, { entity: "employee", recordId: rid, baseVersion: 1, fields: { basic_pay: "300" } });
  let report = await runSync(store, server.transport, opts());
  assert.equal(report.conflicts, 1);
  let [entry] = await store.listOutbox();
  assert.equal(entry.status, "conflict");
  assert.equal(overlay("employee", await store.listRecords("employee"), [entry])[0]._sync, "conflict");

  report = await runSync(store, server.transport, opts());
  assert.equal(report.resolved_conflicts, 0);
  assert.equal((await store.listOutbox()).length, 1);

  server.conflicts.set(entry.conflict_id, { status: "resolved", record: { id: rid, version: 3, name_en: "A", basic_pay: "300", aadhaar: "123412341234" } });
  report = await runSync(store, server.transport, opts());
  assert.equal(report.resolved_conflicts, 1);
  assert.deepEqual(await store.listOutbox(), []);
  const rec = await store.getRecord("employee", rid);
  assert.equal(rec.basic_pay, "300");
  assert.equal(rec.aadhaar, "••••••••1234"); // masked even if a resolution echoes a clear value
  [entry] = await store.listOutbox();
  assert.equal(entry, undefined);
});

test("sync run: server-numbered records keep a provisional number until the server assigns one", async () => {
  const server = fakeServer();
  const store = memoryStore();
  const cid = uid();
  await queue(store, { entity: "correspondence", recordId: cid, fields: { party: "DEO", direction: "inward" } });
  let [row] = overlay("correspondence", await store.listRecords("correspondence"), await store.listOutbox());
  assert.ok(row._provisional);
  await runSync(store, server.transport, opts());
  [row] = overlay("correspondence", await store.listRecords("correspondence"), await store.listOutbox());
  assert.equal(row._provisional, false);
  assert.equal(row.serial_number, 42);
  assert.equal(row._sync, "synced");
});

test("pull restarts from 0 when the entity set changes, and clear() keeps the outbox only when asked", async () => {
  const server = fakeServer();
  const store = memoryStore();
  server.seed("employee", { id: uid(), name_en: "E" });
  server.seed("school", { id: uid(), name_en: "S" });
  server.seed("employee", { id: uid(), name_en: "F" });
  await runSync(store, server.transport, { ...opts(), entities: ["employee"] });
  assert.equal((await store.listRecords("employee")).length, 2);
  assert.equal((await store.getMeta()).cursor, 3);
  await runSync(store, server.transport, { ...opts(), entities: ["employee", "school"] });
  assert.equal((await store.listRecords("school")).length, 1);
  await queue(store, { entity: "employee", recordId: uid(), fields: { name_en: "Q" } });
  await store.clear({ keepOutbox: true });
  assert.equal((await store.listRecords("employee")).length, 0);
  assert.equal((await store.listOutbox()).length, 1);
  assert.equal(await store.getMeta(), null);
  await store.clear();
  assert.equal((await store.listOutbox()).length, 0);
});
