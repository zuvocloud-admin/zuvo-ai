# ZuvoCloud AWS Deployment

Idempotent boto3 deployment for the ZuvoCloud WhatsApp platform (FastAPI API + React/nginx frontend + PostgreSQL 16 + Redis 7) in `ap-south-1` (Mumbai).

## Architecture

- **CloudFront** (`*.cloudfront.net` default TLS cert) — HTTPS termination for the React app and Meta WhatsApp webhook.
- **Application Load Balancer** — Routes `/api/*`, `/docs`, `/redoc`, and `/openapi.json` to FastAPI; all other routes to React/nginx.
- **ECS Fargate (`zuvo-ai-cluster`)**
  - `zuvo-ai-api`: `0.25 vCPU / 0.5 GB` running FastAPI on port `8000` (health check: `/api/v1/health`).
  - `zuvo-ai-frontend`: `0.25 vCPU / 0.5 GB` running React/nginx on port `80` (uses `deploy/aws/nginx.aws.conf` during CodeBuild so local `frontend/nginx.conf` for Docker Compose stays unchanged).
- **RDS PostgreSQL 16** (`db.t4g.micro`, Single-AZ, 20 GB gp3, private security group).
- **ElastiCache Redis 7** (`cache.t4g.micro`, Single-node, private security group).
- **CodeBuild + S3 + ECR** — Uploads a sanitized source archive (excluding `.env`, `.git`, `.venv`, `node_modules`) to S3, builds both Docker images in CodeBuild, and pushes them to ECR.
- **SSM Parameter Store** — Stores `DATABASE_URL`, `REDIS_URL`, `DB_PASSWORD`, and `META_*` settings as encrypted `SecureString` parameters under `/zuvo-ai/`.
- **CloudWatch Logs** — `/ecs/zuvo-ai-api`, `/ecs/zuvo-ai-frontend`, `/codebuild/zuvo-ai-build` (7-day retention).

## Prerequisites

- Python 3.10+
- `boto3` (`pip install boto3`)
- `.env` populated at the repo root with:
  - `AWS_ACCESS_KEY_ID`
  - `AWS_SECRET_ACCESS_KEY`
  - `AWS_DEFAULT_REGION=ap-south-1` (defaults to `ap-south-1` if omitted)
  - `META_VERIFY_TOKEN`, `META_APP_SECRET`, `META_SYSTEM_USER_TOKEN`, `META_PHONE_NUMBER_ID`, `META_WABA_ID`, `META_API_VERSION`, `REQUIRE_HMAC_VERIFICATION`

## Usage

```bash
python deploy/aws/deploy.py
```

The script is idempotent — re-running it updates images, SSM parameters, task definitions, and services in place, and writes non-secret outputs to `deploy/aws/outputs.json`.

## Meta WhatsApp Webhook Setup

1. Log in at https://developers.facebook.com.
2. Go to **My Apps → your app → WhatsApp → Configuration → Webhook → Edit**.
3. **Callback URL:** the `webhook_url` printed at the end of deployment (ending in `/api/v1/whatsapp/webhook`).
4. **Verify token:** the value of `META_VERIFY_TOKEN` in `.env`.
5. Click **Verify and save**, then subscribe to the **`messages`** field.
