// Tiny IndexedDB wrapper implementing the OfflineStore interface of core.mjs.
// One database per browser profile, holding the signed-in user's current workspace
// only (it is wiped on sign-out and on a workspace switch, see offline/index.ts).

import { type Meta, type OfflineStore, type OutboxEntry, type ServerRecord, recordKey } from "./core.mjs";

const DB_NAME = "scp-offline";
const VERSION = 1;
const RECORDS = "records";
const OUTBOX = "outbox";
const META = "meta";

type RecordRow = { key: string; entity: string; data: ServerRecord };

let opening: Promise<IDBDatabase> | null = null;

function open(): Promise<IDBDatabase> {
  opening ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(RECORDS)) db.createObjectStore(RECORDS, { keyPath: "key" }).createIndex("entity", "entity");
      if (!db.objectStoreNames.contains(OUTBOX)) db.createObjectStore(OUTBOX, { keyPath: "change_id" });
      if (!db.objectStoreNames.contains(META)) db.createObjectStore(META);
    };
    req.onsuccess = () => {
      const db = req.result;
      db.onversionchange = () => {
        db.close();
        opening = null;
      };
      resolve(db);
    };
    req.onerror = () => {
      opening = null;
      reject(req.error);
    };
  });
  return opening;
}

const done = (tx: IDBTransaction) =>
  new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });

const result = <T>(req: IDBRequest<T>) =>
  new Promise<T>((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });

async function write(stores: string[], fn: (tx: IDBTransaction) => void) {
  const tx = (await open()).transaction(stores, "readwrite");
  fn(tx);
  await done(tx);
}

async function read<T>(store: string, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const tx = (await open()).transaction(store, "readonly");
  return result(fn(tx.objectStore(store)));
}

export const idbStore: OfflineStore = {
  async getMeta() {
    return ((await read(META, (s) => s.get("meta"))) as Meta | undefined) ?? null;
  },
  async setMeta(m) {
    await write([META], (tx) => tx.objectStore(META).put(m, "meta"));
  },
  async listOutbox() {
    return (await read(OUTBOX, (s) => s.getAll())) as OutboxEntry[];
  },
  async putOutbox(entries) {
    await write([OUTBOX], (tx) => entries.forEach((e) => tx.objectStore(OUTBOX).put(e)));
  },
  async deleteOutbox(ids) {
    await write([OUTBOX], (tx) => ids.forEach((id) => tx.objectStore(OUTBOX).delete(id)));
  },
  async putRecords(items) {
    await write([RECORDS], (tx) =>
      items.forEach(({ entity, data }) => tx.objectStore(RECORDS).put({ key: recordKey(entity, data.id), entity, data } satisfies RecordRow)),
    );
  },
  async deleteRecords(keys) {
    await write([RECORDS], (tx) => keys.forEach(({ entity, id }) => tx.objectStore(RECORDS).delete(recordKey(entity, id))));
  },
  async getRecord(entity, id) {
    const row = (await read(RECORDS, (s) => s.get(recordKey(entity, id)))) as RecordRow | undefined;
    return row?.data ?? null;
  },
  async listRecords(entity) {
    const rows = (await read(RECORDS, (s) => s.index("entity").getAll(entity))) as RecordRow[];
    return rows.map((r) => r.data);
  },
  async clear({ keepOutbox = false } = {}) {
    await write([RECORDS, META, OUTBOX], (tx) => {
      tx.objectStore(RECORDS).clear();
      tx.objectStore(META).clear();
      if (!keepOutbox) tx.objectStore(OUTBOX).clear();
    });
  },
};

export const hasIndexedDb = () => typeof indexedDB !== "undefined";
