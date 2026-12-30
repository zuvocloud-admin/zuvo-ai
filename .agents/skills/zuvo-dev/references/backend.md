# ZuvoCloud Backend Reference

## Configuration & Loading Order
- Module: `app/core/config.py` (`settings` singleton via `Settings.load_from_yaml_and_env()`).
- Loads `.env` (`load_dotenv()`), then `config/config.yaml`, then applies explicit `os.getenv(...)` overrides:
  - `DATABASE_URL` → `database.url` (default `sqlite+aiosqlite:///./zuvo_local.db`)
  - `REDIS_URL` → `redis.url` (default `redis://localhost:6379/0`)
  - `META_VERIFY_TOKEN`, `META_APP_SECRET`, `META_SYSTEM_USER_TOKEN`, `META_PHONE_NUMBER_ID`, `META_WABA_ID`, `META_API_VERSION`
  - `REQUIRE_HMAC_VERIFICATION` (`true`/`1`/`yes`)
  - `JWT_SECRET_KEY`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `TOKEN_ENCRYPTION_KEY`
- Startup lifespan (`app/main.py`): `setup_logging()` → `await init_db()` → `await idempotency_cache.connect()`.

## Database & Models (`app/models/`)
All PKs are `String(36)` UUIDs; queries must always scope by `tenant_id`.

| Model / Table | Key Columns & Constraints |
|---|---|
| `Tenant` (`tenants`) | `id`, `business_name`, `legal_entity_name`, `gstin`, `city`, `state`, `currency` (`INR`), `is_active` |
| `User` (`users`) | `id`, `tenant_id` (FK), `full_name`, `email` (unique, indexed), `phone_number`, `password_hash` (scrypt), `role` (`OWNER` / `MANAGER` / `WORKER`), `designation`, `is_active`, `last_login_at` |
| `WhatsAppNumber` (`whatsapp_numbers`) | `id`, `tenant_id` (FK), `assigned_user_id` (FK `SET NULL`), `meta_phone_number_id` (unique, indexed), `waba_id` (indexed), `access_token_encrypted` (Fernet), `display_phone_number`, `display_name`, `status` (`ACTIVE` / `PAUSED` / `REVOKED`) |
| `Customer` (`customers`) | `id`, `tenant_id` (FK), `company_name`, `contact_person`, `primary_phone`, `credit_limit`, `current_outstanding`, `payment_terms_days`, `is_blocked`; unique `(tenant_id, primary_phone)` |
| `Conversation` (`conversations`) | `id`, `tenant_id` (FK), `whatsapp_number_id` (FK), `customer_id` (FK `SET NULL`), `customer_phone`, `status` (`OPEN` / `HELD_APPROVAL` / `RESOLVED` / `ARCHIVED`), `last_message_at`; unique `(whatsapp_number_id, customer_phone)` |
| `Message` (`messages`) | `id`, `tenant_id`, `conversation_id`, `whatsapp_number_id`, `customer_id`, `wamid` (unique, indexed), `direction` (`INBOUND` / `OUTBOUND`), `sender_phone`, `recipient_phone`, `message_type`, `raw_content`, `parsed_intent`, `confidence_score`, `status` (`RECEIVED` / `PROCESSED` / `NEEDS_REVIEW` / `FAILED` / `SENT`) |
| `AuditLog` (`audit_logs`) | `id`, `tenant_id`, `actor_type` (`USER` / `AI_AGENT` / `SYSTEM` / `META_WEBHOOK`), `actor_id`, `action`, `entity_type`, `entity_id`, `details` (JSON string) |

### Schema Changes (No Alembic)
- `app/core/database.py` runs `Base.metadata.create_all()` followed by `_ensure_schema_columns()`.
- When adding a **nullable** column to an existing table:
  1. Add the column to the SQLAlchemy model in `app/models/`.
  2. Append `(table, column, sql_type)` to `_SCHEMA_UPGRADES` in `app/core/database.py`.
  3. Add any new index inside the `if is_pg:` block (and handle SQLite differences manually if needed).

## Auth & RBAC (`app/core/auth.py`)
- Passwords: OWASP-recommended `scrypt` (`N=2^14, r=8, p=1`, 16-byte random salt, stdlib `hashlib.scrypt` + `hmac.compare_digest`). Format: `scrypt$N$r$p$salt_hex$dk_hex`.
- Tokens: HS256 JWT (`PyJWT`) with `sub`, `tenant_id`, `role`, `assigned_number_ids`, `iat`, `exp` (default 720 min).
- Optional per-WABA Meta access tokens: Fernet-encrypted using SHA-256 of `TOKEN_ENCRYPTION_KEY or JWT_SECRET_KEY`.
- Dependencies:
  - `get_current_user`: validates Bearer token and loads active `User` + active `assigned_numbers`.
  - `require_owner`: restricts endpoint to `role == "OWNER"` (403 otherwise).
- Roles:
  - `OWNER`: full tenant visibility + `/api/v1/team/*` management.
  - `MANAGER`: full tenant visibility (read/send/simulate on all tenant lines), no `/team/*`.
  - `WORKER`: strictly isolated to their own assigned active `WhatsAppNumber`(s).

## API v1 Endpoints (`prefix: /api/v1`)

| Method | Path | Auth | Notes |
|---|---|---|---|
| `GET` | `/health` | Public | DB `SELECT 1` + Redis status (`connected` / `in_memory_fallback`) |
| `POST` | `/auth/login` | Public | Login by email or phone (handles bare 10-digit Indian numbers via `phone_candidates`) |
| `POST` | `/auth/register-business` | Public | Creates `Tenant` + `OWNER` user, returns JWT |
| `GET` | `/auth/me` | Bearer | Current profile + accessible `assigned_lines` |
| `POST` | `/auth/change-password` | Bearer | Requires `current_password` + `new_password` (min 8) |
| `GET` | `/team/overview` | `OWNER` | Lists all tenant members + WhatsApp lines |
| `POST` | `/team/members` | `OWNER` | Creates `WORKER`/`MANAGER` + optional `PNID_PENDING_*` placeholder line |
| `PATCH` | `/team/members/{member_id}` | `OWNER` | Update name/designation/active/password (cannot deactivate self) |
| `POST` | `/team/whatsapp-numbers` | `OWNER` | Connect Meta PNID + optional WABA ID & Fernet-encrypted token |
| `PATCH` | `/team/whatsapp-numbers/{number_id}` | `OWNER` | Update/reassign line, toggle status, replace/clear custom token |
| `GET` | `/whatsapp/webhook` | Public | Meta verification handshake (`hub.mode=subscribe`, `hub.verify_token`, echoes `hub.challenge`) |
| `POST` | `/whatsapp/webhook` | HMAC (if enabled) | Inbound Meta events; always returns HTTP 200 on ingestion errors to prevent retry storms (401 on bad HMAC) |
| `POST` | `/messages/send` | Bearer | Outbound Meta Graph API dispatch; uses line's custom token or global system token |
| `POST` | `/messages/simulate-inbound` | Bearer | Injects synthetic `MetaWebhookPayload` through `IngestionService` |
| `GET` | `/dashboard/feed` | Bearer | Role-scoped feed + metrics; `tenant_id` query param is ignored (always from JWT) |
| `GET` | `/dashboard/customers` | Bearer | Role-scoped customer list (`WORKER` sees only customers with messages on their line) |
| `GET` | `/dashboard/tenants` | Bearer | Caller's tenant + accessible lines |

## Service Layer (`app/services/`)
- `RouterService.resolve_routing(db, meta_phone_number_id)` → `(Tenant, Optional[User], WhatsAppNumber)` for `status == "ACTIVE"` only.
- `IngestionService.process_webhook_payload(db, payload)`:
  1. Iterates `entry[].changes[]` where `field == "messages"`.
  2. Logs `statuses[]` delivery updates safely without failing.
  3. Resolves routing via `RouterService` (drops unmapped PNIDs).
  4. Checks `idempotency_cache.is_duplicate(wamid)` (Redis `SETNX` with 24h TTL, automatic in-memory fallback).
  5. Extracts text / audio / image placeholders.
  6. Auto-provisions `Customer` (default `credit_limit=50000.0`) and `Conversation` if missing.
  7. Persists `Message` (`direction="INBOUND"`, `status="RECEIVED"`) and `AuditLog` (`INGEST_INBOUND_MESSAGE`).
- `MetaWhatsAppClient(BaseMessagingClient)`:
  - Calls `{base_url}/{meta_api_version}/{phone_number_id}/messages`.
  - Mock mode triggers when token starts with `mock_` or `settings.app.env == "test"`.
  - Auto-prefixes bare 10-digit recipient phones with `91` and falls back to `settings.whatsapp.phone_number_id` if a non-numeric placeholder PNID is passed.
- `DashboardService.get_dashboard_feed(...)`:
  - Enforces `effective_worker_id = scoped_worker_id or worker_id`.
  - Computes per-worker counts, message items, and role-scoped metrics.
- `AuditService.log_event(...)`: appends immutable `AuditLog` row and flushes (caller commits).
