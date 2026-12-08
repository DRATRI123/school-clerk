// End-to-end smoke test: register → employee → formula → form builder (drag,
// formula, live preview, save) → sync/audit/settings, in Gujarati.
// Needs the backend on API_URL (default :8000) and `npm run build` done.
//   SHOTS=/some/dir  saves a screenshot of every step.
//   BASE_URL=http://127.0.0.1:8765  runs against the one-click launcher instead.
import assert from "node:assert/strict";
import { createRequire } from "node:module";

import { startServer } from "./serve.mjs";

// CommonJS resolution also finds a globally installed Playwright (CI images, this dev box)
const { chromium } = createRequire(import.meta.url)("playwright");

const port = Number(process.env.PORT ?? 3000);
// BASE_URL=http://127.0.0.1:8765 tests an app already serving the web app itself (one-click launcher)
const external = process.env.BASE_URL?.replace(/\/$/, "");
const base = external ?? `http://127.0.0.1:${port}`;
const shots = process.env.SHOTS;
const server = external ? null : await startServer();
const browser = await chromium.launch(process.env.CHROMIUM ? { executablePath: process.env.CHROMIUM } : {});
const page = await browser.newPage({ viewport: { width: 1440, height: 950 } });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
const shot = async (name) => shots && page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
const step = (s) => console.log("•", s);

try {
  step("register");
  await page.goto(`${base}/register/`);
  const email = `clerk${Date.now()}@schoolclerk.in`;
  await page.getByLabel("પૂરું નામ").fill("રમેશ પટેલ");
  await page.getByLabel("ઇમેઇલ").fill(email);
  await page.getByLabel("પાસવર્ડ").fill("Str0ng-passw0rd!");
  await page.getByLabel("શાળા / સંસ્થાનું નામ").fill("શ્રી સરસ્વતી પ્રાથમિક શાળા");
  await page.getByRole("button", { name: "ખાતું બનાવો" }).click();
  await page.waitForURL("**/dashboard/");
  await shot("01-dashboard");

  step("create employee");
  await page.goto(`${base}/employees/edit/`);
  await page.getByLabel("નામ (ગુજરાતી)").fill("સુરેશ મહેતા");
  await page.getByLabel("નામ (અંગ્રેજી)").fill("Suresh Mehta");
  await page.getByLabel("જન્મ તારીખ").fill("1968-03-14");
  await page.getByLabel("નિમણૂક તારીખ").fill("1995-07-01");
  await page.getByLabel("હોદ્દો").fill("મદદનીશ શિક્ષક");
  await page.getByLabel("મૂળ પગાર (₹)").fill("56100");
  await page.getByRole("button", { name: "સાચવો" }).click();
  await page.waitForURL("**/employees/view/**");
  await page.getByText("સુરેશ મહેતા").first().waitFor();
  await shot("02-employee");

  const employeeUrl = page.url();

  step("pension: import sample rule pack, approve, open case");
  await page.goto(`${base}/pension/`);
  await page.getByRole("tab", { name: "નિયમ-સંગ્રહ" }).click();
  await page.getByTestId("import-sample").click();
  await page.waitForURL("**/pension/pack/?id=*");
  await page.getByText("ડ્રાફ્ટ નિયમ-સંગ્રહ").first().waitFor();
  await page.getByTestId("try-pack").waitFor();
  await page.getByTestId("approve-pack").click();
  await page.getByRole("dialog").locator("textarea").fill("Checked against GCS (Pension) Rules 2002 — e2e");
  await page.getByTestId("confirm-approve").click();
  await page.getByText("Checked against GCS").waitFor();
  await shot("09-rule-pack");
  await page.goto(employeeUrl);
  await page.getByRole("button", { name: "પેન્શન કેસ શરૂ કરો" }).click();
  await page.waitForURL("**/pension/case/?id=*");
  await page.getByTestId("input-da_percent").fill("58");
  await page.getByTestId("save-inputs").click();
  await page.getByTestId("value-pension").getByText("28,050").waitFor();
  assert.equal(await page.getByTestId("value-retirement_date").innerText(), "31/03/2026");
  step("pension: override with reason recalculates");
  await page.getByTestId("row-qualifying_months").locator("xpath=..").getByRole("button", { name: "હાથથી બદલો" }).click();
  await page.getByRole("dialog").locator("input").fill("120");
  await page.getByRole("dialog").locator("textarea").fill("Verified service book total");
  await page.getByRole("dialog").getByRole("button", { name: "સાચવો" }).click();
  await page.getByTestId("value-pension").getByText("14,025").waitFor();
  await shot("10-pension-case");
  await page.goto(`${base}/pension/`);
  await page.getByRole("tab", { name: "પેન્શન કેસ" }).click();
  await page.locator("main").getByText("સુરેશ મહેતા").waitFor();

  step("leave: import + approve policy, opening balance, apply, approve");
  await page.goto(`${base}/leave/`);
  await page.getByRole("tab", { name: "રજા નીતિ" }).click();
  await page.getByTestId("import-leave-sample").click();
  await page.getByTestId("approve-leave-policy").click();
  await page.getByRole("dialog").locator("textarea").fill("Checked against GCS (Leave) Rules — e2e");
  await page.getByTestId("confirm-approve-leave").click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  await page.goto(employeeUrl.replace("/employees/view/", "/leave/employee/"));
  await page.getByTestId("balance-el").waitFor();
  const initial = (await page.getByTestId("balance-el").innerText()).trim();
  const changedFrom = (v) =>
    page.waitForFunction(([v]) => document.querySelector('[data-testid="balance-el"]')?.textContent.trim() !== v, [v]);
  await page.getByRole("button", { name: "શરૂઆતની બાકી" }).click();
  await page.getByTestId("adj-date").fill("2024-01-01");
  await page.getByTestId("adj-days").fill("120");
  await page.getByTestId("adj-reason").fill("Carried from paper service book");
  await page.getByTestId("save-adj").click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  await changedFrom(initial);
  const before = Number((await page.getByTestId("balance-el").innerText()).trim());
  await page.getByTestId("apply-leave").click();
  await page.getByTestId("leave-from").fill("2025-05-05");
  await page.getByTestId("leave-to").fill("2025-05-14");
  await page.getByTestId("submit-leave").click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  await page.getByTestId("approve-leave").click();
  await page.getByTestId("approve-leave").waitFor({ state: "detached" });
  await changedFrom(String(before));
  const after = Number((await page.getByTestId("balance-el").innerText()).trim());
  if (before - after !== 10) throw new Error(`EL balance ${before} -> ${after}, expected -10`);
  await shot("11-leave-account");
  await page.goto(employeeUrl);
  await page.getByRole("tab", { name: "સેવાપોથી" }).click();
  await page.locator("main").getByText("05/05/2025").first().waitFor();
  await page.locator("main").getByText("રજા", { exact: true }).first().waitFor();

  step("formula playground");
  await page.goto(`${base}/formulas/`);
  await page.getByTestId("formula-result").waitFor();
  assert.equal(await page.getByTestId("formula-result").innerText(), "Eligible for review");
  await shot("03-formulas");

  step("form builder: drag fields, formula, live preview");
  await page.goto(`${base}/forms/builder/`);
  const drag = async (type) => {
    const src = page.getByTestId(`palette-${type}`);
    const dst = page.getByTestId("canvas");
    const a = await src.boundingBox();
    const b = await dst.boundingBox();
    await page.mouse.move(a.x + 20, a.y + a.height / 2);
    await page.mouse.down();
    await page.mouse.move(a.x + 40, a.y + a.height / 2, { steps: 4 });
    await page.mouse.move(b.x + b.width / 2, b.y + b.height - 20, { steps: 12 });
    await page.mouse.up();
  };
  await drag("currency");
  await page.getByTestId("canvas-currency_1").waitFor();
  await page.getByTestId("properties").getByLabel("ફીલ્ડ કી").fill("basic");
  await drag("formula");
  await page.getByTestId("canvas-formula_2").waitFor();
  await page.getByTestId("properties").getByLabel("ફીલ્ડ કી").fill("da");
  const formula = page.getByTestId("properties").getByRole("textbox", { name: "ફોર્મ્યુલા" }).first();
  await formula.fill("ROUND(PERCENT(basic, 58), 0)");
  await page.getByText("ફોર્મ્યુલા માન્ય છે").first().waitFor();
  await page.getByRole("tab", { name: "જીવંત પૂર્વાવલોકન" }).click();
  await page.getByTestId("form-preview").locator("input").first().fill("56100");
  await page.getByTestId("form-preview").getByText("32538").waitFor();
  await shot("04-builder");
  await page.getByTestId("save-form").click();
  await page.waitForURL("**/forms/builder/?id=*");
  await page.goto(`${base}/forms/`);
  await page.getByText("new_form").waitFor();

  step("reopen saved form");
  await page.getByRole("button", { name: "બિલ્ડરમાં ખોલો" }).click();
  await page.getByTestId("canvas-da").waitFor();

  for (const [p, text, name] of [
    ["sync", "કોઈ બાકી સંઘર્ષ નથી", "05-sync"],
    ["audit", "employee.write", "06-audit"],
    ["settings", "દ્વિ-સ્તરીય પ્રમાણીકરણ", "07-settings"],
    ["documents", "જારી કરેલા દસ્તાવેજો", "08-documents"],
  ]) {
    step(p);
    await page.goto(`${base}/${p}/`);
    await page.locator("main").getByText(text).first().waitFor();
    await shot(name);
  }

  for (const [p, text, name] of [
    ["salary", "પગાર", "12-salary"],
    ["students", "વિદ્યાર્થીઓ", "13-students"],
    ["students/gr", "જનરલ રજીસ્ટર", "14-gr-register"],
    ["students/attendance", "હાજરી", "15-attendance"],
    ["registers", "રજીસ્ટરો", "16-registers"],
    ["reports", "અહેવાલ", "17-reports"],
    ["reports/builder", "અહેવાલ", "18-report-builder"],
    ["files", "ફાઇલો", "19-files"],
    ["workflow", "વર્કફ્લો", "20-workflow"],
    ["students/promotion", "વાર્ષિક વર્ગ બઢતી", "21-promotion"],
  ]) {
    step(`module page: ${p}`);
    await page.goto(`${base}/${p}/`);
    await page.locator("main h1").getByText(text).first().waitFor();
    await shot(name);
  }

  async function workflowLeaveStep() {
    step("workflow: sample leave workflow decides leave through a task");
    await page.goto(`${base}/workflow/`);
    await page.getByRole("tab", { name: "વર્કફ્લો વ્યાખ્યાઓ" }).click();
    await page.getByRole("button", { name: "નમૂના વર્કફ્લો આયાત કરો (ડ્રાફ્ટ)" }).click();
    await page.getByRole("link", { name: "રજા અરજી મંજૂરી (નમૂનો)" }).click();
    await page.getByRole("button", { name: "વર્કફ્લો મંજૂર કરો" }).click();
    await page.getByRole("dialog").locator("textarea").fill("Checked delegation of powers — e2e");
    await page.getByRole("dialog").getByRole("button", { name: "મંજૂર કરો" }).click();
    await page.getByRole("dialog").waitFor({ state: "detached" });
    await page.goto(employeeUrl.replace("/employees/view/", "/leave/employee/"));
    await page.getByTestId("apply-leave").click();
    await page.getByTestId("leave-from").fill("2025-06-02");
    await page.getByTestId("leave-to").fill("2025-06-04");
    await page.getByTestId("submit-leave").click();
    await page.getByRole("dialog").waitFor({ state: "detached" });
    await page.getByTestId("workflow-task-link").first().click();
    await page.getByTestId("wf-approve").click();
    await page.getByTestId("wf-approve").waitFor({ state: "detached" });
    await page.goto(employeeUrl.replace("/employees/view/", "/leave/employee/"));
    await page.getByText("વર્કફ્લો મંજૂર").first().waitFor();
    assert.equal(await page.getByTestId("workflow-task-link").count(), 0);
    assert.equal(await page.getByTestId("approve-leave").count(), 0);
    await shot("21-leave-workflow");
  }
  await workflowLeaveStep();

  step("english + dark mode");
  await page.goto(`${base}/dashboard/`);
  await page.getByRole("button", { name: "English" }).click();
  await page.getByText("Dashboard").first().waitFor();

  assert.deepEqual(errors, [], "no uncaught page errors");
  console.log("SMOKE OK");
} catch (e) {
  await shot("failure");
  console.error("SMOKE FAILED:", e.message, errors);
  process.exitCode = 1;
} finally {
  await browser.close();
  server?.close();
}
