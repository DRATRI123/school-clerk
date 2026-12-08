"""SaaS billing: Razorpay signature/webhook (fake transport, no network), manual payments,
GST invoices, credit notes, subscription lifecycle, reminders, tenant isolation."""

import datetime as dt
import hashlib
import hmac
import json
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.billing import service as bs
from app.billing.providers import ManualProvider, RazorpayProvider
from app.billing.reminders import due_threshold, send_renewal_reminders
from app.core.db import utcnow
from app.main import create_app
from app.models import (
    Invoice,
    InvoiceImmutable,
    Payment,
    Subscription,
    SubscriptionStatus,
    User,
)

from .conftest import make_settings, register

KEY_ID, KEY_SECRET, WH_SECRET = "rzp_test_key", "test_key_secret", "test_webhook_secret"


class FakeRazorpay:
    """In-memory Razorpay API: POST /v1/orders, GET /v1/payments/{id}."""

    def __init__(self):
        self.orders: dict = {}
        self.payments: dict = {}
        self.calls: list = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        assert request.headers["authorization"].startswith("Basic ")
        if request.method == "POST" and request.url.path == "/v1/orders":
            body = json.loads(request.content)
            oid = f"order_{uuid.uuid4().hex[:14]}"
            self.orders[oid] = {"id": oid, "entity": "order", "status": "created", **body}
            return httpx.Response(200, json=self.orders[oid])
        if request.method == "GET" and request.url.path.startswith("/v1/payments/"):
            pid = request.url.path.rsplit("/", 1)[1]
            if pid not in self.payments:
                return httpx.Response(400, json={"error": {"description": "The id provided does not exist"}})
            return httpx.Response(200, json=self.payments[pid])
        return httpx.Response(404, json={"error": {"description": "not found"}})

    def pay(self, order_id: str, status="captured") -> str:
        pid = f"pay_{uuid.uuid4().hex[:14]}"
        o = self.orders[order_id]
        self.payments[pid] = {"id": pid, "order_id": order_id, "amount": o["amount"], "status": status, "method": "upi"}
        return pid


def sign(order_id, payment_id, secret=KEY_SECRET):
    return hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def fake():
    return FakeRazorpay()


@pytest.fixture
def rz_client(tmp_path, fake):
    app = create_app(
        make_settings(
            tmp_path,
            razorpay_key_id=KEY_ID,
            razorpay_key_secret=KEY_SECRET,
            razorpay_webhook_secret=WH_SECRET,
            billing_seller_gstin="24AAAAA0000A1Z5",
        )
    )
    app.state.payment_transport = httpx.MockTransport(fake.handler)
    with TestClient(app) as c:
        yield c


def make_admin(client, email=None) -> dict:
    acc = register(client, email=email, org="Product Owner")
    with client.app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        s.get(User, uuid.UUID(acc.user_id)).is_platform_admin = True
        s.commit()
    return {"Authorization": f"Bearer {acc.token}"}


def set_sub(client, tenant_id, **fields):
    with client.app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        sub = s.scalars(select(Subscription).where(Subscription.tenant_id == uuid.UUID(tenant_id))).one()
        for k, v in fields.items():
            setattr(sub, k, v)
        s.commit()


def get_sub(client, tenant_id) -> Subscription:
    with client.app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        return s.scalars(select(Subscription).where(Subscription.tenant_id == uuid.UUID(tenant_id))).one()


# ------------------------------------------------------------- providers ----
def test_payment_signature_good_and_bad():
    rp = RazorpayProvider(KEY_ID, KEY_SECRET, WH_SECRET)
    good = sign("order_A", "pay_B")
    assert rp.verify_payment_signature("order_A", "pay_B", good)
    assert not rp.verify_payment_signature("order_A", "pay_C", good)
    assert not rp.verify_payment_signature("order_A", "pay_B", sign("order_A", "pay_B", "wrong"))
    assert not rp.verify_payment_signature("order_A", "pay_B", "")
    body = b'{"event":"payment.captured"}'
    wh = hmac.new(WH_SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert rp.verify_webhook(body, wh)
    assert not rp.verify_webhook(body + b" ", wh)
    # Unconfigured gateway is disabled; manual never self-verifies.
    assert not RazorpayProvider(None, None).enabled
    assert not ManualProvider().verify_payment_signature("a", "b", good)


def test_razorpay_checkout_verify_activates_and_rejects_bad_signature(rz_client, fake):
    owner = register(rz_client)
    r = owner.post("/api/v1/billing/checkout", json={"plan_key": "single_school", "billing_cycle": "yearly"})
    assert r.status_code == 200, r.text
    co = r.json()
    order_id = co["razorpay"]["order_id"]
    # Intra-state (Gujarat seller, Gujarat buyer by default): 9999 + 9% + 9%.
    assert co["quote"]["cgst"] == "899.91" and co["quote"]["igst"] == "0.00" and co["quote"]["total"] == "11798.82"
    assert co["razorpay"]["amount"] == 1179882
    pid = fake.pay(order_id)
    bad = owner.post(
        "/api/v1/billing/razorpay/verify",
        json={"razorpay_order_id": order_id, "razorpay_payment_id": pid, "razorpay_signature": "0" * 64},
    )
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_signature"
    assert get_sub(rz_client, owner.tenant_id).status == SubscriptionStatus.trial
    ok = owner.post(
        "/api/v1/billing/razorpay/verify",
        json={"razorpay_order_id": order_id, "razorpay_payment_id": pid, "razorpay_signature": sign(order_id, pid)},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "paid"
    assert ok.json()["invoice"]["number"].startswith("SCP/")
    sub = get_sub(rz_client, owner.tenant_id)
    assert sub.status == SubscriptionStatus.active and sub.plan_key == "single_school"
    # Verifying again is idempotent: still one invoice.
    again = owner.post(
        "/api/v1/billing/razorpay/verify",
        json={"razorpay_order_id": order_id, "razorpay_payment_id": pid, "razorpay_signature": sign(order_id, pid)},
    )
    assert again.json()["status"] == "paid"
    assert len(owner.get("/api/v1/billing/invoices").json()) == 1


def test_webhook_signature_and_idempotency(rz_client, fake):
    owner = register(rz_client)
    co = owner.post("/api/v1/billing/checkout", json={"plan_key": "individual", "billing_cycle": "yearly"}).json()
    order_id = co["razorpay"]["order_id"]
    pid = fake.pay(order_id)
    payload = {
        "event": "payment.captured",
        "payload": {"payment": {"entity": fake.payments[pid]}},
    }
    body = json.dumps(payload).encode()
    sig = hmac.new(WH_SECRET.encode(), body, hashlib.sha256).hexdigest()
    url = "/api/v1/billing/webhooks/razorpay"
    bad = rz_client.post(url, content=body, headers={"X-Razorpay-Signature": "f" * 64, "X-Razorpay-Event-Id": "e1"})
    assert bad.status_code == 400
    r1 = rz_client.post(url, content=body, headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": "evt_1"})
    assert r1.status_code == 200 and r1.json()["status"] == "activated"
    r2 = rz_client.post(url, content=body, headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": "evt_1"})
    assert r2.json()["status"] == "duplicate"
    # A different delivery (order.paid) for the same payment does not activate twice.
    r3 = rz_client.post(url, content=body, headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": "evt_2"})
    assert r3.json()["status"] == "already_paid"
    # The browser callback arriving after the webhook is also a no-op.
    v = owner.post(
        "/api/v1/billing/razorpay/verify",
        json={"razorpay_order_id": order_id, "razorpay_payment_id": pid, "razorpay_signature": sign(order_id, pid)},
    )
    assert v.json()["status"] == "paid"
    invs = owner.get("/api/v1/billing/invoices").json()
    assert len(invs) == 1
    first_end = get_sub(rz_client, owner.tenant_id).current_period_end
    assert bs.ist_date(first_end) > dt.date.today() + dt.timedelta(days=360)


def test_checkout_without_gateway_points_to_manual(client):
    owner = register(client)
    r = owner.post("/api/v1/billing/checkout", json={"plan_key": "individual"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "gateway_not_configured"
    s = owner.get("/api/v1/billing/summary").json()
    assert s["payment"]["provider"] == "manual" and s["payment"]["razorpay_key_id"] is None
    assert s["subscription"]["state"] == "trial" and s["usage"]["users"] == 1


def test_manual_payment_maker_checker_confirm(client):
    owner = register(client)
    admin1 = make_admin(client)
    admin2 = make_admin(client)
    q = owner.get("/api/v1/billing/quote", params={"plan_key": "individual", "billing_cycle": "yearly"}).json()
    body = {
        "tenant_id": owner.tenant_id,
        "plan_key": "individual",
        "billing_cycle": "yearly",
        "method": "bank_transfer",
        "reference": "UTR123456789",
        "paid_on": "2026-12-01",
        "amount_inr": "100.00",
    }
    wrong = client.post("/api/v1/platform/billing/manual-payments", headers=admin1, json=body)
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "amount_mismatch"
    body["amount_inr"] = q["total"]
    p = client.post("/api/v1/platform/billing/manual-payments", headers=admin1, json=body)
    assert p.status_code == 201, p.text
    pid = p.json()["id"]
    dup = client.post("/api/v1/platform/billing/manual-payments", headers=admin1, json=body)
    assert dup.json()["error"]["code"] == "duplicate_reference"
    # The recording admin cannot confirm alone; the customer cannot reach /platform.
    same = client.post(f"/api/v1/platform/billing/payments/{pid}/confirm", headers=admin1, json={})
    assert same.status_code == 400 and same.json()["error"]["code"] == "maker_checker"
    assert owner.post(f"/api/v1/platform/billing/payments/{pid}/confirm", json={}).status_code == 403
    assert get_sub(client, owner.tenant_id).status == SubscriptionStatus.trial
    ok = client.post(f"/api/v1/platform/billing/payments/{pid}/confirm", headers=admin2, json={})
    assert ok.status_code == 200, ok.text
    assert get_sub(client, owner.tenant_id).plan_key == "individual"
    again = client.post(f"/api/v1/platform/billing/payments/{pid}/confirm", headers=admin2, json={})
    assert again.json()["status"] == "paid"
    assert len(owner.get("/api/v1/billing/invoices").json()) == 1


# --------------------------------------------------------------- invoices ---
def test_financial_year_and_numbering_per_fy(client):
    assert bs.financial_year(dt.date(2027, 3, 31)) == "2026-27"
    assert bs.financial_year(dt.date(2027, 4, 1)) == "2027-28"
    owner = register(client)
    settings = client.app.state.settings
    with client.app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        from app.models import Tenant

        tenant = s.get(Tenant, uuid.UUID(owner.tenant_id))
        numbers = []
        for when in (
            dt.datetime(2027, 3, 30, 6, tzinfo=dt.UTC),
            dt.datetime(2027, 3, 31, 6, tzinfo=dt.UTC),
            dt.datetime(2027, 4, 1, 6, tzinfo=dt.UTC),
        ):
            q = bs.make_quote(s, tenant, bs.get_plan(s, "individual"), "monthly", settings, now=when)
            p = bs.new_payment(s, tenant, q, provider="manual", status="pending")
            numbers.append(bs.activate_payment(s, p, actor_id=None, settings=settings, now=when).number)
        s.commit()
    assert numbers == ["SCP/2026-27/00001", "SCP/2026-27/00002", "SCP/2027-28/00001"]


def test_cgst_sgst_vs_igst_and_amount_in_words():
    intra = bs.compute_tax(Decimal("999"), "24", "24")
    assert (intra["cgst"], intra["sgst"], intra["igst"], intra["total"]) == (
        Decimal("89.91"),
        Decimal("89.91"),
        Decimal("0.00"),
        Decimal("1178.82"),
    )
    inter = bs.compute_tax(Decimal("999"), "24", "27")
    assert (inter["cgst"], inter["igst"], inter["total"]) == (Decimal("0.00"), Decimal("179.82"), Decimal("1178.82"))
    from app.documents.formatting import rupees_in_words

    assert (
        rupees_in_words(Decimal("1178.82")) == "Rupees One Thousand One Hundred Seventy-Eight and Eighty-Two Paise Only"
    )
    assert bs.amount_in_words_gu(Decimal("1180")) == "રૂપિયા એક હજાર એકસો એંસી પૂરા"


def test_buyer_in_other_state_gets_igst_invoice(client):
    owner = register(client)
    r = owner.client.put(
        "/api/v1/billing/profile",
        headers=owner.headers,
        json={"legal_name": "Pune School Trust", "gstin": "27AAAAA0000A1Z5", "state_code": "27"},
    )
    assert r.status_code == 200, r.text
    mismatch = owner.client.put(
        "/api/v1/billing/profile",
        headers=owner.headers,
        json={"legal_name": "X Trust", "gstin": "27AAAAA0000A1Z5", "state_code": "24"},
    )
    assert mismatch.status_code == 400
    q = owner.get("/api/v1/billing/quote", params={"plan_key": "individual"}).json()
    assert q["igst"] == "179.82" and q["cgst"] == "0.00" and not q["intra_state"]


def test_invoice_immutable_and_credit_note(client):
    owner = register(client)
    admin1, admin2 = make_admin(client), make_admin(client)
    q = owner.get("/api/v1/billing/quote", params={"plan_key": "individual"}).json()
    p = owner.post(
        "/api/v1/billing/manual-payments",
        json={"plan_key": "individual", "method": "upi", "reference": "UPI-778899", "paid_on": "2026-12-05"},
    ).json()
    assert p["status"] == "pending" and p["amount_inr"] == q["total"]
    inv = client.post(f"/api/v1/platform/billing/payments/{p['id']}/confirm", headers=admin1, json={}).json()["invoice"]
    with client.app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        row = s.get(Invoice, uuid.UUID(inv["id"]))
        row.total = Decimal("1.00")
        with pytest.raises(InvoiceImmutable):
            s.flush()
        s.rollback()
        row = s.get(Invoice, uuid.UUID(inv["id"]))
        s.delete(row)
        with pytest.raises(InvoiceImmutable):
            s.flush()
        s.rollback()
    cn = client.post(
        f"/api/v1/platform/billing/invoices/{inv['id']}/credit-note",
        headers=admin2,
        json={"reason": "duplicate payment"},
    )
    assert cn.status_code == 201, cn.text
    cn = cn.json()
    assert cn["doc_type"] == "credit_note" and cn["number"].startswith("SCP-CN/") and cn["total"] == inv["total"]
    assert cn["original_invoice_id"] == inv["id"]
    twice = client.post(
        f"/api/v1/platform/billing/invoices/{inv['id']}/credit-note", headers=admin2, json={"reason": "again"}
    )
    assert twice.json()["error"]["code"] == "already_cancelled"
    rows = {i["id"]: i for i in owner.get("/api/v1/billing/invoices").json()}
    assert rows[inv["id"]]["status"] == "cancelled" and rows[inv["id"]]["total"] == inv["total"]
    html = owner.get(f"/api/v1/billing/invoices/{cn['id']}/download", params={"format": "html"})
    assert html.status_code == 200 and "Credit Note" in html.text and inv["number"] in html.text


# -------------------------------------------------------------- lifecycle ---
def test_expiry_blocks_writes_but_allows_reads_and_export(client):
    owner = register(client)
    assert owner.post("/api/v1/data/schools", json={"fields": {"name_en": "A"}}).status_code == 201
    set_sub(client, owner.tenant_id, current_period_end=utcnow() - dt.timedelta(days=2))
    st = owner.get("/api/v1/billing/status").json()
    assert st["state"] == "grace" and not st["writes_allowed"]
    r = owner.post("/api/v1/data/schools", json={"fields": {"name_en": "B"}})
    assert r.status_code == 402 and r.json()["error"]["code"] == "subscription_expired"
    assert owner.post("/api/v1/sync/push", json={"changes": []}).status_code == 402
    assert owner.get("/api/v1/data/schools").status_code == 200
    exp = owner.post(
        "/api/v1/reports/export",
        json={"query": {"entity": "school", "columns": [{"field": "name_en"}]}, "format": "html", "lang": "en"},
    )
    assert exp.status_code == 200, exp.text
    assert owner.get("/api/v1/billing/summary").status_code == 200
    # Whole-workspace export and DPDP requests (a legal duty) stay open.
    assert owner.get("/api/v1/portability/export").status_code == 200
    assert owner.post("/api/v1/dpdp/requests", json={}).status_code != 402
    # Billing writes stay open so the customer can renew.
    assert (
        owner.post(
            "/api/v1/billing/manual-payments",
            json={"plan_key": "individual", "method": "cheque", "reference": "CHQ-001122", "paid_on": "2026-12-05"},
        ).status_code
        == 201
    )
    set_sub(client, owner.tenant_id, current_period_end=utcnow() - dt.timedelta(days=40))
    assert owner.get("/api/v1/billing/status").json()["state"] == "expired"
    # Product-owner suspension.
    admin = make_admin(client)
    set_sub(client, owner.tenant_id, current_period_end=utcnow() + dt.timedelta(days=10))
    assert owner.post("/api/v1/data/schools", json={"fields": {"name_en": "C"}}).status_code == 201
    r = client.post(
        f"/api/v1/platform/billing/tenants/{owner.tenant_id}/subscription",
        headers=admin,
        json={"action": "suspend", "reason": "chargeback"},
    )
    assert r.status_code == 200 and r.json()["state"] == "suspended"
    r = owner.post("/api/v1/data/schools", json={"fields": {"name_en": "D"}})
    assert r.status_code == 402 and r.json()["error"]["code"] == "subscription_suspended"
    client.post(
        f"/api/v1/platform/billing/tenants/{owner.tenant_id}/subscription",
        headers=admin,
        json={"action": "reinstate", "reason": "resolved"},
    )
    assert owner.post("/api/v1/data/schools", json={"fields": {"name_en": "E"}}).status_code == 201


def test_reminders_created_once(client):
    assert due_threshold(10, [7, 1]) is None
    assert due_threshold(7, [7, 1]) == 7 and due_threshold(3, [7, 1]) == 7 and due_threshold(1, [7, 1]) == 1
    owner = register(client)
    register(client)  # another tenant, far from expiry
    set_sub(client, owner.tenant_id, current_period_end=utcnow() + dt.timedelta(days=6, hours=12))
    factory = client.app.state.sessionmaker
    assert send_renewal_reminders(factory) == 1
    assert send_renewal_reminders(factory) == 0
    notes = owner.get("/api/v1/workflow/notifications").json()
    assert len(notes) == 1 and notes[0]["kind"] == "billing_renewal" and "days left" in notes[0]["title_en"]
    # The 1-day reminder goes out once too.
    later = utcnow() + dt.timedelta(days=6)
    assert send_renewal_reminders(factory, now=later) == 1
    assert send_renewal_reminders(factory, now=later) == 0
    assert len(owner.get("/api/v1/workflow/notifications").json()) == 2


def test_upgrade_prorata_credit(client):
    owner = register(client)
    now = utcnow()
    set_sub(
        client,
        owner.tenant_id,
        status=SubscriptionStatus.active,
        plan_key="individual",
        billing_cycle="yearly",
        period_start=now - dt.timedelta(days=100),
        current_period_end=now + dt.timedelta(days=100),
        period_amount_inr=Decimal("2000.00"),
    )
    q = owner.get("/api/v1/billing/quote", params={"plan_key": "single_school"}).json()
    assert q["kind"] == "upgrade"
    # 2000 / 200 days x 100 remaining days = 1000 credit off 9999.
    assert q["prorata"]["remaining_days"] == 100 and q["prorata_credit"] == "1000.00"
    assert q["taxable_value"] == "8999.00"
    renewal = owner.get("/api/v1/billing/quote", params={"plan_key": "individual"}).json()
    assert renewal["kind"] == "renewal" and renewal["credit_applied"] == "0.00"


def test_tenant_isolation(rz_client, fake):
    a = register(rz_client)
    b = register(rz_client)
    co = a.post("/api/v1/billing/checkout", json={"plan_key": "individual"}).json()
    order_id = co["razorpay"]["order_id"]
    pid = fake.pay(order_id)
    # B cannot verify or see A's order, payments or invoices.
    r = b.post(
        "/api/v1/billing/razorpay/verify",
        json={"razorpay_order_id": order_id, "razorpay_payment_id": pid, "razorpay_signature": sign(order_id, pid)},
    )
    assert r.status_code == 404
    a.post(
        "/api/v1/billing/razorpay/verify",
        json={"razorpay_order_id": order_id, "razorpay_payment_id": pid, "razorpay_signature": sign(order_id, pid)},
    )
    inv = a.get("/api/v1/billing/invoices").json()
    assert len(inv) == 1
    assert b.get("/api/v1/billing/invoices").json() == [] and b.get("/api/v1/billing/payments").json() == []
    assert b.get(f"/api/v1/billing/invoices/{inv[0]['id']}/download", params={"format": "html"}).status_code == 404
    assert get_sub(rz_client, b.tenant_id).status == SubscriptionStatus.trial
    # A clerk in A's workspace lacks billing.manage.
    from .conftest import login_member

    clerk = login_member(rz_client, a, "clerk")
    assert clerk.get("/api/v1/billing/summary").status_code == 403
    assert clerk.get("/api/v1/billing/status").status_code == 200
    with rz_client.app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        assert s.scalars(select(Payment).where(Payment.tenant_id == uuid.UUID(b.tenant_id))).all() == []


def test_school_own_installation_never_turns_read_only(tmp_path):
    """The one-click launcher runs a school's own copy with billing_enforced=False."""
    client = TestClient(create_app(make_settings(tmp_path, billing_enforced=False)))
    owner = register(client)
    set_sub(client, owner.tenant_id, current_period_end=utcnow() - dt.timedelta(days=60))
    assert owner.post("/api/v1/data/schools", json={"fields": {"name_en": "A"}}).status_code == 201
    assert owner.post("/api/v1/sync/push", json={"changes": []}).status_code == 200
