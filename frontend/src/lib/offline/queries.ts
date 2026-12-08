// Query helpers shared by the pages that work offline (employees, leave, students,
// correspondence). Each answers from the server when it can and from the device copy
// when the network is down, in the same shape.

import { api } from "@/lib/api";

import { type LocalRow, localRow, localRows, type Offlineable, withFallback, withLocal } from "./index";

/** One employee; the same query key is used by the profile, edit and leave pages. */
export function employeeQuery(id: string | null) {
  return {
    queryKey: ["employee", id],
    queryFn: () =>
      withFallback<LocalRow<any>>(
        async () => (await withLocal("employee", [await api(`/data/employees/${id}`)]))[0],
        () => localRow("employee", id!),
        { localOnNotFound: true }, // created on this device, not yet on the server
      ),
    enabled: !!id,
  };
}

export type ServiceBook = { events: any[] };

/** Service book of one employee (approved and pending entries, oldest first). */
export function serviceBookFallback(employeeId: string) {
  return async (): Promise<ServiceBook | null> => {
    const events = (await localRows("service_event"))
      .filter((e) => e.employee_id === employeeId)
      .sort((a, b) => String(a.effective_date).localeCompare(String(b.effective_date)));
    return { events };
  };
}

/** Leave applications and adjustments of one employee from the device copy. */
export async function localLeave(employeeId: string) {
  const [apps, adjs] = await Promise.all([localRows("leave_application"), localRows("leave_adjustment")]);
  const mine = (rows: LocalRow[]) => rows.filter((r) => r.employee_id === employeeId);
  return {
    applications: mine(apps).sort((a, b) => String(b.from_date).localeCompare(String(a.from_date))),
    adjustments: mine(adjs).sort((a, b) => String(a.on_date).localeCompare(String(b.on_date))),
  };
}

/** Leave types of the newest approved policy on the device (labels when offline). */
export async function localLeaveTypes() {
  const policies = (await localRows("leave_policy"))
    .filter((p) => p.status === "approved")
    .sort((a, b) => String(b.effective_from).localeCompare(String(a.effective_from)) || (b.policy_version ?? 0) - (a.policy_version ?? 0));
  const p = policies[0];
  return p ? { policy: { name_en: p.name_en, name_gu: p.name_gu, version: p.policy_version }, types: (p.definition?.types ?? []) as any[] } : null;
}

export type { Offlineable };
