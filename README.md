# AutoPulse

**Automated AI-powered LinkedIn content discovery, drafting, human-in-the-loop approval, and scheduled publishing platform.**

AutoPulse monitors industry news and topics tailored to your brand, synthesizes verified facts into high-signal LinkedIn posts using a multi-agent LangGraph pipeline, routes drafts through email or Slack for one-click approval, and publishes directly to LinkedIn on your schedule.

---

## Table of Contents

- [Key Features](#key-features)
- [Architecture Overview](#architecture-overview)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Prerequisites](#prerequisites)
- [Quick Start](#quick-start)
  - [1. Backend Setup](#1-backend-setup)
  - [2. Frontend Setup](#2-frontend-setup)
  - [3. Slack Socket Mode Listener (Optional)](#3-slack-socket-mode-listener-optional)
- [Environment Variables](#environment-variables)
- [Database Migrations](#database-migrations)
- [Testing & Quality Checks](#testing--quality-checks)
- [Production Deployment Notes](#production-deployment-notes)
- [Additional Documentation](#additional-documentation)

---

## Key Features

- **Multi-Agent Content Pipeline (LangGraph)**
  - **Scanner & Search**: Queries live web sources via **Tavily** or **Exa** with domain quality scoring, blocklist filtering, and search caching.
  - **Finder**: Extracts and validates grounded facts from candidate articles.
  - **Drafter**: Generates LinkedIn posts using configurable hook styles, brand voice profiles, and GTM briefs.
  - **Detector & Quality Gates**: Evaluates drafts for grounding, policy compliance, and AI-slop, running bounded repair rounds until target quality thresholds are met.
- **Brand & Voice Customization**
  - Ingests company documents (`.pdf`, `.docx`) and web context via a dedicated background `customization_worker` to compile a personalized content profile.
- **Human-in-the-Loop Approvals**
  - **Web & Email**: Tokenized one-click approval links (`/approve/[token]`) with resilient email outbox delivery (Resend API or SMTP).
  - **Slack Integration**: Interactive Block Kit approval notifications and instant Approve/Reject actions over Slack Socket Mode.
- **Automated Scheduling & Publishing**
  - Built-in background scheduler dispatches due generation runs, publishes approved posts to LinkedIn via OAuth 2.0, sends subscription reminders, and reaps stalled runs automatically.
  - **Playground**: Interactive workspace (`/app/playground`) for on-demand drafting and testing.
- **SaaS Operations & Admin Console**
  - Neon Auth JWT verification, Fernet-encrypted OAuth tokens, plan-based usage quotas, Redis-backed rate limiting (with in-memory fallback), analytics dashboard, and an `/admin` portal for managing users, plans, payments, subscribers, usage, and support.

---

## Architecture Overview

```text
┌───────────────────────────┐        HTTPS / REST        ┌──────────────────────────────────┐
│     Next.js Frontend      │ ─────────────────────────► │         FastAPI Backend          │
│  (App Router, React 19)   │                            │   (REST API + Auth + Quotas)     │
└───────────────────────────┘                            └──────┬──────────┬──────────┬─────┘
                                                                │          │          │
                      ┌─────────────────────────────────────────┘          │          └────────────────────────┐
                      ▼                                                    ▼                                   ▼
        ┌──────────────────────────┐                        ┌─────────────────────────────┐      ┌───────────────────────────┐
        │   LangGraph Pipeline     │                        │     Background Loops        │      │  Slack Socket Mode        │
        │ Scanner ─► Finder ─►     │                        │ • Scheduler (60s)           │      │  (python -m               │
        │ Drafter ─► Detector/GTM  │                        │ • Stuck-Run Reaper (30s)    │      │   app.slack_listener)     │
        └─────────────┬────────────┘                        │ • Email Outbox (10s)        │      └────────────┬──────────────┘
                      │                                     │ • Customization Worker      │                   │
                      ▼                                     └──────────────┬──────────────┘                   │
        ┌──────────────────────────┐                                       │                                  │
        │ External AI & Search     │                                       ▼                                  ▼
        │ • Gemini / OpenAI        │                        ┌──────────────────────────────────────────────────────────┐
        │ • Tavily / Exa           │                        │  Neon PostgreSQL (pgvector)  •  Redis (optional)  •  S3  │
        │ • LinkedIn Publishing API│                        └──────────────────────────────────────────────────────────┘
        └──────────────────────────┘
```

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS v4, Radix UI, TanStack Query & Table, React Hook Form, Zod, Recharts, Three.js / React Three Fiber, GSAP, Motion |
| **Authentication** | Neon Auth (`@neondatabase/auth`) with backend JWT verification (`pyjwt`) |
| **Backend** | FastAPI, Python 3.12+, Pydantic v2, SQLAlchemy 2.1, Alembic |
| **Database & Cache** | Neon PostgreSQL (`psycopg`, `pgvector`), Redis (optional caching & rate limiting) |
| **AI & Search** | LangGraph, LangChain, Google Gemini (`google-genai`), OpenAI (optional), Tavily, Exa |
| **Integrations** | LinkedIn OAuth 2.0 & Posts API, Slack SDK (OAuth + Socket Mode), Resend / SMTP, AWS S3 (`boto3`) |
| **Testing & Tooling** | `pytest`, Vitest, Playwright, ESLint, `uv` |

---

## Project Structure

```text
auto-pulse/
├── backend/
│   ├── alembic/                 # Database migrations
│   ├── app/
│   │   ├── agents/              # LangGraph agents (scanner, finder, drafter, detector, gtm, knowledge)
│   │   ├── api/routes/          # FastAPI route modules (posts, runs, billing, admin_*, slack, etc.)
│   │   ├── core/                # Config, auth, Fernet crypto, rate limiter, plans, timing
│   │   ├── db/                  # SQLAlchemy session management
│   │   ├── jobs/                # Dispatch, publisher, and customization background workers
│   │   ├── models/              # ORM models
│   │   ├── repositories/        # Data access layer
│   │   ├── schemas/             # Pydantic request/response schemas
│   │   ├── services/            # Pipeline orchestration, search, email outbox, LinkedIn, analytics
│   │   ├── main.py              # FastAPI app entrypoint & background loop registration
│   │   └── slack_listener.py    # Standalone Slack Socket Mode worker
│   ├── scripts/                 # Calibration, evaluation, seeding, and utility scripts
│   ├── tests/                   # Pytest suite (unit, integration, agent, and billing tests)
│   ├── .env.example             # Backend environment template
│   └── requirements.txt         # Python dependencies
├── frontend/
│   ├── app/                     # Next.js App Router ((marketing), app, admin, onboarding, auth, approve)
│   ├── components/              # Shared UI and marketing components
│   ├── features/                # Feature modules
│   ├── hooks/                   # Custom React hooks
│   ├── lib/                     # API clients, auth helpers, utilities
│   ├── scripts/                 # Build & compliance checks (use-server, design, legal)
│   ├── tests/                   # Playwright E2E and Vitest specs
│   ├── .env.example             # Frontend environment template
│   └── package.json             # Node scripts and dependencies
├── design-system/               # Design tokens and guidelines
├── docs/                        # Launch checklists, audits, and technical reports
├── scripts/                     # Workspace-level utility scripts
├── DESIGN_RULES.md              # UI/UX implementation rules
└── pyproject.toml               # Root Python project metadata
```

---

## Prerequisites

- **Python** 3.12+ (recommended package manager: [`uv`](https://docs.astral.sh/uv/))
- **Node.js** 20+ and `npm`
- **Neon PostgreSQL** database (pooled + direct connection strings with `sslmode=require`) and **Neon Auth** project
- **API Keys** for:
  - LLM provider (Google Gemini `LLM_API_KEY` or `OPENAI_API_KEY`)
  - Search provider (`TAVILY_API_KEY` or `EXA_API_KEY`)
  - LinkedIn Developer App (OAuth 2.0 credentials)
  - Email delivery (Resend `EMAIL_API_KEY` or SMTP credentials)
  - *(Optional)* Redis instance and Slack App credentials

---

## Quick Start

### 1. Backend Setup

```bash
cd backend

# Create and activate a virtual environment, then install dependencies
uv venv
# Windows (PowerShell): .venv\Scripts\Activate.ps1
# macOS/Linux:          source .venv/bin/activate
uv pip install -r requirements.txt

# Configure environment variables
cp .env.example .env
# Edit backend/.env with your real credentials

# Run database migrations
alembic upgrade head

# Start the API server (includes automated scheduler, reaper, and email outbox loops)
uvicorn app.main:app --reload --port 8000
```

Once running locally (`ENV=development`), the backend exposes:
- **Liveness check**: `http://localhost:8000/health`
- **Database health check**: `http://localhost:8000/health/db`
- **Interactive API docs**: `http://localhost:8000/docs` (disabled automatically when `ENV=production`)

### 2. Frontend Setup

```bash
cd frontend

# Install dependencies
npm install

# Configure environment variables
cp .env.example .env.local
# Edit frontend/.env.local with your Neon Auth & API URLs

# Start the development server
npm run dev
```

Visit `http://localhost:3000`.

### 3. Slack Socket Mode Listener (Optional)

If you enable Slack approvals, interactive Block Kit actions (Approve / Reject) arrive over WebSockets via Slack Socket Mode. Run the listener as a separate process alongside the API server:

```bash
cd backend
uv run python -m app.slack_listener
```

---

## Environment Variables

### Backend (`backend/.env`)

See [`backend/.env.example`](backend/.env.example) for the complete template. Key groups:

| Group | Variables | Notes |
| :--- | :--- | :--- |
| **Core & Auth** | `ENV`, `LOG_LEVEL`, `NEON_AUTH_BASE_URL`, `FRONTEND_URL`, `CORS_ALLOWED_ORIGINS` | Set `ENV=production` in prod to disable `/docs` and `/redoc`. |
| **Database** | `DATABASE_URL`, `DATABASE_URL_DIRECT` | Both require `sslmode=require`. `DATABASE_URL_DIRECT` is used by Alembic. |
| **Security** | `TOKEN_ENCRYPTION_KEY` | 32-byte URL-safe base64 Fernet key for encrypting OAuth tokens. |
| **AI & Search** | `SEARCH_PROVIDER` (`tavily` \| `exa`), `TAVILY_API_KEY`, `EXA_API_KEY`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_MODEL_FAST`, `OPENAI_API_KEY` | Default model is `gemini-2.5-flash`. |
| **Pipeline** | `DRAFT_LEAD_MINUTES`, `SEARCH_LOOKBACK_DAYS`, `GENERATION_ENABLED`, `AUTO_IMAGE_ENABLED` | Controls scheduling lead time and feature toggles. |
| **LinkedIn** | `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`, `LINKEDIN_REDIRECT_URI`, `LINKEDIN_API_VERSION`, `LINKEDIN_VISIBILITY`, `PUBLISH_ENABLED` | OAuth 2.0 app credentials and publishing flags. |
| **Email** | `EMAIL_API_KEY`, `EMAIL_FROM`, `APP_BASE_URL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS` | Supports Resend API and/or SMTP fallback. |
| **Redis** | `REDIS_URL`, `REDIS_ENABLED`, `CACHE_READS_ENABLED`, `TRUSTED_PROXY_COUNT` | Optional; falls back to in-memory rate limiting when disabled. |
| **Slack** | `SLACK_CLIENT_ID`, `SLACK_CLIENT_SECRET`, `SLACK_REDIRECT_URI`, `SLACK_APP_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_SCOPES` | `SLACK_APP_TOKEN` (`xapp-...`) requires `connections:write`. |
| **Dev Flags** | `ENABLE_TEST_LAB`, `TEST_LAB_ALLOWED_EMAILS` | Must remain `false` in production. |

Generate a Fernet key for `TOKEN_ENCRYPTION_KEY`:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### Frontend (`frontend/.env.local`)

See [`frontend/.env.example`](frontend/.env.example):

- `NEON_AUTH_BASE_URL` — Neon Auth endpoint (server-only)
- `NEON_AUTH_COOKIE_SECRET` — Random secret, 32+ characters (server-only)
- `NEXT_PUBLIC_API_URL` — Backend FastAPI URL (e.g. `http://localhost:8000`)
- `NEXT_PUBLIC_SITE_URL` — Canonical frontend URL (e.g. `http://localhost:3000`)
- `NEXT_PUBLIC_CONTACT_EMAIL` / `NEXT_PUBLIC_COMPANY_NAME` — Legal & support metadata

---

## Database Migrations

Schema changes are managed with Alembic using `DATABASE_URL_DIRECT`. On startup, `app.main` also attempts to verify/upgrade to `head` automatically (skipped during `pytest`).

```bash
cd backend

# Apply all migrations
alembic upgrade head

# Create a new migration
alembic revision --autogenerate -m "describe_change"
```

---

## Testing & Quality Checks

### Backend (`pytest`)

Backend tests run against Neon PostgreSQL with isolated schema sandboxing:

```bash
cd backend
uv run pytest -v
```

### Frontend (Unit, E2E & Compliance)

```bash
cd frontend

# Unit tests (Vitest)
npm test

# Linting
npm run lint

# Production build (runs prebuild check:use-server automatically)
npm run build

# Custom compliance checks
npm run check:use-server
npm run check:design
npm run check:legal

# End-to-end tests (Playwright)
npx playwright test
```

---

## Production Deployment Notes

- **API & Workers**: Run `uvicorn app.main:app --host 0.0.0.0 --port 8000` with `ENV=production`. The FastAPI process starts the automated scheduler (`60s`), stuck-run reaper (`30s`), email outbox worker (`10s`), and customization worker automatically.
- **Slack Listener**: Deploy `python -m app.slack_listener` as a separate always-on worker process if Slack integration is enabled.
- **Frontend**: Deploy `frontend/` to Vercel or any Node.js host (`npm run build && npm start`). Ensure `CORS_ALLOWED_ORIGINS` and `FRONTEND_URL` on the backend match your production domain.
- **Security**:
  - Keep `ENABLE_TEST_LAB=false` in production.
  - Never commit `.env` or `.env.local` files.
  - Approval tokens are automatically redacted from backend access logs (`[token]`).

---

## Additional Documentation

- [`backend/README.md`](backend/README.md) — Backend-specific setup and Slack Socket Mode details
- [`docs/launch-checklist.md`](docs/launch-checklist.md) — Production launch verification checklist
- [`docs/customization-module.md`](docs/customization-module.md) — Brand & voice customization architecture
- [`docs/stack-and-cost-audit.md`](docs/stack-and-cost-audit.md) — Stack and cost analysis
- [`DESIGN_RULES.md`](DESIGN_RULES.md) — Frontend design system rules
