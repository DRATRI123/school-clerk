"""Application factory. The same app runs as the cloud server (PostgreSQL)
and as the desktop/offline node (SQLite) depending on ``SCP_DEPLOYMENT_MODE``."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core import crypto
from app.core.config import Settings, get_settings
from app.core.db import Base, TenantScopeError, make_engine, make_sessionmaker
from app.core.security import RateLimiter
from app.formula import FormulaError
from app.models import Plan
from app.sync.service import ServiceError

DEFAULT_PLANS = [
    # Prices are placeholders (VERIFY, exclusive of GST) for the product owner to set in
    # /platform/plans. Enterprise is quoted per customer (no list price).
    {
        "key": "trial",
        "name_en": "Trial",
        "name_gu": "અજમાયશ",
        "limits": {"employees": 25, "users": 2, "schools": 1},
        "features": ["offline_sync", "forms", "documents"],
    },
    {
        "key": "individual",
        "price_monthly_inr": Decimal("99"),  # VERIFY placeholder
        "price_yearly_inr": Decimal("999"),  # VERIFY placeholder
        "name_en": "Individual",
        "name_gu": "વ્યક્તિગત",
        "limits": {"employees": 50, "users": 1, "schools": 1},
        "features": ["offline_sync", "forms", "documents"],
    },
    {
        "key": "clerk_professional",
        "price_monthly_inr": Decimal("499"),  # VERIFY placeholder
        "price_yearly_inr": Decimal("4999"),  # VERIFY placeholder
        "name_en": "Clerk Professional",
        "name_gu": "ક્લાર્ક પ્રોફેશનલ",
        "limits": {"employees": 500, "users": 2, "schools": 10, "workspaces": 10},
        "features": ["offline_sync", "forms", "documents", "pension"],
    },
    {
        "key": "single_school",
        "price_monthly_inr": Decimal("999"),  # VERIFY placeholder
        "price_yearly_inr": Decimal("9999"),  # VERIFY placeholder
        "name_en": "Single School",
        "name_gu": "એક શાળા",
        "limits": {"employees": 200, "users": 15, "schools": 1},
        "features": ["offline_sync", "forms", "documents", "pension", "workflow"],
    },
    {
        "key": "multi_school",
        "price_monthly_inr": Decimal("4999"),  # VERIFY placeholder
        "price_yearly_inr": Decimal("49999"),  # VERIFY placeholder
        "name_en": "Multi-School Organization",
        "name_gu": "બહુ-શાળા સંસ્થા",
        "limits": {"employees": 3000, "users": 100, "schools": 50},
        "features": ["offline_sync", "forms", "documents", "pension", "workflow", "central_reports"],
    },
    {
        "key": "enterprise",
        "name_en": "Enterprise",
        "name_gu": "એન્ટરપ્રાઇઝ",
        "limits": {"employees": -1, "users": -1},
        "features": ["*"],
    },
]


def seed_plans(factory) -> None:
    with factory() as s:
        s.info["bypass_tenant"] = True
        existing = set(s.scalars(select(Plan.key)))
        for p in DEFAULT_PLANS:
            if p["key"] not in existing:
                s.add(Plan(**p))
        s.commit()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.validate_for_production()
    crypto.configure_encryption(settings.field_encryption_key)

    app = FastAPI(
        title=f"{settings.product_name} API", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json"
    )
    app.state.settings = settings
    app.state.engine = make_engine(settings.database_url)
    app.state.sessionmaker = make_sessionmaker(app.state.engine)
    app.state.login_limiter = RateLimiter(settings.login_rate_limit_per_minute)

    if settings.environment != "production" or settings.deployment_mode == "local":
        # Production cloud uses Alembic migrations (alembic upgrade head).
        Base.metadata.create_all(app.state.engine)
    if settings.deployment_mode == "cloud":
        seed_plans(app.state.sessionmaker)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api/v1"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, exc: ServiceError):
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message, "details": exc.details}}, status_code=exc.status
        )

    @app.exception_handler(FormulaError)
    async def formula_error(request: Request, exc: FormulaError):
        return JSONResponse({"error": exc.to_dict()}, status_code=422)

    @app.exception_handler(TenantScopeError)
    async def scope_error(request: Request, exc: TenantScopeError):
        return JSONResponse({"error": {"code": "forbidden", "message": "Access denied"}}, status_code=403)

    from app.api import (
        admin,
        auth,
        billing,
        documents,
        dpdp,
        files,
        formulas,
        leave,
        pension,
        portability,
        records,
        reports,
        salary,
        salary_tax,
        school_admin,
        school_registers,
        sync,
        workflow,
    )

    v1 = "/api/v1"
    app.include_router(auth.router, prefix=v1)
    app.include_router(formulas.router, prefix=v1)
    app.include_router(sync.router, prefix=v1)
    app.include_router(documents.router, prefix=v1)
    app.include_router(admin.router, prefix=v1)
    app.include_router(pension.router, prefix=v1)
    app.include_router(leave.router, prefix=v1)
    app.include_router(files.router, prefix=v1)
    app.include_router(workflow.router, prefix=v1)
    app.include_router(reports.router, prefix=v1)
    app.include_router(school_admin.router, prefix=v1)
    app.include_router(salary_tax.router, prefix=v1)
    app.include_router(school_registers.router, prefix=v1)
    app.include_router(salary.router, prefix=v1)
    app.include_router(billing.router, prefix=v1)
    app.include_router(billing.webhooks, prefix=v1)
    app.include_router(billing.platform_billing, prefix=v1)
    app.include_router(portability.router, prefix=v1)
    app.include_router(dpdp.router, prefix=v1)
    app.include_router(admin.platform, prefix=v1)
    app.include_router(records.router, prefix=v1 + "/data")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "mode": settings.deployment_mode, "product": settings.product_name}

    if settings.frontend_dir:
        mount_frontend(app, settings.frontend_dir)

    return app


class _WebApp(StaticFiles):
    """Static export of the web app; unknown pages get the export's 404 page, while unknown
    /api paths keep their JSON 404 (they are matched by the routers first)."""

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or path.startswith("api"):
                raise
            page = await super().get_response("404.html", scope)
            page.status_code = 404
            return page


def mount_frontend(app: FastAPI, folder: str) -> None:
    root = Path(folder).resolve()
    if not (root / "index.html").is_file():
        raise RuntimeError(f"SCP_FRONTEND_DIR={folder} has no index.html; build the web app first (npm run build)")

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def api_not_found(rest: str):
        raise HTTPException(404, "Not found")

    app.mount("/", _WebApp(directory=root, html=True), name="web")
