from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import (
    CurrentUser,
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.core.database import get_db
from app.models.tenant import Tenant
from app.models.user import User
from app.models.whatsapp_number import WhatsAppNumber
from app.services.audit_service import AuditService

router = APIRouter(prefix="/auth", tags=["Authentication & RBAC"])


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=3, description="Email address or phone number")
    password: str = Field(..., min_length=1)


class RegisterBusinessRequest(BaseModel):
    business_name: str = Field(..., min_length=2, max_length=150)
    city: Optional[str] = Field(None, max_length=100)
    state: Optional[str] = Field(None, max_length=100)
    owner_name: str = Field(..., min_length=2, max_length=150)
    phone_number: str = Field(..., min_length=10, max_length=20)
    email: Optional[str] = Field(None, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)


def _strip_phone(val: str) -> str:
    return (
        val.replace(" ", "")
        .replace("-", "")
        .replace("(", "")
        .replace(")", "")
        .strip()
    )


def phone_candidates(val: str) -> List[str]:
    """Generate matching variants for email/phone login (handles bare 10-digit Indian numbers)."""
    raw = _strip_phone(val)
    if not raw:
        return []
    plain = raw.lstrip("+")
    cands = {raw, plain, f"+{plain}"}
    if plain.isdigit() and len(plain) == 10:
        cands.add(f"+91{plain}")
        cands.add(f"91{plain}")
    elif plain.isdigit() and len(plain) == 12 and plain.startswith("91"):
        last10 = plain[2:]
        cands.add(last10)
    return list(cands)


def normalize_e164_phone(val: str) -> str:
    """Store phone numbers consistently in E.164 format (defaults 10-digit numbers to +91)."""
    raw = _strip_phone(val)
    plain = raw.lstrip("+")
    if not plain.isdigit() or len(plain) < 10 or len(plain) > 15:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid mobile number (10 digits or with country code like +91...).",
        )
    if len(plain) == 10:
        return f"+91{plain}"
    return f"+{plain}"


async def _serialize_profile(db: AsyncSession, user: User) -> dict:
    tenant = await db.get(Tenant, user.tenant_id)
    if user.role in ("OWNER", "MANAGER"):
        res_lines = await db.execute(
            select(WhatsAppNumber)
            .where(WhatsAppNumber.tenant_id == user.tenant_id, WhatsAppNumber.status == "ACTIVE")
            .options(selectinload(WhatsAppNumber.assigned_user))
        )
        lines = res_lines.scalars().all()
    else:
        lines = [n for n in user.assigned_numbers if n.status == "ACTIVE"]

    return {
        "user_id": user.id,
        "tenant_id": user.tenant_id,
        "tenant_name": tenant.business_name if tenant else "Unknown Business",
        "tenant_city": tenant.city if tenant else "",
        "full_name": user.full_name,
        "email": user.email,
        "phone_number": user.phone_number,
        "role": user.role,
        "designation": user.designation,
        "assigned_lines": [
            {
                "number_id": n.id,
                "meta_phone_number_id": n.meta_phone_number_id,
                "waba_id": n.waba_id,
                "display_phone_number": n.display_phone_number,
                "assigned_worker": n.assigned_user.full_name if n.assigned_user else user.full_name,
                "worker_id": n.assigned_user_id,
                "status": n.status,
                "has_custom_token": bool(n.access_token_encrypted),
            }
            for n in lines
        ],
    }


@router.post("/login", summary="Sign in as Owner, Manager, or Salesman")
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    ident = req.identifier.strip()
    ident_lower = ident.lower()
    p_cands = phone_candidates(ident)

    stmt = (
        select(User)
        .where(
            User.is_active == True,
            (func.lower(User.email) == ident_lower) | User.phone_number.in_(p_cands),
        )
        .options(selectinload(User.assigned_numbers))
    )
    user = (await db.execute(stmt)).scalars().first()

    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/phone or password",
        )

    tenant = await db.get(Tenant, user.tenant_id)
    if not tenant or not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Business account is inactive",
        )

    user.last_login_at = datetime.utcnow()
    active_ids = [n.id for n in user.assigned_numbers if n.status == "ACTIVE"]
    token = create_access_token(user, active_ids)

    await AuditService.log_event(
        db=db,
        tenant_id=user.tenant_id,
        actor_type="USER",
        action="USER_LOGIN",
        entity_type="user",
        entity_id=user.id,
        details={"role": user.role, "email": user.email},
    )
    await db.commit()

    return {
        "access_token": token,
        "token_type": "bearer",
        "user": await _serialize_profile(db, user),
    }


@router.post(
    "/register-business",
    status_code=status.HTTP_201_CREATED,
    summary="Self-Service Business Registration (Creates Tenant + Owner Account)",
)
async def register_business(req: RegisterBusinessRequest, db: AsyncSession = Depends(get_db)):
    business_name = req.business_name.strip()
    owner_name = req.owner_name.strip()
    email = req.email.strip().lower() if req.email and req.email.strip() else None
    phone_e164 = normalize_e164_phone(req.phone_number)
    p_cands = phone_candidates(phone_e164)

    existing_phone = (
        await db.execute(select(User).where(User.phone_number.in_(p_cands)))
    ).scalars().first()
    if existing_phone:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This mobile number is already registered. Please sign in instead.",
        )

    if email:
        existing_email = (
            await db.execute(select(User).where(func.lower(User.email) == email))
        ).scalars().first()
        if existing_email:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email address is already registered. Please sign in instead.",
            )

    tenant = Tenant(
        business_name=business_name,
        legal_entity_name=business_name,
        city=(req.city or "").strip() or None,
        state=(req.state or "").strip() or None,
        currency="INR",
        is_active=True,
    )
    db.add(tenant)
    await db.flush()

    owner = User(
        tenant_id=tenant.id,
        full_name=owner_name,
        email=email,
        phone_number=phone_e164,
        password_hash=hash_password(req.password),
        role="OWNER",
        designation="Owner",
        is_active=True,
        last_login_at=datetime.utcnow(),
    )
    db.add(owner)
    await db.flush()

    token = create_access_token(owner, [])

    await AuditService.log_event(
        db=db,
        tenant_id=tenant.id,
        actor_type="USER",
        action="BUSINESS_REGISTERED",
        entity_type="tenant",
        entity_id=tenant.id,
        details={"business_name": business_name, "owner_id": owner.id, "owner_phone": phone_e164},
    )
    await db.commit()

    # Reload with relationships for consistent serialization
    owner = (
        await db.execute(
            select(User)
            .where(User.id == owner.id)
            .options(selectinload(User.assigned_numbers))
        )
    ).scalar_one()

    return {
        "access_token": token,
        "token_type": "bearer",
        "user": await _serialize_profile(db, owner),
    }


@router.get("/me", summary="Get Current Authenticated Profile")
async def get_me(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(User)
        .where(User.id == current_user.user_id)
        .options(selectinload(User.assigned_numbers).selectinload(WhatsAppNumber.assigned_user))
    )
    user = res.scalar_one()
    return await _serialize_profile(db, user)


@router.post("/change-password", summary="Change Own Password")
async def change_password(
    req: ChangePasswordRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, current_user.user_id)
    if not user or not verify_password(req.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    user.password_hash = hash_password(req.new_password)
    await AuditService.log_event(
        db=db,
        tenant_id=user.tenant_id,
        actor_type="USER",
        action="PASSWORD_CHANGED",
        entity_type="user",
        entity_id=user.id,
    )
    await db.commit()
    return {"status": "ok", "message": "Password updated successfully"}
