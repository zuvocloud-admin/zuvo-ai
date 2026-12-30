"""Self-service business signup, password change, and Owner Team & WhatsApp Line CRUD.

Unified from Repo A's auth.py + team.py onto Repo B's RLS-enforced PostgreSQL schema
(`tenants`, `workers`, `whatsapp_numbers`, `users`, `memberships`, `audit_logs`).
"""
from __future__ import annotations

import re
import secrets
import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from zuvo_common.audit import write_audit
from zuvo_common.crypto import encrypt_secret
from zuvo_common.db import tenant_session
from zuvo_common.logging import get_logger
from zuvo_common.models import Membership, Tenant, User, WhatsAppNumber, Worker
from zuvo_common.passwords import hash_password, verify_password
from zuvo_common.phone import normalize_phone
from zuvo_common.security import Principal, issue_token
from zuvo_common.settings import Settings
from zuvo_common.tenancy import Role
from zuvo_common.web import current_principal

log = get_logger("dashboard-api.auth-team")


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "business"
    return f"{base}-{secrets.token_hex(2)}"


def _normalize_role(raw: str) -> Role:
    val = raw.strip().upper()
    if val == "WORKER":
        return Role.SALES_WORKER
    return Role(val)


def _placeholder_pnid(phone_digits: str) -> str:
    last10 = phone_digits[-10:]
    return f"PNID_PENDING_{last10}_{secrets.token_hex(2).upper()}"


def _serialize_line(n: WhatsAppNumber, worker_name: Optional[str]) -> dict:
    return {
        "number_id": str(n.id),
        "meta_phone_number_id": n.meta_phone_number_id,
        "waba_id": n.waba_id,
        "display_phone_number": n.display_phone_number,
        "label": n.label,
        "purpose": n.purpose,
        "assigned_worker": worker_name or "Unassigned",
        "worker_id": str(n.worker_id),
        "status": n.status,
        "has_custom_token": bool(n.access_token_encrypted),
        "is_placeholder": n.meta_phone_number_id.startswith("PNID_"),
    }


def _require_owner(principal: Principal) -> Principal:
    if principal.role != Role.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Owner permissions required")
    return principal


class RegisterBusinessRequest(BaseModel):
    business_name: str = Field(min_length=2, max_length=150)
    city: Optional[str] = Field(None, max_length=100)
    owner_name: str = Field(min_length=2, max_length=150)
    phone_number: str = Field(min_length=10, max_length=24)
    email: Optional[str] = Field(None, max_length=255)
    password: str = Field(min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=8, max_length=128)


class CreateMemberRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    phone_number: str = Field(min_length=10, max_length=24)
    email: Optional[str] = Field(None, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["SALES_WORKER", "WORKER", "MANAGER"] = "SALES_WORKER"
    designation: Optional[str] = Field(None, max_length=100)
    create_placeholder_line: bool = False


class UpdateMemberRequest(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=150)
    phone_number: Optional[str] = Field(None, min_length=10, max_length=24)
    is_active: Optional[bool] = None
    new_password: Optional[str] = Field(None, min_length=6, max_length=128)


class CreateWhatsAppLineRequest(BaseModel):
    display_phone_number: str = Field(min_length=10, max_length=24)
    meta_phone_number_id: Optional[str] = Field(None, max_length=64)
    waba_id: Optional[str] = Field(None, max_length=64)
    label: Optional[str] = Field(None, max_length=100)
    purpose: Optional[str] = Field("sales", max_length=16)
    assigned_user_id: Optional[str] = None
    access_token: Optional[str] = Field(None, max_length=2048)


class UpdateWhatsAppLineRequest(BaseModel):
    display_phone_number: Optional[str] = Field(None, min_length=10, max_length=24)
    meta_phone_number_id: Optional[str] = Field(None, max_length=64)
    waba_id: Optional[str] = Field(None, max_length=64)
    label: Optional[str] = Field(None, max_length=100)
    assigned_user_id: Optional[str] = None
    status: Optional[Literal["ACTIVE", "PAUSED", "REVOKED"]] = None
    access_token: Optional[str] = Field(None, max_length=2048)
    clear_custom_token: bool = False
    release_pnid: bool = False


def build_auth_team_router(settings: Settings, sm: async_sessionmaker[AsyncSession]) -> APIRouter:
    r = APIRouter(prefix="/api/v1", tags=["Auth & Team Management"])

    def _safe_phone(raw: str) -> str:
        try:
            return normalize_phone(raw)
        except ValueError:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Please enter a valid mobile number (10 digits or with country code like +91...).",
            )

    # ------------------------------------------------------------ signup
    @r.post("/auth/register-business", status_code=status.HTTP_201_CREATED)
    async def register_business(body: RegisterBusinessRequest):
        if not settings.allow_self_signup:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Self-service business signup is disabled")

        phone_digits = _safe_phone(body.phone_number)
        email = (body.email.strip().lower() if body.email and body.email.strip() else f"{phone_digits}@phone.zuvocloud.local")
        now = datetime.now(timezone.utc)

        async with sm() as s:
            if (await s.execute(select(User.id).where(User.phone_number == phone_digits))).first():
                raise HTTPException(status.HTTP_409_CONFLICT, "This mobile number is already registered. Please sign in instead.")
            if (await s.execute(select(User.id).where(func.lower(User.email) == email))).first():
                raise HTTPException(status.HTTP_409_CONFLICT, "This email address is already registered. Please sign in instead.")

        tenant_id = str(uuid.uuid4())
        worker_id = str(uuid.uuid4())
        user_id = str(uuid.uuid4())
        slug = _slugify(body.business_name)

        # Tenants/workers/audit_logs have FORCE RLS -> scope transaction to the new tenant_id (no BYPASSRLS needed).
        async with tenant_session(sm, tenant_id) as ts:
            ts.add(Tenant(
                id=tenant_id,
                slug=slug,
                name=body.business_name.strip(),
                city=(body.city or "").strip() or None,
                currency="INR",
                status="ACTIVE",
                onboarded_at=now,
            ))
            await ts.flush()
            ts.add(Worker(
                id=worker_id,
                tenant_id=tenant_id,
                worker_key=f"owner-{secrets.token_hex(3)}",
                display_name=body.owner_name.strip(),
                role=Role.OWNER.value,
                whatsapp_phone=phone_digits,
                is_active=True,
            ))
            await ts.flush()
            await write_audit(
                ts, tenant_id, "BUSINESS_REGISTERED", f"user:{email}", "tenant", tenant_id,
                {"business_name": body.business_name.strip(), "owner_phone": phone_digits},
            )

        async with sm() as s:
            s.add(User(
                id=user_id,
                email=email,
                phone_number=phone_digits,
                display_name=body.owner_name.strip(),
                password_hash=hash_password(body.password),
                is_active=True,
                last_login_at=now,
            ))
            await s.flush()
            s.add(Membership(
                id=str(uuid.uuid4()),
                user_id=user_id,
                tenant_id=tenant_id,
                role=Role.OWNER.value,
                worker_id=worker_id,
            ))
            await s.commit()

        principal = Principal(subject=f"user:{email}", tenant_id=tenant_id, role=Role.OWNER, worker_id=worker_id)
        token = issue_token(settings.jwt_secret, principal, settings.jwt_ttl_seconds)
        return {
            "access_token": token,
            "token_type": "bearer",
            "tenant_id": tenant_id,
            "role": Role.OWNER.value,
            "worker_id": worker_id,
            "email": email,
            "display_name": body.owner_name.strip(),
            "tenants": [{"tenant_id": tenant_id, "name": body.business_name.strip(), "role": Role.OWNER.value}],
        }

    @r.post("/auth/change-password")
    async def change_password(body: ChangePasswordRequest, principal: Principal = Depends(current_principal)):
        if not principal.subject.startswith("user:"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "only password users can change password")
        email = principal.subject[5:].strip().lower()
        async with sm() as s:
            user = (await s.execute(select(User).where(func.lower(User.email) == email))).scalar_one_or_none()
            if not user or not verify_password(body.current_password, user.password_hash):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
            user.password_hash = hash_password(body.new_password)
            await s.commit()
        async with tenant_session(sm, principal.tenant_id) as ts:
            await write_audit(ts, principal.tenant_id, "PASSWORD_CHANGED", principal.subject, "user", str(user.id), {})
        return {"status": "ok", "message": "Password updated successfully"}

    # ------------------------------------------------------------- team
    @r.get("/team/overview")
    async def team_overview(principal: Principal = Depends(current_principal)):
        _require_owner(principal)
        async with tenant_session(sm, principal.tenant_id) as ts:
            workers = (await ts.execute(select(Worker).order_by(Worker.created_at))).scalars().all()
            lines = (await ts.execute(select(WhatsAppNumber))).scalars().all()

        async with sm() as s:
            mems = (await s.execute(
                select(Membership, User)
                .join(User, User.id == Membership.user_id)
                .where(Membership.tenant_id == principal.tenant_id)
            )).all()
        user_by_worker = {str(m.worker_id): u for m, u in mems if m.worker_id}
        worker_by_id = {str(w.id): w for w in workers}
        count_by_worker: dict[str, int] = {}
        for ln in lines:
            if ln.status == "ACTIVE":
                count_by_worker[str(ln.worker_id)] = count_by_worker.get(str(ln.worker_id), 0) + 1

        return {
            "members": [
                {
                    "user_id": str(w.id),
                    "worker_id": str(w.id),
                    "full_name": w.display_name,
                    "email": user_by_worker[str(w.id)].email if str(w.id) in user_by_worker else None,
                    "phone_number": (user_by_worker[str(w.id)].phone_number if str(w.id) in user_by_worker else None) or w.whatsapp_phone,
                    "role": w.role,
                    "is_active": w.is_active,
                    "assigned_lines_count": count_by_worker.get(str(w.id), 0),
                    "last_login_at": (
                        user_by_worker[str(w.id)].last_login_at.isoformat()
                        if str(w.id) in user_by_worker and user_by_worker[str(w.id)].last_login_at
                        else None
                    ),
                }
                for w in workers
            ],
            "whatsapp_lines": [
                _serialize_line(ln, worker_by_id[str(ln.worker_id)].display_name if str(ln.worker_id) in worker_by_id else None)
                for ln in lines
            ],
        }

    @r.post("/team/members", status_code=status.HTTP_201_CREATED)
    async def create_member(body: CreateMemberRequest, principal: Principal = Depends(current_principal)):
        _require_owner(principal)
        phone_digits = _safe_phone(body.phone_number)
        role = _normalize_role(body.role)
        email = (body.email.strip().lower() if body.email and body.email.strip() else f"{phone_digits}@phone.zuvocloud.local")

        async with sm() as s:
            if (await s.execute(select(User.id).where(User.phone_number == phone_digits))).first():
                raise HTTPException(status.HTTP_409_CONFLICT, "A user with this mobile number already exists.")
            if (await s.execute(select(User.id).where(func.lower(User.email) == email))).first():
                raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email address already exists.")

        worker_id = str(uuid.uuid4())
        user_id = str(uuid.uuid4())
        created_line_id: Optional[str] = None

        async with tenant_session(sm, principal.tenant_id) as ts:
            ts.add(Worker(
                id=worker_id,
                tenant_id=principal.tenant_id,
                worker_key=f"{re.sub(r'[^a-z0-9]+', '-', body.full_name.lower()).strip('-')[:24] or 'staff'}-{secrets.token_hex(2)}",
                display_name=body.full_name.strip(),
                role=role.value,
                whatsapp_phone=phone_digits,
                is_active=True,
            ))
            await ts.flush()
            if body.create_placeholder_line:
                created_line_id = str(uuid.uuid4())
                ts.add(WhatsAppNumber(
                    id=created_line_id,
                    tenant_id=principal.tenant_id,
                    worker_id=worker_id,
                    meta_phone_number_id=_placeholder_pnid(phone_digits),
                    waba_id="WABA_PENDING",
                    display_phone_number=phone_digits,
                    label=body.designation or f"{body.full_name.strip()} Line",
                    purpose="sales",
                    status="ACTIVE",
                ))
            await write_audit(
                ts, principal.tenant_id, "TEAM_MEMBER_CREATED", principal.subject, "worker", worker_id,
                {"role": role.value, "phone_number": phone_digits},
            )

        async with sm() as s:
            s.add(User(
                id=user_id,
                email=email,
                phone_number=phone_digits,
                display_name=body.full_name.strip(),
                password_hash=hash_password(body.password),
                is_active=True,
            ))
            await s.flush()
            s.add(Membership(
                id=str(uuid.uuid4()),
                user_id=user_id,
                tenant_id=principal.tenant_id,
                role=role.value,
                worker_id=worker_id,
            ))
            await s.commit()

        return {"status": "ok", "worker_id": worker_id, "whatsapp_line_id": created_line_id}

    @r.patch("/team/members/{worker_id}")
    async def update_member(worker_id: str, body: UpdateMemberRequest, principal: Principal = Depends(current_principal)):
        _require_owner(principal)
        if body.is_active is False and worker_id == principal.worker_id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot deactivate your own owner account.")

        async with tenant_session(sm, principal.tenant_id) as ts:
            w = await ts.get(Worker, worker_id)
            if not w:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Team member not found")
            if body.full_name is not None:
                w.display_name = body.full_name.strip()
            if body.phone_number is not None:
                w.whatsapp_phone = _safe_phone(body.phone_number)
            if body.is_active is not None:
                w.is_active = body.is_active
            await write_audit(
                ts, principal.tenant_id, "TEAM_MEMBER_UPDATED", principal.subject, "worker", worker_id,
                {"is_active": w.is_active, "password_reset": bool(body.new_password)},
            )

        async with sm() as s:
            mem = (await s.execute(
                select(Membership).where(Membership.tenant_id == principal.tenant_id, Membership.worker_id == worker_id)
            )).scalar_one_or_none()
            if mem:
                u = await s.get(User, str(mem.user_id))
                if u:
                    if body.full_name is not None:
                        u.display_name = body.full_name.strip()
                    if body.phone_number is not None:
                        u.phone_number = _safe_phone(body.phone_number)
                    if body.is_active is not None:
                        u.is_active = body.is_active
                    if body.new_password:
                        u.password_hash = hash_password(body.new_password)
                    await s.commit()

        return {"status": "ok"}

    # --------------------------------------------------- whatsapp lines
    async def _ensure_pnid_available(s: AsyncSession, pnid: str, ignore_number_id: Optional[str] = None) -> None:
        row = (await s.execute(text("SELECT tenant_id, number_id, status FROM lookup_pnid_owner(:p)"), {"p": pnid})).first()
        if row and str(row.number_id) != (ignore_number_id or ""):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This Meta Phone Number ID is already connected to an account.",
            )

    @r.post("/team/whatsapp-numbers", status_code=status.HTTP_201_CREATED)
    async def create_whatsapp_line(body: CreateWhatsAppLineRequest, principal: Principal = Depends(current_principal)):
        _require_owner(principal)
        phone_digits = _safe_phone(body.display_phone_number)
        pnid = (body.meta_phone_number_id or "").strip() or _placeholder_pnid(phone_digits)
        enc_token = (
            encrypt_secret(settings.encryption_seed, body.access_token.strip())
            if body.access_token and body.access_token.strip()
            else None
        )

        async with tenant_session(sm, principal.tenant_id) as ts:
            await _ensure_pnid_available(ts, pnid)
            target_worker_id = body.assigned_user_id or principal.worker_id
            if not target_worker_id:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "assigned_user_id is required")
            worker = await ts.get(Worker, target_worker_id)
            if not worker:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Assigned team member not found in your business.")

            wn = WhatsAppNumber(
                id=str(uuid.uuid4()),
                tenant_id=principal.tenant_id,
                worker_id=str(worker.id),
                meta_phone_number_id=pnid,
                waba_id=(body.waba_id or "").strip() or None,
                display_phone_number=phone_digits,
                label=(body.label or "").strip() or phone_digits,
                purpose=(body.purpose or "sales").strip() or "sales",
                status="ACTIVE",
                access_token_encrypted=enc_token,
            )
            ts.add(wn)
            await ts.flush()
            await write_audit(
                ts, principal.tenant_id, "WHATSAPP_LINE_ADDED", principal.subject, "whatsapp_number", str(wn.id),
                {"meta_phone_number_id": pnid, "has_custom_token": bool(enc_token)},
            )
            return {"status": "ok", "whatsapp_line": _serialize_line(wn, worker.display_name)}

    @r.patch("/team/whatsapp-numbers/{number_id}")
    async def update_whatsapp_line(number_id: str, body: UpdateWhatsAppLineRequest, principal: Principal = Depends(current_principal)):
        _require_owner(principal)
        async with tenant_session(sm, principal.tenant_id) as ts:
            wn = await ts.get(WhatsAppNumber, number_id)
            if not wn:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "WhatsApp line not found")

            if body.release_pnid:
                old_pnid = wn.meta_phone_number_id
                if not old_pnid.startswith("REVOKED_"):
                    wn.meta_phone_number_id = f"REVOKED_{secrets.token_hex(3).upper()}_{old_pnid}"[:64]
                wn.status = "REVOKED"
                wn.access_token_encrypted = None
            else:
                if body.display_phone_number is not None:
                    wn.display_phone_number = _safe_phone(body.display_phone_number)
                if body.meta_phone_number_id is not None and body.meta_phone_number_id.strip():
                    new_pnid = body.meta_phone_number_id.strip()
                    if new_pnid != wn.meta_phone_number_id:
                        await _ensure_pnid_available(ts, new_pnid, ignore_number_id=number_id)
                        wn.meta_phone_number_id = new_pnid
                if body.waba_id is not None:
                    wn.waba_id = body.waba_id.strip() or None
                if body.label is not None:
                    wn.label = body.label.strip() or None
                if body.assigned_user_id:
                    worker = await ts.get(Worker, body.assigned_user_id)
                    if not worker:
                        raise HTTPException(status.HTTP_404_NOT_FOUND, "Assigned team member not found")
                    wn.worker_id = str(worker.id)
                if body.status is not None:
                    wn.status = body.status
                if body.clear_custom_token:
                    wn.access_token_encrypted = None
                elif body.access_token and body.access_token.strip():
                    wn.access_token_encrypted = encrypt_secret(settings.encryption_seed, body.access_token.strip())

            worker = await ts.get(Worker, str(wn.worker_id))
            await write_audit(
                ts, principal.tenant_id, "WHATSAPP_LINE_UPDATED", principal.subject, "whatsapp_number", str(wn.id),
                {"meta_phone_number_id": wn.meta_phone_number_id, "status": wn.status, "released": body.release_pnid},
            )
            return {"status": "ok", "whatsapp_line": _serialize_line(wn, worker.display_name if worker else None)}

    return r
