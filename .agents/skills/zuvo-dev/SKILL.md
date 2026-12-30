---
name: zuvo-dev
description: Use when developing, debugging, testing, extending, or deploying the ZuvoCloud WhatsApp AI Operations Platform (FastAPI backend, React/Vite dashboard, multi-tenant RBAC, WhatsApp webhooks, Docker Compose, or AWS ECS Fargate).
metadata:
  category: project-dev
  triggers: zuvo, zuvocloud, whatsapp, webhook, wamid, pnid, gate-g6, tenant, rbac, team-management, ecs, fargate
---

# ZuvoCloud Development Skill

Project-specific engineering guide for **ZuvoCloud** (`zuvo-ai`): a multi-tenant, multi-worker WhatsApp Business operations platform for Indian wholesale/retail businesses (FastAPI + SQLAlchemy Async + Redis + React/Vite/Tailwind + Docker/AWS ECS Fargate).

> Read the deep-dive references only when needed:
> - [Backend Reference (API, Models, RBAC, Services)](references/backend.md)
> - [Frontend, Seeds & Deployment Reference](references/frontend-and-deploy.md)
> - [Known Gotchas & Pitfalls](gotchas.md)

## When to Use
- Adding or modifying FastAPI endpoints, SQLAlchemy models, Pydantic schemas, or services
- Implementing multi-tenant / RBAC logic (`OWNER`, `MANAGER`, `WORKER`) or per-WABA WhatsApp line routing
- Working on the React dashboard (`LoginPage`, `TeamManagementModal`, `ReplyComposer`, `SimulationModal`, Gate G6 filters)
- Running local dev servers, seeding demo data, debugging webhooks, or writing pytest tests
- Deploying with Docker Compose or `deploy/aws/deploy.py`

## Architecture at a Glance

```text
app/
├── main.py                # FastAPI factory, CORS, lifespan (init_db + Redis connect)
├── core/                  # config.py, database.py, auth.py, security.py, redis.py, logging.py
├── models/                # Tenant, User, WhatsAppNumber, Customer, Conversation, Message, AuditLog
├── schemas/               # webhook.py, message.py, dashboard.py
├── services/              # router_service, ingestion_service, whatsapp_client, dashboard_service, audit_service
└── api/v1/                # router, health, auth, team, webhook, messages, dashboard
frontend/src/              # App.tsx, services/api.ts, types/index.ts, components/*
scripts/                   # seed_data.py, seed_furniture_demo.py, test_webhook_simulation.py
tests/                     # conftest.py, test_webhook.py, test_multi_number_routing.py, test_g6_dashboard_filter.py
deploy/aws/                # deploy.py (idempotent boto3), nginx.aws.conf, README.md
config/config.yaml         # Base YAML config (overridden by .env / env vars)
```

### Core Data & Security Flow
1. **Inbound Webhook**: `POST /api/v1/whatsapp/webhook` → HMAC-SHA256 check (`SecurityService`) → `IdempotencyCache` (`wamid` dedup via Redis `SETNX` / in-memory fallback) → `RouterService` (`meta_phone_number_id` → `Tenant` + `User` + `WhatsAppNumber`) → auto-create `Customer`/`Conversation` → persist `Message` + immutable `AuditLog`.
2. **Auth & RBAC**: scrypt password hashes + HS256 JWT Bearer (`get_current_user` / `require_owner`). Optional per-WABA Meta access tokens are Fernet-encrypted in `whatsapp_numbers.access_token_encrypted`.
3. **Gate G6 Views**:
   - `OWNER` / `MANAGER`: full tenant feed, worker-level isolation filter (`worker_id`), Customer 360° unified timeline (`customer_id` / `customer_phone`).
   - `WORKER`: strictly isolated to their own assigned active `WhatsAppNumber`(s) for feed, metrics, customers, replies, and simulations.
4. **Outbound Reply**: `POST /api/v1/messages/send` → uses line's Fernet-decrypted per-WABA token (or global `META_SYSTEM_USER_TOKEN`) → `MetaWhatsAppClient` (Graph API v20.0) → persists `OUTBOUND` `Message` + `AuditLog`.

## Quick Commands

### Backend (Local)
```powershell
# Install deps (note: sqlalchemy[asyncio] requires greenlet)
pip install -r requirements.txt

# Seed demo tenant WITH login credentials (recommended for UI testing)
python scripts/seed_furniture_demo.py

# Run FastAPI (port 8010 matches config/config.yaml & frontend/vite.config.ts proxy)
uvicorn app.main:app --host 0.0.0.0 --port 8010 --reload

# Run tests
python -m pytest tests/ -v
```

### Frontend (Local)
```powershell
cd frontend
npm install
npm run dev          # http://localhost:3000 (proxies /api -> http://127.0.0.1:8010)
npm run build        # tsc && vite build
```

### Docker Compose
```powershell
cp .env.example .env
docker compose up -d --build
# Frontend: http://localhost:3000 (nginx proxies /api -> api:8000)
# Backend:  http://localhost:8000/api/v1/health
```

### AWS ECS Fargate Deployment
```powershell
python deploy/aws/deploy.py   # Idempotent; default region ap-south-1
```

## Non-Negotiable Coding Rules
1. **Always scope queries by `tenant_id` from `current_user.tenant_id`.** Never trust client-supplied `tenant_id` query parameters.
2. **Enforce RBAC on every new protected endpoint.** Use `Depends(get_current_user)` and check `current_user.is_owner_or_manager` or `Depends(require_owner)`. For `WORKER` queries, filter through `WhatsAppNumber.assigned_user_id == current_user.user_id`.
3. **Log critical mutations to `AuditService.log_event(...)`.** Pass `db`, `tenant_id`, `actor_type`, `action`, `entity_type`, `entity_id`, and JSON-serializable `details` before `await db.commit()`.
4. **Update `_SCHEMA_UPGRADES` when adding nullable columns.** There is no Alembic — edit both the model in `app/models/` and `_SCHEMA_UPGRADES` in `app/core/database.py`.
5. **Keep Meta webhook responses fast and idempotent.** Return HTTP `200` for valid-signature ingestion issues to avoid Meta retry storms; always dedup by `wamid`.
6. **Never hardcode secrets or tokens.** Override all Meta, JWT, and encryption credentials via `.env` (local) or SSM Parameter Store (AWS). Never copy existing defaults from `config/config.yaml` or `docker-compose.yml`.
7. **Keep both SQLite and PostgreSQL compatible.** Tests use in-memory `aiosqlite`; Docker/AWS use `asyncpg` + PostgreSQL 16.
8. **Preserve `deploy/aws/nginx.aws.conf` vs `frontend/nginx.conf` separation.** Local Docker nginx proxies `/api/`; AWS nginx serves only static assets because ALB handles `/api/*` routing.

## Verification Checklist Before Finishing Changes
- [ ] Backend changes respect `tenant_id` isolation, RBAC (`OWNER`/`MANAGER`/`WORKER`), and write `AuditLog` entries for mutations.
- [ ] New nullable DB columns are registered in `app/core/database.py` `_SCHEMA_UPGRADES`.
- [ ] Frontend changes pass `npm run build` (`tsc && vite build`) in `frontend/`.
- [ ] Auth-protected endpoint tests pass a valid Bearer token (see [gotchas.md](gotchas.md) for current `test_g6_dashboard_filter.py` status).
- [ ] No secrets, `.env` values, `outputs.json`, or `*.db` files are staged or embedded in code/docs.

## Environment Notes (Check First)
- Local `config/config.yaml` & `frontend/vite.config.ts` use port **`8010`**, whereas `start_all.ps1`, `start_whatsapp_tunnel.ps1`, and Docker use **`8000`**. Align with `VITE_API_URL` or `--port 8010`.
- If `pytest` fails with `ImportError: ... 'greenlet'`, ensure `pip install "sqlalchemy[asyncio]"` (or `greenlet`) is installed in the active Python environment.
