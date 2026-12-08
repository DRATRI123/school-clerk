// Offline (PWA) end-to-end test: service worker shell, IndexedDB device copy, offline
// reads with the "saved on this device" banner, offline writes through the outbox,
// provisional numbers, push on reconnect, and the wipe on sign-out.
// Needs the backend on API_URL (default :8000) and `npm run build` done (the build
// writes the precache list into out/sw.js).
//   SHOTS=/some/dir  saves a screenshot of every step.
//   BASE_URL=http://127.0.0.1:8765  runs against the one-click launcher instead.
import assert from "node:assert/strict";
import { createRequire } from "node:module";

import { startServer } from "./serve.mjs";

// CommonJS resolution also finds a globally installed Playwright (CI images, this dev box)
const { chromium } = createRequire(import.meta.url)("playwright");

const port = Number(process.env.PORT ?? 3000);
const external = process.env.BASE_URL?.replace(/\/$/, "");
const base = external ?? `http://127.0.0.1:${port}`;
const shots = process.env.SHOTS;
const server = external ? null : await startServer();
const browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {});
const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "allow" });
const page = await context.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
const shot = async (name) => shots && page.screenshot({ path: `${shots}/offline-${name}.png`, fullPage: true });
const step = (s) => console.log("•", s);

/** Call the API as the signed-in user (same headers as src/lib/api.ts). */
const apiCall = (path, method = "GET", body) =>
  page.evaluate(
    async ({ path, method, body }) => {
      const s = JSON.parse(localStorage.getItem("scp.session"));
      const r = await fetch(`/api/v1${path}`, {
        method,
        headers: {
          Authorization: `Bearer ${s.access_token}`,
          "X-Workspace-Id": localStorage.getItem("scp.workspace"),
          ...(body ? { "Content-Type": "application/json" } : {}),
        },
        body: body ? JSON.stringify(body) : undefined,
      });
      return { status: r.status, json: await r.json().catch(() => null) };
    },
    { path, method, body },
  );

/** Counts in the device store (IndexedDB "scp-offline"). */
const deviceCounts = () =>
  page.evaluate(
    () =>
      new Promise((resolve) => {
        const req = indexedDB.open("scp-offline");
        req.onsuccess = () => {
          const db = req.result;
          if (!db.objectStoreNames.contains("records")) return resolve({ records: 0, outbox: 0, sensitive: [] });
          const tx = db.transaction(["records", "outbox"], "readonly");
          const out = {};
          tx.objectStore("records").getAll().onsuccess = (e) => {
            const rows = e.target.result;
            out.records = rows.length;
            out.employees = rows.filter((r) => r.entity === "employee").length;
            // anything that looks like a clear Aadhaar / PAN must never be stored
            out.sensitive = rows.filter((r) => /^\d{12}$/.test(r.data?.aadhaar ?? "") || /^[A-Z]{5}\d{4}[A-Z]$/.test(r.data?.pan ?? ""));
          };
          tx.objectStore("outbox").getAll().onsuccess = (e) => (out.outbox = e.target.result.length);
          tx.oncomplete = () => resolve(out);
        };
        req.onerror = () => resolve({ records: 0, outbox: 0, sensitive: [] });
      }),
  );

const waitFor = async (fn, what, ms = 20_000) => {
  const end = Date.now() + ms;
  for (;;) {
    const v = await fn();
    if (v) return v;
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await page.waitForTimeout(250);
  }
};

try {
  step("register and create an employee online (with Aadhaar)");
  await page.goto(`${base}/register/`);
  const email = `offline${Date.now()}@schoolclerk.in`;
  await page.getByLabel("પૂરું નામ").fill("ગીતા શાહ");
  await page.getByLabel("ઇમેઇલ").fill(email);
  await page.getByLabel("પાસવર્ડ").fill("Str0ng-passw0rd!");
  await page.getByLabel("શાળા / સંસ્થાનું નામ").fill("શ્રી ગ્રામ્ય પ્રાથમિક શાળા");
  await page.getByRole("button", { name: "ખાતું બનાવો" }).click();
  await page.waitForURL("**/dashboard/");

  const emp = await apiCall("/data/employees", "POST", {
    fields: { name_en: "Online Teacher", name_gu: "ઓનલાઇન શિક્ષક", joining_date: "2010-06-01", date_of_birth: "1975-05-20", aadhaar: "123412341234", pan: "ABCDE1234F" },
  });
  assert.equal(emp.status, 201, JSON.stringify(emp.json));
  const empId = emp.json.id;
  const pol = await apiCall("/leave/policies/import-sample", "POST");
  await apiCall(`/leave/policies/${pol.json.id}/approve`, "POST", { note: "Checked for the offline e2e" });
  await apiCall("/leave/adjustments", "POST", { employee_id: empId, leave_type: "el", kind: "opening", on_date: "2024-12-31", days: 30, reason: "Opening from leave account" });
  const school = await apiCall("/data/schools", "POST", { fields: { name_en: "Gram Shala", name_gu: "ગ્રામ શાળા" } });
  assert.equal(school.status, 201);

  step("service worker installs and the device copy is pulled (masked)");
  await page.goto(`${base}/employees/`);
  await waitFor(() => page.evaluate(() => navigator.serviceWorker?.ready.then((r) => !!r.active)), "service worker");
  await page.goto(`${base}/leave/employee/?id=${empId}`); // saves the leave account for offline use
  await page.getByTestId("balance-el").waitFor();
  await page.goto(`${base}/sync/`);
  await page.getByTestId("device-changes").getByRole("button").first().click(); // sync now
  const counts = await waitFor(async () => {
    const c = await deviceCounts();
    return c.employees >= 1 ? c : null;
  }, "device copy");
  assert.deepEqual(counts.sensitive, [], "sensitive values must be masked on the device");

  step("offline: the shell loads from the service worker and lists show device data");
  await context.setOffline(true);
  await page.goto(`${base}/employees/`);
  await page.getByTestId("offline-banner").waitFor();
  await page.getByText("ઓનલાઇન શિક્ષક").first().waitFor();
  await page.getByTestId("sync-pill").getByText("ઓફલાઇન").waitFor();
  await shot("01-employees");

  step("offline: create an employee (outbox, pending, sensitive fields disabled)");
  await page.goto(`${base}/employees/edit/`);
  assert.ok(await page.getByLabel("આધાર નંબર").isDisabled(), "Aadhaar is entered online only");
  await page.getByLabel("નામ (ગુજરાતી)").fill("ઓફલાઇન શિક્ષક");
  await page.getByLabel("નામ (અંગ્રેજી)").fill("Offline Teacher");
  await page.getByRole("button", { name: "સાચવો" }).click();
  await page.waitForURL("**/employees/view/**");
  const newId = new URL(page.url()).searchParams.get("id");
  await page.getByTestId("sync-pending").first().waitFor();
  await page.getByTestId("sync-pending-count").waitFor();
  await shot("02-offline-employee");

  step("offline: leave account from the device, apply for leave");
  await page.goto(`${base}/leave/employee/?id=${empId}`);
  await page.getByTestId("offline-banner").waitFor();
  await page.getByTestId("apply-leave").click();
  await page.getByTestId("leave-type").selectOption("el");
  await page.getByTestId("leave-from").fill("2025-04-07");
  await page.getByTestId("leave-to").fill("2025-04-08");
  await page.getByTestId("leave-days").fill("2");
  await page.getByTestId("submit-leave").click();
  await page.getByTestId("sync-pending").first().waitFor();
  await shot("03-offline-leave");

  step("offline: inward register entry gets a provisional number");
  await page.goto(`${base}/registers/`);
  await page.getByRole("button", { name: "ઉમેરો" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.locator("input").nth(1).fill("District Education Office");
  await dialog.locator("textarea").first().fill("Circular on enrolment drive");
  await dialog.getByRole("button", { name: "સાચવો" }).click();
  await page.getByTestId("provisional-number").first().waitFor();
  await shot("04-provisional");
  assert.equal((await deviceCounts()).outbox, 3);

  step("back online: pushed, confirmed by the server, numbers assigned");
  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await waitFor(async () => (await deviceCounts()).outbox === 0, "outbox to drain", 30_000);
  const created = await apiCall(`/data/employees/${newId}`);
  assert.equal(created.status, 200);
  assert.equal(created.json.name_en, "Offline Teacher");
  const apps = await apiCall(`/leave/applications?employee_id=${empId}`);
  assert.equal(apps.json.length, 1);
  await page.reload();
  await page.getByRole("button", { name: "ઉમેરો" }).waitFor();
  assert.equal(await page.getByTestId("provisional-number").count(), 0);
  await shot("05-synced");

  step("sign out wipes the device copy");
  await page.getByRole("button", { name: "લૉગઆઉટ" }).click();
  await page.waitForURL("**/login/");
  const after = await deviceCounts();
  assert.equal(after.records, 0);
  assert.equal(after.outbox, 0);

  assert.deepEqual(errors, [], `page errors: ${errors.join("; ")}`);
  console.log("offline e2e passed");
} finally {
  await browser.close();
  server?.close();
}
