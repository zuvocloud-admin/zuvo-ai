# ZuvoCloud Known Gotchas & Pitfalls

Every item below was observed directly in the repository code — verify before assuming docs/comments are current.

1. **Port mismatch between `config.yaml`/Vite and Docker/PowerShell scripts**
   - `config/config.yaml` sets `app.port: 8010` and `frontend/vite.config.ts` proxies `/api` to `http://127.0.0.1:8010` (unless `VITE_API_URL` is set).
   - `start_all.ps1`, `start_whatsapp_tunnel.ps1`, `Dockerfile`, `docker-compose.yml`, and `README.md` all use port `8000`.
   - **Fix/workaround:** Either run uvicorn on `--port 8010` when using Vite dev, or set `VITE_API_URL=http://127.0.0.1:8000` when using `start_all.ps1`.

2. **Mock outbound `wamid` collision (`app/services/whatsapp_client.py`)**
   - Historically used a constant `1001` suffix in mock mode; fixed to use `uuid.uuid4().hex` for unique `wamid` values.

3. **Legacy `scripts/seed_data.py` users have no login passwords**
   - `seed_data.py` creates users without `email` or `password_hash`, so they cannot sign in via `/api/v1/auth/login`.
   - Use `python scripts/seed_furniture_demo.py` (sets emails + scrypt hashes, configurable via `DEMO_OWNER_PASSWORD` / `DEMO_STAFF_PASSWORD`) or `POST /api/v1/auth/register-business`.

4. **AWS deploy `JWT_SECRET_KEY` / `TOKEN_ENCRYPTION_KEY` (`deploy/aws/deploy.py`)**
   - Managed via `_ensure_generated_ssm_secret(...)` inside `sync_ssm_parameters()` (auto-generated in SSM if omitted from `.env`). `ACCESS_TOKEN_EXPIRE_MINUTES` is not synced unless added to `ENV_SECRET_KEYS`.

5. **Hardcoded Meta token defaults in config files**
   - `config/config.yaml` and `docker-compose.yml` contain hardcoded Meta token/secret fallback values.
   - Never copy those values into new code, tests, docs, or skills; always supply real secrets via `.env` (gitignored) or SSM Parameter Store.

6. **Schema upgrades are additive only (`app/core/database.py`)**
   - There is no Alembic. `_ensure_schema_columns()` runs `ALTER TABLE ADD COLUMN` only for entries in `_SCHEMA_UPGRADES`.
   - Unique/secondary index creation in `_ensure_schema_columns()` only runs for PostgreSQL, not SQLite.

7. **`simulate-inbound` matches `meta_phone_number_id` only (`app/api/v1/messages.py`)**
   - Despite the Pydantic field description saying `(or Zuvo whatsapp_number ID)`, the query filters strictly on `WhatsAppNumber.meta_phone_number_id == req.phone_number_id`.

8. **Exact-match `customer_phone` filter in Customer 360° (`app/services/dashboard_service.py`)**
   - `auth.py` and `messages.py` normalize 10-digit Indian numbers to E.164 (`+91...`), while `ingestion_service.py` stores `msg.from_` verbatim (Meta webhooks omit the leading `+`).
   - Prefer filtering by `customer_id` when possible, or be mindful of `+` prefix differences when querying `customer_phone`.

9. **CORS origins for Vite (`config/config.yaml`)**
   - `allowed_origins` allows `http://localhost:3000`, `http://localhost:8000`, and `http://127.0.0.1:3000`. If Vite falls back to port `5173`, API requests fail CORS unless accessed via Vite's `/api` proxy or added to `allowed_origins`.

10. **`tenant_id` query param is ignored on `/api/v1/dashboard/*`**
    - Retained only for backwards compatibility; the backend always scopes strictly to `current_user.tenant_id` from the verified JWT.

11. **Use `.venv\Scripts\python.exe` for tests**
    - The global Python 3.12 lacks `greenlet` (needed by `sqlalchemy[asyncio]`); run tests with `.venv\Scripts\python.exe -m pytest tests/ -v`. `tests/test_g6_dashboard_filter.py` includes JWT auth headers for both `OWNER` and `WORKER` RBAC checks.
