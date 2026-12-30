# ZuvoCloud Frontend & Deployment Reference

## Frontend Stack (`frontend/`)
- React 18 + TypeScript 5 + Vite 5 + Tailwind CSS 3 + `lucide-react`.
- Dev server (`frontend/vite.config.ts`): port `3000`, proxies `/api` to `process.env.VITE_API_URL || 'http://127.0.0.1:8010'`.
- Scripts:
  - `npm run dev` — start Vite dev server
  - `npm run build` — runs `tsc && vite build` (type-checks + bundles)
  - `npm run preview` — preview production bundle

## Key Frontend Files
- `src/services/api.ts`:
  - `API_BASE = '/api/v1'`, token stored in `localStorage` under `zuvo_auth_token`.
  - `authFetch()` injects `Authorization: Bearer <token>` and calls `unauthorizedHandler` on HTTP `401` (clears session and shows `LoginPage`).
  - Exposes typed wrappers for auth, team management, WhatsApp lines, health, tenants, customers, dashboard feed, outbound send, and inbound simulation.
- `src/types/index.ts`: all shared DTOs (`UserRole`, `AuthUser`, `TenantInfo`, `WhatsAppLineInfo`, `ManagedWhatsAppLine`, `TeamMemberInfo`, `DashboardFeedResponse`, `DashboardMessageItem`, `WorkerSummary`, `CustomerRecord`, `HealthStatus`).
- `src/App.tsx`:
  - Restores session via `/api/v1/auth/me` on mount.
  - Polls `/api/v1/dashboard/feed` every **3 seconds** when `autoRefresh` is enabled.
  - Role-split workspace:
    - `OWNER` / `MANAGER`: `MetricsCards`, `GateG6FilterBar` (worker isolation + Customer 360° + phone search), 3-column inbox (`ConversationsList`, `ChatTimeline` + `ReplyComposer`, `Customer360Drawer`).
    - `OWNER` only: `TeamManagementModal` (manage salesmen/managers, password resets, connect/edit/reassign WhatsApp lines + optional per-WABA token).
    - `WORKER` (Salesman): isolated "My WhatsApp Line(s)" summary bar + scoped 3-column inbox.
- `src/components/LoginPage.tsx`: tabbed Sign In (email or phone) and self-service Register Business flow.
- `src/components/ReplyComposer.tsx`: outbound send with Hinglish quick templates, `To` phone input, `From` line selector, `Ctrl+Enter`/`Cmd+Enter` shortcut.
- `src/components/SimulationModal.tsx`: injects synthetic inbound messages using `meta_phone_number_id` (not internal `number_id`).

## Local vs Docker vs AWS Nginx
- **Local Vite dev**: `frontend/vite.config.ts` proxies `/api` → `http://127.0.0.1:8010`.
- **Docker Compose** (`docker-compose.yml` + `frontend/nginx.conf`):
  - `frontend` on host `3000` → container `80` (nginx proxies `/api/` → `http://api:8000/api/`).
  - `api` on `8000`, `postgres:16-alpine` on `5432`, `redis:7-alpine` on `6379`.
- **AWS ECS Fargate** (`deploy/aws/deploy.py` + `deploy/aws/nginx.aws.conf`):
  - Region default: `ap-south-1` (Mumbai).
  - CloudFront (`*.cloudfront.net`) → ALB → routes `/api/*`, `/docs`, `/redoc`, `/openapi.json` to `zuvo-ai-api` (port `8000`), everything else to `zuvo-ai-frontend` (port `80`).
  - `deploy/aws/nginx.aws.conf` omits `/api/` proxy since ALB routes directly.
  - CodeBuild builds both images from a sanitized S3 zip archive (excludes `.git`, `.venv`, `venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.skills`, `.agents`, `dist`, `build`, `.env`, `zuvo_local.db`, `outputs.json`, `*.docx`, `*.pyc`, `*.pyo`, `*.db`, `*.sqlite*`).
  - RDS PostgreSQL 16 (`db.t4g.micro`), ElastiCache Redis 7 (`cache.t4g.micro`), SSM Parameter Store (`/zuvo-ai/*` SecureStrings), CloudWatch Logs (7-day retention).
  - Command: `python deploy/aws/deploy.py` (idempotent; writes non-secret outputs to `deploy/aws/outputs.json`).

## Seed & Utility Scripts (`scripts/`)
- `scripts/seed_data.py`: idempotent Jaipur hardware distributor seed (`Jaipur Hardware & Sanitary Distributors`, 1 owner, 5 workers, 5 WhatsApp lines, 3 customers). Note: does **not** set email/password hashes on seeded users — use `seed_furniture_demo.py` or register a business for UI login testing.
- `scripts/seed_furniture_demo.py`: idempotent furniture demo seed (`Royal Timber & Living Furniture`) with login credentials (`DEMO_OWNER_PASSWORD` / `DEMO_STAFF_PASSWORD`), 5 salesmen + WABA IDs, 4 customers, 14 realistic Hinglish messages.
- `scripts/test_webhook_simulation.py`: calls `seed()` + `IngestionService` + `DashboardService` directly (in-process DB test of Gate G6).
- `start_all.ps1` / `start_all.sh`: launches backend + frontend (check port gotcha in `gotchas.md`!).
- `start_whatsapp_tunnel.ps1` / `start_whatsapp_tunnel.sh`: starts ngrok tunnel for Meta webhook testing.
