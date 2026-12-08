// Subscription & billing (Part 20): types and the Razorpay checkout loader.
import { api } from "@/lib/api";

export type BillingState = "trial" | "active" | "grace" | "expired" | "suspended" | "cancelled" | "none";

export type Plan = {
  key: string;
  name_en: string;
  name_gu: string | null;
  price_monthly_inr: string;
  price_yearly_inr: string;
  limits: Record<string, number>;
  features: string[];
};

export type Summary = {
  subscription: {
    plan_key: string | null;
    plan_name_en: string | null;
    plan_name_gu: string | null;
    status: string | null;
    billing_cycle: string | null;
    current_period_end: string | null;
    credit_inr: string;
    suspended_reason: string | null;
    state: BillingState;
    writes_allowed: boolean;
    days_left: number | null;
    grace_until: string | null;
  };
  limits: Record<string, number>;
  usage: Record<string, number>;
  usage_scope_note: string;
  plans: Plan[];
  payment: { provider: "razorpay" | "manual"; razorpay_key_id: string | null; manual_instructions: string };
  grace_days: number;
  notice_en: string;
  notice_gu: string;
};

export type Quote = {
  kind: string;
  plan_key: string;
  plan_name: string;
  billing_cycle: string;
  price: string;
  credit_applied: string;
  taxable_value: string;
  intra_state: boolean;
  cgst_rate: string;
  cgst: string;
  sgst_rate: string;
  sgst: string;
  igst_rate: string;
  igst: string;
  total: string;
  period_start: string;
  period_end: string;
};

export type Invoice = {
  id: string;
  doc_type: "invoice" | "credit_note";
  number: string;
  issue_date: string;
  status: "issued" | "cancelled";
  plan_name: string;
  billing_cycle: string;
  total: string;
};

export type Payment = {
  id: string;
  provider: string;
  status: string;
  plan_key: string;
  billing_cycle: string;
  amount_inr: string;
  method: string | null;
  reference: string | null;
  created_at: string;
};

export type Profile = { legal_name: string; gstin: string | null; state_code: string; address: string | null; email: string | null };

export type CheckoutResult =
  | { status: "paid" }
  | {
      status: "created";
      payment_id: string;
      razorpay: { key: string; order_id: string; amount: number; currency: string; name: string; description: string };
    };

export type RazorpayResponse = { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string };

type RazorpayCtor = new (opts: Record<string, unknown>) => { open: () => void; on: (ev: string, cb: (r: unknown) => void) => void };

const CHECKOUT_SRC = "https://checkout.razorpay.com/v1/checkout.js";
let loading: Promise<RazorpayCtor> | null = null;

/** Load Razorpay's checkout script on demand (only when the server says Razorpay is configured). */
export function loadRazorpay(): Promise<RazorpayCtor> {
  const w = window as unknown as { Razorpay?: RazorpayCtor };
  if (w.Razorpay) return Promise.resolve(w.Razorpay);
  loading ??= new Promise<RazorpayCtor>((resolve, reject) => {
    const s = document.createElement("script");
    s.src = CHECKOUT_SRC;
    s.async = true;
    s.onload = () => (w.Razorpay ? resolve(w.Razorpay) : reject(new Error("Razorpay unavailable")));
    s.onerror = () => {
      loading = null;
      reject(new Error("Could not load Razorpay checkout"));
    };
    document.body.appendChild(s);
  });
  return loading;
}

/** Open the checkout; resolves with Razorpay's response, which the server must verify. */
export async function payWithRazorpay(order: Extract<CheckoutResult, { status: "created" }>["razorpay"]): Promise<RazorpayResponse> {
  const Razorpay = await loadRazorpay();
  return new Promise((resolve, reject) => {
    const rz = new Razorpay({
      key: order.key,
      order_id: order.order_id,
      amount: order.amount,
      currency: order.currency,
      name: order.name,
      description: order.description,
      handler: (r: RazorpayResponse) => resolve(r),
      modal: { ondismiss: () => reject(new Error("dismissed")) },
    });
    rz.on("payment.failed", () => reject(new Error("failed")));
    rz.open();
  });
}

export async function downloadInvoice(inv: Invoice) {
  const r = await api<Response>(`/billing/invoices/${inv.id}/download`, { query: { format: "pdf" }, raw: true });
  const isPdf = (r.headers.get("content-type") ?? "").includes("pdf");
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  if (isPdf) {
    const a = document.createElement("a");
    a.href = url;
    a.download = `${inv.number.replaceAll("/", "-")}.pdf`;
    a.click();
  } else {
    window.open(url, "_blank", "noopener"); // printable HTML when the server cannot make PDFs
  }
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

/** Format a decimal string from the server as ₹1,23,456.78 without going through floats. */
export function inr(v: string | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const neg = v.startsWith("-");
  const [int, frac = ""] = (neg ? v.slice(1) : v).split(".");
  const last3 = int.slice(-3);
  const rest = int.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return `${neg ? "-" : ""}₹${rest ? `${rest},${last3}` : last3}.${(frac + "00").slice(0, 2)}`;
}
