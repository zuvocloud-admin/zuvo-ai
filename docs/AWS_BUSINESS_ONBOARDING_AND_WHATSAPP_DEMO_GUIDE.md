# ZuvoCloud AWS Business Onboarding & Live WhatsApp Demo Guide

End-to-end runbook for onboarding a new business onto the live AWS deployment of **ZuvoCloud**, connecting a real **Meta WhatsApp Business Cloud API** account/number, and running a live demo (Owner Console + isolated Salesman Inbox + inbound/outbound WhatsApp messaging).

---

## Live AWS Deployment Reference (Non-Secret)

From `deploy/aws/outputs.json`:

| Item | Value |
| :--- | :--- |
| **AWS Region** | `ap-south-1` (Mumbai) |
| **App URL (HTTPS)** | `https://d31q1d06h8en6j.cloudfront.net` |
| **Health Check URL** | `https://d31q1d06h8en6j.cloudfront.net/api/v1/health` |
| **Meta Webhook Callback URL** | `https://d31q1d06h8en6j.cloudfront.net/api/v1/whatsapp/webhook` |
| **API Docs (Swagger)** | `https://d31q1d06h8en6j.cloudfront.net/docs` |
| **ECS Cluster** | `zuvo-ai-cluster` |
| **ECS Services** | `zuvo-ai-api` (port `8000`), `zuvo-ai-frontend` (port `80`) |
| **CloudWatch Log Groups** | `/ecs/zuvo-ai-api`, `/ecs/zuvo-ai-frontend`, `/codebuild/zuvo-ai-build` |
| **SSM Parameter Prefix** | `/zuvo-ai/` (all values stored as `SecureString`) |
| **RDS PostgreSQL 16** | `zuvo-ai-pg` (`zuvo_db`) |
| **ElastiCache Redis 7** | `zuvo-ai-redis` |
| **CloudFront Distribution ID** | `E12RIZL8QGSUTF` |

> [!NOTE]
> Verify the deployment is healthy before starting onboarding:
> ```powershell
> curl https://d31q1d06h8en6j.cloudfront.net/api/v1/health
> ```
> Expected response: `"status": "healthy"`, `"database": "healthy"`, `"redis_cache": "connected"`.

---

## Architecture Overview: The 3 Places Where Configuration Lives

| Layer | Where It Lives | What You Configure |
| :--- | :--- | :--- |
| **1. Meta Developer Portal & Business Suite** | `developers.facebook.com` & `business.facebook.com` | WhatsApp App, Phone Number / Test Number, Webhook Callback URL, Verify Token, `messages` subscription, permanent System User Access Token |
| **2. AWS Environment (Global Platform Defaults)** | SSM Parameter Store `/zuvo-ai/*` → ECS `zuvo-ai-api` | `META_VERIFY_TOKEN`, `META_APP_SECRET`, `META_SYSTEM_USER_TOKEN`, `META_PHONE_NUMBER_ID`, `META_WABA_ID`, `META_API_VERSION`, `REQUIRE_HMAC_VERIFICATION` |
| **3. ZuvoCloud Application (Per-Business Data)** | Web UI (`Register Business` & `Team & Lines`) → PostgreSQL | Business Tenant, Owner login, Salesmen/Managers logins, each line's `meta_phone_number_id`, `waba_id`, display number, worker assignment, and optional encrypted per-WABA Access Token |

> [!TIP]
> **No AWS redeploy is needed to onboard a new business** if the business shares your existing Meta App webhook and you store its permanent System User Token on the line itself via **Team & Lines** (stored Fernet-encrypted in `whatsapp_numbers.access_token_encrypted`). You only need AWS changes when updating global Meta App credentials (`META_VERIFY_TOKEN`, `META_APP_SECRET`, default `META_SYSTEM_USER_TOKEN`, or `REQUIRE_HMAC_VERIFICATION`).

---

## Part 1: AWS Configuration Changes (One-Time / When Changing Meta App Settings)

Perform this part **only** if:
- You are connecting ZuvoCloud to a new Meta App (different `META_APP_SECRET` or `META_VERIFY_TOKEN`),
- You want to rotate the global fallback `META_SYSTEM_USER_TOKEN`, or
- You want to enable/disable HMAC webhook verification (`REQUIRE_HMAC_VERIFICATION`).

### Step 1.1: Confirm SSM Parameters Under `/zuvo-ai/`

The deployment script (`deploy/aws/deploy.py`) manages these `SecureString` parameters in region `ap-south-1`:

| SSM Parameter Name | Purpose |
| :--- | :--- |
| `/zuvo-ai/DATABASE_URL` | Async PostgreSQL connection string (auto-managed) |
| `/zuvo-ai/REDIS_URL` | Redis URL for `wamid` idempotency deduplication (auto-managed) |
| `/zuvo-ai/DB_PASSWORD` | RDS master password (auto-generated once) |
| `/zuvo-ai/JWT_SECRET_KEY` | Signing key for login JWTs (auto-generated once if not in `.env`) |
| `/zuvo-ai/TOKEN_ENCRYPTION_KEY` | Fernet key used to encrypt per-WABA tokens saved in UI (auto-generated once if not in `.env`) |
| `/zuvo-ai/META_VERIFY_TOKEN` | Must match **Verify token** entered in Meta Webhook config |
| `/zuvo-ai/META_APP_SECRET` | Meta App Secret used to validate `X-Hub-Signature-256` HMAC headers |
| `/zuvo-ai/META_SYSTEM_USER_TOKEN` | Global fallback permanent token for outbound WhatsApp replies |
| `/zuvo-ai/META_PHONE_NUMBER_ID` | Default fallback Meta Phone Number ID (if a non-numeric placeholder PNID is ever used) |
| `/zuvo-ai/META_WABA_ID` | Default WhatsApp Business Account ID |
| `/zuvo-ai/META_API_VERSION` | Meta Graph API version (e.g. `v20.0`) |
| `/zuvo-ai/REQUIRE_HMAC_VERIFICATION` | `true` for strict signature validation in production, `false` only for controlled testing |

> [!WARNING]
> **Do not change `/zuvo-ai/TOKEN_ENCRYPTION_KEY`** after saving per-WABA custom tokens in the UI. Changing it makes previously saved `access_token_encrypted` values unreadable until re-entered.

### Step 1.2: Update AWS Parameters (Choose Option A or Option B)

#### Option A: Fast Update via AWS SSM + ECS Restart (No Docker Rebuild)

Use this when only environment values changed (takes ~1–2 minutes):

```powershell
# 1. Update only the parameter(s) you need to change (replace placeholders)
aws ssm put-parameter --region ap-south-1 --name "/zuvo-ai/META_VERIFY_TOKEN" --type "SecureString" --overwrite --value "<YOUR_META_VERIFY_TOKEN>"
aws ssm put-parameter --region ap-south-1 --name "/zuvo-ai/META_APP_SECRET" --type "SecureString" --overwrite --value "<YOUR_META_APP_SECRET>"
aws ssm put-parameter --region ap-south-1 --name "/zuvo-ai/META_SYSTEM_USER_TOKEN" --type "SecureString" --overwrite --value "<YOUR_PERMANENT_SYSTEM_USER_TOKEN>"
aws ssm put-parameter --region ap-south-1 --name "/zuvo-ai/REQUIRE_HMAC_VERIFICATION" --type "SecureString" --overwrite --value "true"

# 2. Force ECS API service to restart tasks and pull the new SSM values
aws ecs update-service --region ap-south-1 --cluster zuvo-ai-cluster --service zuvo-ai-api --force-new-deployment

# 3. Wait until the API task finishes rolling out
aws ecs wait services-stable --region ap-south-1 --cluster zuvo-ai-cluster --services zuvo-ai-api
```

You can also update parameters in the **AWS Console**:
1. Open **AWS Systems Manager → Parameter Store** (ensure region is **Asia Pacific (Mumbai) `ap-south-1`**).
2. Click the parameter under `/zuvo-ai/` → **Edit** → paste new value → **Save changes**.
3. Open **Amazon ECS → Clusters → `zuvo-ai-cluster` → Services → `zuvo-ai-api` → Update** → check **Force new deployment** → **Update**.

#### Option B: Full Sync via `.env` + Deploy Script

If you also changed application code or want `.env` to remain your source of truth:

1. Update the keys in your local gitignored `.env` at the repo root (never commit `.env`).
2. Run:
   ```powershell
   python deploy/aws/deploy.py
   ```
   The script is idempotent: it rebuilds Docker images via CodeBuild, syncs SSM parameters from `.env`, updates ECS task definitions, and refreshes `deploy/aws/outputs.json`.

### Step 1.3: Verify Webhook Endpoint Is Reachable on AWS

Run this smoke test (replace `<YOUR_META_VERIFY_TOKEN>` with the exact value in `/zuvo-ai/META_VERIFY_TOKEN`):

```powershell
curl "https://d31q1d06h8en6j.cloudfront.net/api/v1/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=<YOUR_META_VERIFY_TOKEN>&hub.challenge=123456"
```

Expected output: HTTP `200` with plain-text body `123456`.

---

## Part 2: Meta Developer Account & WhatsApp Business Setup

### Step 2.1: Create or Select Your Meta Developer App

1. Open [developers.facebook.com](https://developers.facebook.com/) and sign in.
2. Go to **My Apps** → select your existing ZuvoCloud app (or click **Create App** → **Other** → **Business** → enter app name → link your **Meta Business Portfolio / Business Account**).
3. In the App Dashboard, confirm **WhatsApp** is added under Products (if not, click **Set up** on the **WhatsApp** tile).
4. Copy the **App Secret** from **App Settings → Basic** (needed for `/zuvo-ai/META_APP_SECRET` if `REQUIRE_HMAC_VERIFICATION=true`).

### Step 2.2: Set Up the WhatsApp Business Phone Number

You have two options for demos:

#### Option A: Demo with Meta's Free Test Number (Fastest, 2 Minutes)
1. Go to **WhatsApp → API Setup**.
2. Note down:
   - **Phone number ID** (numeric, e.g., `104928374928194`)
   - **WhatsApp Business Account ID (WABA ID)** (numeric)
   - **Test phone number** (display number shown in **From**)
3. Under **To → Manage phone number list**, add **every personal WhatsApp number** you will use to send/receive demo messages and verify each with OTP.

> [!IMPORTANT]
> In Meta's sandbox/test mode, outbound messages to any number **not** in the allowed list fail with:
> `Recipient phone number not in allowed list`.

#### Option B: Connect a Real Business Phone Number (Client Pilot / Live Demo)
1. Go to **WhatsApp → API Setup** → **Step 5: Add a phone number** (click **Add phone number**).
2. Enter the business **Display Name**, **Category**, and **Description**.
3. Enter the dedicated SIM/business number (with country code, e.g. `+91 ...`) and verify via **SMS OTP** or **Voice call**.
4. Copy the generated:
   - **Phone number ID** (numeric — **required** for ZuvoCloud routing)
   - **WhatsApp Business Account ID (WABA ID)** (numeric)
5. Register the number if prompted, and ensure the business profile/payment method is configured inside **WhatsApp Manager** for business-initiated conversations.

> [!CAUTION]
> **Dedicated Number Rule:** A phone number registered on the standard **WhatsApp Cloud API** cannot be active simultaneously in the consumer WhatsApp mobile app on a phone. Always use a dedicated SIM or virtual number (unless explicitly onboarded to Meta Coexistence).

### Step 2.3: Generate a Permanent System User Access Token

Temporary tokens from **API Setup** expire in **24 hours**. Generate a permanent token instead:

1. Open [business.facebook.com/settings](https://business.facebook.com/settings) (Meta Business Settings).
2. Go to **Users → System Users → Add**.
3. Name it (e.g., `zuvo-whatsapp-api`), choose role **Admin**, and create it.
4. Select the system user → **Assign Assets**:
   - **Apps** → select your ZuvoCloud app → toggle **Full control** (Manage app).
   - **WhatsApp Accounts** → select the business's WABA → toggle **Full control**.
5. Click **Generate New Token**:
   - Select your ZuvoCloud app.
   - Expiration: **Never**.
   - Check permissions:
     - `whatsapp_business_messaging`
     - `whatsapp_business_management`
6. Copy and store the token securely — you will either:
   - Paste it per-line in ZuvoCloud's **Team & Lines** modal (best for onboarding multiple independent businesses/WABAs), **or**
   - Store it globally in AWS SSM `/zuvo-ai/META_SYSTEM_USER_TOKEN`.

### Step 2.4: Configure the Meta Webhook & Subscribe to `messages`

1. In [developers.facebook.com](https://developers.facebook.com/), open your app → **WhatsApp → Configuration**.
2. Next to **Webhook**, click **Edit**:
   - **Callback URL:**
     ```text
     https://d31q1d06h8en6j.cloudfront.net/api/v1/whatsapp/webhook
     ```
   - **Verify token:** Exact value stored in AWS SSM `/zuvo-ai/META_VERIFY_TOKEN`.
3. Click **Verify and save**. (Meta sends a `GET` request to CloudFront → ALB → ECS `zuvo-ai-api`.)
4. Under **Webhook fields**, click **Manage** → locate **`messages`** → toggle **Subscribe** ON.

> [!NOTE]
> If onboarding a **second** business with its own separate **Meta App**, remember that each Meta App must point its Webhook to `https://d31q1d06h8en6j.cloudfront.net/api/v1/whatsapp/webhook`. If that second Meta App has a different `META_APP_SECRET`, set `REQUIRE_HMAC_VERIFICATION=false` during multi-app testing (single global secret is currently validated in `app/core/security.py`), OR connect all pilot business WABAs under one Meta App / Tech Provider app with a single `META_APP_SECRET`.

### Step 2.5: Meta App Mode & Demo Checklist

- **Development Mode:** Works only for app admins/developers/testers and allowed recipient numbers.
- **Live Mode:** Required to receive/reply to arbitrary real customer WhatsApp numbers (requires Privacy Policy URL, App Icon, and Business Verification if applicable in Meta).
- **24-Hour Customer Care Window:** Free-form text replies from ZuvoCloud's **ReplyComposer** are delivered by Meta only within **24 hours** of the customer's last inbound message. During demos, **always send an inbound WhatsApp message from the customer's phone first**.

---

## Part 3: Onboard the Business Inside ZuvoCloud (Application Steps)

Open the live AWS app: **`https://d31q1d06h8en6j.cloudfront.net`**

### Step 3.1: Register the Business Tenant (Creates Owner Account)

1. On the login screen, switch to the **Register Business** tab.
2. Fill in:
   - **Business Name** (e.g., `Jaipur Timber House`)
   - **City** (optional, e.g., `Jaipur`)
   - **Owner Name** (e.g., `Rajesh Agarwal`)
   - **Phone Number** (10-digit Indian number or E.164 like `+919829012345`)
   - **Email** (optional, used for login alongside phone number)
   - **Password** (minimum **8 characters**)
3. Submit. ZuvoCloud automatically:
   - Creates the isolated `Tenant` record (UUID `tenant_id`).
   - Creates the `OWNER` user account with scrypt password hashing.
   - Logs the owner in with a JWT Bearer session.

### Step 3.2: Add Salesmen / Managers (Team Setup)

1. Click **Team & Lines** in the top header (visible only to `OWNER`).
2. Stay on the **Members** tab.
3. Fill out the Add Member form for each staff member:
   - **Full name** (e.g., `Amit Sharma`)
   - **Mobile** (e.g., `9829022222` — stored normalized as `+919829022222`)
   - **Department / Designation** (e.g., `Showroom Sales`, `Dispatch`, `Accounts`)
   - **Email** (optional)
   - **Temp password** (minimum **6 characters**)
   - **Role**: `WORKER` (strictly isolated to their own WhatsApp line) or `MANAGER` (can view/reply across all lines in the business, no team/line admin)
   - Uncheck auto-creating a placeholder line if you are immediately going to attach the real Meta Phone Number ID in Step 3.3 (or leave it checked and edit that placeholder line in Step 3.3).
4. Submit. Note the login credentials so you can demonstrate role-based isolation later.

> [!NOTE]
> Password resets and activate/deactivate toggles are available right inside the **Members** list (owners cannot deactivate their own account).

### Step 3.3: Connect the Real WhatsApp Business Line

1. Inside **Team & Lines**, switch to the **WhatsApp Lines** tab.
2. You can verify the **Webhook URL** shown at the top matches `https://d31q1d06h8en6j.cloudfront.net/api/v1/whatsapp/webhook` (with a copy button).
3. Either **edit** an auto-created `PNID_PENDING_*` line **or** add a new line using:
   - **Display Number:** The WhatsApp business number (e.g., `+919829011111` or Meta's test number).
   - **Meta Phone Number ID:** Exact numeric **Phone number ID** from Meta **API Setup** (Step 2.2).
     - *Critical:* Inbound routing matches strictly on `meta_phone_number_id` + `status == "ACTIVE"`. Never leave a `PNID_PENDING_*` placeholder if you expect real inbound messages.
   - **WABA ID:** Numeric WhatsApp Business Account ID from Meta (recommended).
   - **Label:** Friendly name (e.g., `Showroom Main Line`).
   - **Assigned Team Member:** Select the salesman (`WORKER`) who owns this line.
   - **Custom Access Token (optional, encrypted):** Paste the business's permanent System User Access Token from Step 2.3 if it uses its **own** WABA/token (otherwise leave blank to use the global AWS SSM `/zuvo-ai/META_SYSTEM_USER_TOKEN`).
4. Save. Verify the line shows status **`ACTIVE`** and is no longer marked as a placeholder.

> [!WARNING]
> Each **Meta Phone Number ID** is globally unique across ZuvoCloud (`UNIQUE` constraint on `whatsapp_numbers.meta_phone_number_id`). If that ID is already connected to another test tenant, pause/edit the old line first so it doesn't return HTTP `409 Conflict`.

---

## Part 4: Pre-Demo Verification & Live Test Script

Run these checks **before** getting on a call with the customer.

### Step 4.1: Synthetic Smoke Test (No Real Phone Needed)
1. Logged in as `OWNER`, click **Simulate** in the top header.
2. Pick the connected WhatsApp line (uses its `meta_phone_number_id`).
3. Enter a customer name, phone number, and message (e.g., `"Need quote for 20 chairs"`).
4. Submit → within 3 seconds (auto-refresh polling), the message appears in:
   - Conversations list (left panel)
   - Chat timeline (center panel)
   - Customer 360° drawer (right panel)
   - Top KPI cards

### Step 4.2: Real Inbound WhatsApp Test
1. From a **personal smartphone** (added to Meta's tester allowed list if in Dev Mode), send a WhatsApp message to the connected Business WhatsApp number (e.g., `"Hello, need price list for showroom items"`).
2. Within ~2–5 seconds, check the ZuvoCloud dashboard — the message should appear under the assigned salesman's name with `INBOUND` direction.
3. Optional — inspect live AWS API logs to confirm routing:
   ```powershell
   aws logs tail /ecs/zuvo-ai-api --region ap-south-1 --since 10m --follow
   ```
   Look for:
   - `WhatsApp webhook received`
   - `Resolved routing: phone_number_id=<ID> -> Tenant='<Business Name>', Worker='<Staff Name>'`
   - `Message processed successfully`

### Step 4.3: Real Outbound WhatsApp Reply Test
1. Click the customer thread in the left sidebar.
2. In the **ReplyComposer** below the timeline:
   - Confirm **To** is the customer's phone number (e.g. `9198XXXXXXXX`).
   - Confirm **From** is the connected active WhatsApp line.
   - Type a reply (or click a Hinglish quick template) and click Send (`Ctrl+Enter` / `Cmd+Enter`).
3. Verify the customer receives the reply on their real WhatsApp app and the message appears as `OUTBOUND` in the timeline.

### Step 4.4: Demonstrate RBAC & Multi-Line Isolation (Wow Moment for Owners)
1. Log out of the **Owner** account (or open an Incognito window).
2. Log in as one of the **Salesmen (`WORKER`)** created in Step 3.2 (using mobile number or email + password).
3. Point out:
   - Header switches to **Salesman Inbox** badge.
   - **Team & Lines** button and Owner KPI cards are hidden.
   - Only that salesman's assigned WhatsApp line, customers, and threads are visible.
4. Switch back to the **Owner Console** and demonstrate:
   - **Worker Filter** (view one salesman's chats).
   - **Customer 360°** (click a customer to see all conversations across multiple staff lines unified in one timeline).

---

## Part 5: Troubleshooting Guide

| Symptom | Root Cause | Fix |
| :--- | :--- | :--- |
| Meta **Verify and save** fails (`403` / timeout) | `Verify token` in Meta does not match `/zuvo-ai/META_VERIFY_TOKEN`, or wrong URL | Test the `curl` handshake in Step 1.3; check exact URL ends with `/api/v1/whatsapp/webhook` and no trailing slash/spaces. |
| Webhook POST returns `401 Invalid signature` | `REQUIRE_HMAC_VERIFICATION=true` and `/zuvo-ai/META_APP_SECRET` doesn't match the Meta App sending the webhook | Update `/zuvo-ai/META_APP_SECRET` in SSM and force new ECS deployment on `zuvo-ai-api`. |
| Inbound message sent on WhatsApp, nothing appears in dashboard | `meta_phone_number_id` in ZuvoCloud doesn't match Meta's numeric Phone Number ID, or line status is not `ACTIVE`, or `messages` field isn't subscribed | Check `/ecs/zuvo-ai-api` logs for `Dropping message batch for unmapped Phone Number ID`. Confirm exact ID in **Team & Lines → WhatsApp Lines** and confirm **`messages`** is subscribed in Meta. |
| Outbound reply fails with `Recipient phone number not in allowed list` | Meta App is in sandbox/test mode and recipient isn't verified | Add recipient's mobile number in Meta **WhatsApp → API Setup → To → Manage phone number list**. |
| Outbound reply succeeds in API (`200`), customer never gets it | Outside the 24-hour customer care window | Send a fresh inbound message from the customer's WhatsApp first, then reply. |
| Outbound reply fails with `Meta API Error 401` (OAuthException) | Temporary 24-hr token expired or missing permissions | Generate a **Permanent** System User Token (`whatsapp_business_messaging` + `whatsapp_business_management`) and update the line's custom token in **Team & Lines** (or `/zuvo-ai/META_SYSTEM_USER_TOKEN` + ECS restart). |
| `409 Conflict` when saving Phone Number ID | That `meta_phone_number_id` is already assigned to another tenant/line | Pause/rename/remove the old placeholder or duplicate test line first. |
| Customer 360° phone search misses some inbound messages | Meta webhooks send `from` without `+` (e.g., `9194...`), outbound stores `+9194...` | Filter using the **Customer dropdown** (`customer_id`) instead of raw phone string search. |
| Need to check backend errors live | ECS container logs | Run `aws logs tail /ecs/zuvo-ai-api --region ap-south-1 --since 30m` or check **CloudWatch → Log groups → `/ecs/zuvo-ai-api`**. |

---

## Quick Onboarding Checklist (Print / Share Before Every Demo)

- [ ] `https://d31q1d06h8en6j.cloudfront.net/api/v1/health` returns `"status": "healthy"`
- [ ] Meta Webhook Callback URL = `https://d31q1d06h8en6j.cloudfront.net/api/v1/whatsapp/webhook` and verified
- [ ] Meta Webhook field **`messages`** is subscribed
- [ ] Permanent System User Token generated (`whatsapp_business_messaging`, `whatsapp_business_management`)
- [ ] If using Meta test number / Dev Mode: all demo participant phones added to Meta's allowed list
- [ ] AWS SSM `/zuvo-ai/META_*` verified (only needed if changing global Meta App)
- [ ] Business registered via **Register Business** on ZuvoCloud
- [ ] Owner + at least 2 Salesmen (`WORKER`) created under **Team & Lines → Members**
- [ ] Real numeric Meta **Phone number ID** + **WABA ID** mapped to active line (no `PNID_PENDING_*`)
- [ ] Inbound test message from personal phone appeared in ZuvoCloud
- [ ] Outbound reply from ZuvoCloud received on personal phone
- [ ] Incognito **Salesman Inbox** login tested to confirm data isolation
