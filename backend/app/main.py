import asyncio
import logging
import time
import uuid
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
import re
from sqlalchemy import text
from app.api.routes.health import router as health_router
from app.api.routes.account import router as account_router
from app.api.routes.auth_limits import router as auth_limits_router
from app.api.routes.me import router as me_router
from app.api.routes.plans import router as plans_router
from app.api.routes.billing import router as billing_router
from app.api.routes.admin_payments import router as admin_payments_router
from app.api.routes.admin_users import router as admin_users_router
from app.api.routes.admin_subscribers import router as admin_subscribers_router
from app.api.routes.admin_support import router as admin_support_router
from app.api.routes.admin_export import router as admin_export_router
from app.api.routes.support import router as support_router
from app.api.routes.profile import router as profile_router
from app.api.routes.connections import router as connections_router
from app.api.routes.posts import router as posts_router
from app.api.routes.playground import router as playground_router
from app.api.routes.runs import router as runs_router
from app.api.routes.public import posts_public_router, router as public_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.analytics import router as analytics_router
from app.api.routes.linkedin import router as linkedin_router
from app.api.routes.customization import router as customization_router
from app.api.routes.slack import (
    integrations_router as slack_integrations_router,
    router as slack_router,
    api_router as slack_api_router,
    api_integrations_router as slack_api_integrations_router,
)
from app.core.config import settings
from app.test_lab.router import router as test_lab_router  # TEST_LAB_REMOVE

# Configure server logging based on LOG_LEVEL
log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
logging.basicConfig(
    level=log_level,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("app.access")

# Disable documentation endpoints in production
is_production = settings.ENV == "production"
app = FastAPI(
    title="AutoPulse Backend",
    version="0.1.1",
    docs_url=None if is_production else "/docs",
    redoc_url=None if is_production else "/redoc",
    openapi_url=None if is_production else "/openapi.json",
)

from starlette.middleware.gzip import GZipMiddleware
from app.core.timing import request_metrics

# Enable GZip compression for responses over 500 bytes
app.add_middleware(GZipMiddleware, minimum_size=500)

# CORS middleware configuration
# Allows origins configured in FRONTEND_URL, local dev URLs, and any Vercel domain via regex
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Server-Timing"],
)


# Helper to sanitize paths so approval tokens are never written to access logs
def sanitize_log_path(path: str) -> str:
    return re.sub(r"(/public/approvals/)[^/]+", r"\1[token]", path)


# Request logging middleware
# Logs one line per request with total ms, auth ms, database ms, and query count
# Adds a Server-Timing header with timing breakdown for performance inspection
class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        start_time = time.perf_counter()

        # Initialize fresh per-request metrics for timing and query count
        metrics = {"auth_ms": 0.0, "db_ms": 0.0, "queries": 0}
        token = request_metrics.set(metrics)

        try:
            response = await call_next(request)
        finally:
            total_ms = (time.perf_counter() - start_time) * 1000
            auth_ms = metrics.get("auth_ms", 0.0)
            db_ms = metrics.get("db_ms", 0.0)
            query_count = metrics.get("queries", 0)
            request_metrics.reset(token)

        safe_path = sanitize_log_path(request.url.path)
        logger.info(
            f"method={request.method} path={safe_path} "
            f"status={response.status_code} total={total_ms:.2f}ms auth={auth_ms:.2f}ms "
            f"db={db_ms:.2f}ms queries={query_count} request_id={request_id}"
        )

        response.headers["X-Request-ID"] = request_id
        rl_headers = getattr(request.state, "rate_limit_headers", None)
        if isinstance(rl_headers, dict):
            for k, v in rl_headers.items():
                response.headers.setdefault(k, v)
        response.headers["Server-Timing"] = (
            f'total;dur={total_ms:.2f}, auth;dur={auth_ms:.2f}, db;dur={db_ms:.2f}, queries;dur={query_count};desc="{query_count}"'
        )
        return response


app.add_middleware(RequestLoggingMiddleware)


# Exception handler for expected HTTP exceptions
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    # If detail specifically provided "error" as a top-level string, format flat response
    if isinstance(exc.detail, dict) and "error" in exc.detail and isinstance(exc.detail["error"], str):
        error_code = exc.detail["error"]
        message = exc.detail.get("message", "")
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": error_code,
                "message": message,
                "code": error_code,
            },
            headers=exc.headers,
        )

    if isinstance(exc.detail, dict) and "code" in exc.detail and "message" in exc.detail:
        error_dict = dict(exc.detail)
    else:
        code = "not_found" if exc.status_code == 404 else "http_error"
        error_dict = {"code": code, "message": str(exc.detail)}

    return JSONResponse(
        status_code=exc.status_code,
        content={"error": error_dict},
        headers=exc.headers,
    )



# Exception handler for request validation failures
# Returns per-field error messages in our standardized error shape
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    field_errors = {}
    for err in exc.errors():
        loc = err.get("loc", ())
        # Extract the specific field name from error location
        if len(loc) >= 2 and loc[0] == "body":
            field_name = str(loc[1])
        elif loc:
            field_name = str(loc[-1])
        else:
            field_name = "general"

        raw_msg = err.get("msg", "Invalid value.")
        err_type = err.get("type", "")

        # Clean Pydantic error prefixes so errors are plain and human-friendly
        if raw_msg.startswith("Value error, "):
            msg = raw_msg.replace("Value error, ", "", 1)
        elif err_type == "extra_forbidden":
            msg = f"Unexpected field '{field_name}' is not allowed."
        elif err_type == "missing":
            msg = f"{field_name.replace('_', ' ').capitalize()} is required."
        elif "string_too_short" in err_type:
            msg = raw_msg
        elif "string_too_long" in err_type:
            msg = raw_msg
        else:
            msg = raw_msg

        if field_name not in field_errors:
            field_errors[field_name] = msg

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": {
                "code": "validation_error",
                "message": "Some fields need fixing.",
                "fields": field_errors,
            }
        },
    )


# Catch-all exception handler for unhandled errors: returns a generic 500 without stack trace
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception(f"Unhandled error processing request: {request.method} {request.url.path}")
    origin = request.headers.get("origin")
    resp_headers = {}
    if origin and settings.is_origin_allowed(origin):
        resp_headers["Access-Control-Allow-Origin"] = origin
        resp_headers["Access-Control-Allow-Credentials"] = "true"
        resp_headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        resp_headers["Access-Control-Allow-Headers"] = "*"
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": {
                "code": "internal_server_error",
                "message": "An unexpected internal server error occurred",
            }
        },
        headers=resp_headers,
    )


# Register API route modules
app.include_router(health_router)
app.include_router(account_router)
app.include_router(auth_limits_router)
app.include_router(me_router)
app.include_router(profile_router)
app.include_router(connections_router)
app.include_router(posts_router)
app.include_router(playground_router)
app.include_router(runs_router)
app.include_router(runs_router, prefix="/api")
app.include_router(public_router)
app.include_router(posts_public_router)
app.include_router(dashboard_router)
app.include_router(analytics_router)
app.include_router(linkedin_router)
app.include_router(customization_router)
app.include_router(slack_router)
app.include_router(slack_integrations_router)
app.include_router(slack_api_router)
app.include_router(slack_api_integrations_router)
app.include_router(test_lab_router)  # TEST_LAB_REMOVE
app.include_router(plans_router)
app.include_router(billing_router)
app.include_router(admin_payments_router)
app.include_router(admin_users_router)
app.include_router(admin_subscribers_router)
app.include_router(admin_support_router)
app.include_router(admin_export_router)
app.include_router(support_router)


@app.on_event("startup")
def run_db_migrations():
    """Apply pending Alembic database migrations on startup."""
    import os, sys
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        return
    try:
        from alembic.config import Config
        from alembic import command
        alembic_ini_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "alembic.ini")
        if os.path.exists(alembic_ini_path):
            alembic_cfg = Config(alembic_ini_path)
            command.upgrade(alembic_cfg, "head")
            logger.info("Database schema verified and upgraded to latest Alembic revision")
    except Exception as exc:
        logger.warning(f"Alembic auto-migration on startup skipped or failed: {exc}")


@app.on_event("startup")
def cleanup_orphan_runs_on_startup():
    """Startup sweeper: Atomically marks runs stuck in running/queued from prior boot as interrupted."""
    try:
        from app.db.session import SessionLocal
        from app.services.run_reaper import cleanup_interrupted_runs_on_startup
        with SessionLocal() as db:
            cleaned = cleanup_interrupted_runs_on_startup(db, settings.BOOT_ID)
            logger.info(f"Startup sweep of orphan runs completed (cleaned: {cleaned}, boot_id: {settings.BOOT_ID})")
        from app.services.post_images import sweep_stale_images
        stale_images = sweep_stale_images()
        if stale_images:
            logger.info(f"Startup sweep marked {stale_images} stale generating image(s) as failed")
    except Exception as exc:
        logger.warning(f"Failed to cleanup orphan runs on startup: {exc}")


async def _background_reaper_loop():
    """Periodic reaper loop running every 30 seconds to clean up stalled runs."""
    logger.info(
        f"AutoPulse stuck-run reaper loop started (interval: {settings.REAPER_INTERVAL_SECONDS}s, "
        f"threshold: {settings.STALLED_PROGRESS_TIMEOUT_SECONDS}s)"
    )
    await asyncio.sleep(5)
    while True:
        try:
            await asyncio.to_thread(_run_reaper_cycle)
        except asyncio.CancelledError:
            logger.info("AutoPulse stuck-run reaper loop cancelled")
            break
        except Exception as exc:
            logger.error(f"Error in background reaper cycle: {exc}", exc_info=True)
        await asyncio.sleep(settings.REAPER_INTERVAL_SECONDS)


def _run_reaper_cycle():
    from app.db.session import SessionLocal
    from app.services.run_reaper import reap_stalled_runs
    from app.jobs.customization_worker import reap_stale_customization_jobs
    with SessionLocal() as db:
        reap_stalled_runs(db, stall_threshold_seconds=settings.STALLED_PROGRESS_TIMEOUT_SECONDS)
        try:
            reap_stale_customization_jobs(db)
        except Exception as exc:
            logger.debug(f"Customization reaper warning: {exc}")
    try:
        from app.services.post_images import sweep_stale_images
        sweep_stale_images()
    except Exception as exc:
        logger.debug(f"Stale image reaper warning: {exc}")


@app.on_event("startup")
def start_reaper_task():
    import os, sys
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        return
    asyncio.create_task(_background_reaper_loop())


async def _background_scheduler_loop():
    """Continuous background worker loop for automated post generation and LinkedIn publishing."""
    logger.info("AutoPulse automated scheduler loop started (interval: 60s)")
    # Wait 5 seconds after startup before the first run
    await asyncio.sleep(5)
    while True:
        try:
            await asyncio.to_thread(_run_scheduler_cycle)
        except asyncio.CancelledError:
            logger.info("AutoPulse automated scheduler loop cancelled")
            break
        except Exception as exc:
            logger.error(f"Error in background scheduler cycle: {exc}", exc_info=True)
        await asyncio.sleep(60)


def _run_scheduler_cycle():
    from app.db.session import SessionLocal
    from app.jobs.dispatch import run_dispatch
    from app.jobs.publish import run_publisher

    with SessionLocal() as db:
        try:
            run_dispatch(db)
        except Exception as exc:
            db.rollback()
            logger.error(f"Error in automated dispatch cycle: {exc}")

        try:
            run_publisher(db)
        except Exception as exc:
            db.rollback()
            logger.error(f"Error in automated publishing cycle: {exc}")

        try:
            from app.services.reminders import send_due_subscription_reminders
            send_due_subscription_reminders(db)
        except Exception as exc:
            db.rollback()
            logger.error(f"Error in subscription reminders cycle: {exc}")

        # TEST_LAB_REMOVE: Run due Test Lab steps on the existing 60s scheduler tick
        if settings.ENABLE_TEST_LAB:
            try:
                from app.test_lab.service import process_due_test_lab_runs
                process_due_test_lab_runs(db)
            except Exception as exc:
                db.rollback()
                logger.error(f"Error in Test Lab scheduler cycle: {exc}")


@app.on_event("startup")
def start_automated_scheduler():
    import os, sys
    from app.services.email import get_available_providers

    if not (settings.EMAIL_FROM or "").strip():
        logger.warning("Email startup check: EMAIL_FROM is missing; outgoing emails will use a fallback address.")
    if not get_available_providers():
        logger.warning("Email startup check: neither EMAIL_API_KEY nor SMTP_HOST is configured; outgoing emails will fail.")
    elif (settings.EMAIL_PROVIDER or "").strip().lower() == "resend" and not (settings.EMAIL_API_KEY or "").strip():
        logger.warning("Email startup check: EMAIL_PROVIDER is set to 'resend' but EMAIL_API_KEY is missing.")

    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        logger.info("Skipping background scheduler in test environment")
        return
    asyncio.create_task(_background_scheduler_loop())
    asyncio.create_task(_background_email_outbox_loop())
    from app.jobs.customization_worker import start_customization_worker
    start_customization_worker()


async def _background_email_outbox_loop():
    """Poll the email_logs outbox every 10s for retries and stuck-row recovery."""
    logger.info("AutoPulse email outbox worker loop started (interval: 10s)")
    await asyncio.sleep(3)
    while True:
        try:
            await asyncio.to_thread(_run_email_outbox_cycle)
        except asyncio.CancelledError:
            logger.info("AutoPulse email outbox worker loop cancelled")
            break
        except Exception as exc:
            logger.error(f"Error in email outbox cycle: {exc}", exc_info=True)
        await asyncio.sleep(10)


def _run_email_outbox_cycle():
    from app.db.session import SessionLocal
    from app.services.notifications import process_email_outbox
    with SessionLocal() as db:
        process_email_outbox(db, max_batch=25)


