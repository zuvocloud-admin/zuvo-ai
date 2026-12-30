import secrets
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.auth import normalize_e164_phone, phone_candidates
from app.core.auth import CurrentUser, encrypt_secret, hash_password, require_owner
from app.core.database import get_db
from app.models.user import User
from app.models.whatsapp_number import WhatsAppNumber
from app.services.audit_service import AuditService

router = APIRouter(prefix="/team", tags=["Owner Team & WhatsApp Line Management"])


class CreateMemberRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=150)
    phone_number: str = Field(..., min_length=10, max_length=20)
    email: Optional[str] = Field(None, max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    role: Literal["WORKER", "MANAGER"] = "WORKER"
    designation: Optional[str] = Field("Showroom Sales", max_length=100)
    create_placeholder_line: bool = True


class UpdateMemberRequest(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=150)
    designation: Optional[str] = Field(None, max_length=100)
    is_active: Optional[bool] = None
    new_password: Optional[str] = Field(None, min_length=6, max_length=128)


class CreateWhatsAppLineRequest(BaseModel):
    display_phone_number: str = Field(..., min_length=10, max_length=20)
    meta_phone_number_id: Optional[str] = Field(None, max_length=50)
    waba_id: Optional[str] = Field(None, max_length=64)
    display_name: Optional[str] = Field(None, max_length=100)
    assigned_user_id: Optional[str] = None
    access_token: Optional[str] = Field(None, max_length=1024)


class UpdateWhatsAppLineRequest(BaseModel):
    display_phone_number: Optional[str] = Field(None, min_length=10, max_length=20)
    meta_phone_number_id: Optional[str] = Field(None, max_length=50)
    waba_id: Optional[str] = Field(None, max_length=64)
    display_name: Optional[str] = Field(None, max_length=100)
    assigned_user_id: Optional[str] = None
    status: Optional[Literal["ACTIVE", "PAUSED", "REVOKED"]] = None
    access_token: Optional[str] = Field(None, max_length=1024)
    clear_custom_token: bool = False


def _serialize_line(n: WhatsAppNumber) -> dict:
    return {
        "number_id": n.id,
        "meta_phone_number_id": n.meta_phone_number_id,
        "waba_id": n.waba_id,
        "display_phone_number": n.display_phone_number,
        "display_name": n.display_name,
        "assigned_worker": n.assigned_user.full_name if n.assigned_user else "Unassigned",
        "worker_id": n.assigned_user_id,
        "status": n.status,
        "has_custom_token": bool(n.access_token_encrypted),
        "is_placeholder": n.meta_phone_number_id.startswith("PNID_"),
    }


def _make_placeholder_pnid(phone_e164: str) -> str:
    last10 = phone_e164.lstrip("+")[-10:]
    suffix = secrets.token_hex(2).upper()
    return f"PNID_PENDING_{last10}_{suffix}"


@router.get("/overview", summary="List Team Members and WhatsApp Lines (Owner Only)")
async def get_team_overview(
    owner: CurrentUser = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
):
    users = (
        await db.execute(
            select(User)
            .where(User.tenant_id == owner.tenant_id)
            .options(selectinload(User.assigned_numbers))
            .order_by(User.created_at)
        )
    ).scalars().all()

    lines = (
        await db.execute(
            select(WhatsAppNumber)
            .where(WhatsAppNumber.tenant_id == owner.tenant_id)
            .options(selectinload(WhatsAppNumber.assigned_user))
            .order_by(WhatsAppNumber.created_at)
        )
    ).scalars().all()

    return {
        "members": [
            {
                "user_id": u.id,
                "full_name": u.full_name,
                "email": u.email,
                "phone_number": u.phone_number,
                "role": u.role,
                "designation": u.designation,
                "is_active": u.is_active,
                "assigned_lines_count": len([n for n in u.assigned_numbers if n.status == "ACTIVE"]),
                "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            }
            for u in users
        ],
        "whatsapp_lines": [_serialize_line(n) for n in lines],
    }


@router.post("/members", status_code=status.HTTP_201_CREATED, summary="Add Salesman or Manager (Owner Only)")
async def create_team_member(
    req: CreateMemberRequest,
    owner: CurrentUser = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
):
    phone_e164 = normalize_e164_phone(req.phone_number)
    p_cands = phone_candidates(phone_e164)
    email = req.email.strip().lower() if req.email and req.email.strip() else None

    if (await db.execute(select(User).where(User.phone_number.in_(p_cands)))).scalars().first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this mobile number already exists.",
        )

    if email and (await db.execute(select(User).where(func.lower(User.email) == email))).scalars().first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email address already exists.",
        )

    member = User(
        tenant_id=owner.tenant_id,
        full_name=req.full_name.strip(),
        email=email,
        phone_number=phone_e164,
        password_hash=hash_password(req.password),
        role=req.role,
        designation=(req.designation or "").strip() or None,
        is_active=True,
    )
    db.add(member)
    await db.flush()

    created_line = None
    if req.create_placeholder_line:
        pnid = _make_placeholder_pnid(phone_e164)
        created_line = WhatsAppNumber(
            tenant_id=owner.tenant_id,
            assigned_user_id=member.id,
            meta_phone_number_id=pnid,
            waba_id="WABA_PENDING",
            display_phone_number=phone_e164,
            display_name=f"{member.full_name} ({member.designation or 'Sales'})",
            status="ACTIVE",
        )
        db.add(created_line)
        await db.flush()

    await AuditService.log_event(
        db=db,
        tenant_id=owner.tenant_id,
        actor_type="USER",
        action="TEAM_MEMBER_CREATED",
        entity_type="user",
        entity_id=member.id,
        details={"by_owner": owner.user_id, "role": member.role, "phone": phone_e164},
    )
    await db.commit()

    return {
        "status": "ok",
        "member": {
            "user_id": member.id,
            "full_name": member.full_name,
            "email": member.email,
            "phone_number": member.phone_number,
            "role": member.role,
            "designation": member.designation,
            "is_active": member.is_active,
        },
        "whatsapp_line_id": created_line.id if created_line else None,
    }


@router.patch("/members/{member_id}", summary="Update or Deactivate Team Member (Owner Only)")
async def update_team_member(
    member_id: str,
    req: UpdateMemberRequest,
    owner: CurrentUser = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
):
    member = (
        await db.execute(
            select(User).where(User.id == member_id, User.tenant_id == owner.tenant_id)
        )
    ).scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team member not found")

    if req.is_active is False and member.id == owner.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own owner account.",
        )

    if req.full_name is not None:
        member.full_name = req.full_name.strip()
    if req.designation is not None:
        member.designation = req.designation.strip() or None
    if req.is_active is not None:
        member.is_active = req.is_active
    if req.new_password:
        member.password_hash = hash_password(req.new_password)

    await AuditService.log_event(
        db=db,
        tenant_id=owner.tenant_id,
        actor_type="USER",
        action="TEAM_MEMBER_UPDATED",
        entity_type="user",
        entity_id=member.id,
        details={"by_owner": owner.user_id, "is_active": member.is_active, "password_reset": bool(req.new_password)},
    )
    await db.commit()
    return {"status": "ok"}


@router.post(
    "/whatsapp-numbers",
    status_code=status.HTTP_201_CREATED,
    summary="Connect a WhatsApp Business Cloud API Number (Owner Only)",
)
async def create_whatsapp_line(
    req: CreateWhatsAppLineRequest,
    owner: CurrentUser = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
):
    phone_e164 = normalize_e164_phone(req.display_phone_number)
    pnid = (req.meta_phone_number_id or "").strip() or _make_placeholder_pnid(phone_e164)

    existing_pnid = (
        await db.execute(
            select(WhatsAppNumber).where(WhatsAppNumber.meta_phone_number_id == pnid)
        )
    ).scalar_one_or_none()
    if existing_pnid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This Meta Phone Number ID is already connected to an account.",
        )

    assigned_user = None
    if req.assigned_user_id:
        assigned_user = (
            await db.execute(
                select(User).where(User.id == req.assigned_user_id, User.tenant_id == owner.tenant_id)
            )
        ).scalar_one_or_none()
        if not assigned_user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Assigned team member not found in your business.",
            )

    enc_token = encrypt_secret(req.access_token.strip()) if req.access_token and req.access_token.strip() else None

    wn = WhatsAppNumber(
        tenant_id=owner.tenant_id,
        assigned_user_id=assigned_user.id if assigned_user else None,
        meta_phone_number_id=pnid,
        waba_id=(req.waba_id or "").strip() or None,
        access_token_encrypted=enc_token,
        display_phone_number=phone_e164,
        display_name=(req.display_name or "").strip() or phone_e164,
        status="ACTIVE",
    )
    db.add(wn)
    await db.flush()

    await AuditService.log_event(
        db=db,
        tenant_id=owner.tenant_id,
        actor_type="USER",
        action="WHATSAPP_LINE_ADDED",
        entity_type="whatsapp_number",
        entity_id=wn.id,
        details={"by_owner": owner.user_id, "phone": phone_e164, "pnid": pnid, "has_custom_token": bool(enc_token)},
    )
    await db.commit()

    wn = (
        await db.execute(
            select(WhatsAppNumber)
            .where(WhatsAppNumber.id == wn.id)
            .options(selectinload(WhatsAppNumber.assigned_user))
        )
    ).scalar_one()
    return {"status": "ok", "whatsapp_line": _serialize_line(wn)}


@router.patch("/whatsapp-numbers/{number_id}", summary="Update or Reassign WhatsApp Line (Owner Only)")
async def update_whatsapp_line(
    number_id: str,
    req: UpdateWhatsAppLineRequest,
    owner: CurrentUser = Depends(require_owner),
    db: AsyncSession = Depends(get_db),
):
    wn = (
        await db.execute(
            select(WhatsAppNumber).where(
                WhatsAppNumber.id == number_id,
                WhatsAppNumber.tenant_id == owner.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if not wn:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="WhatsApp line not found")

    if req.display_phone_number is not None:
        wn.display_phone_number = normalize_e164_phone(req.display_phone_number)

    if req.meta_phone_number_id is not None and req.meta_phone_number_id.strip():
        new_pnid = req.meta_phone_number_id.strip()
        if new_pnid != wn.meta_phone_number_id:
            dup = (
                await db.execute(
                    select(WhatsAppNumber).where(WhatsAppNumber.meta_phone_number_id == new_pnid)
                )
            ).scalar_one_or_none()
            if dup:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This Meta Phone Number ID is already connected to another line.",
                )
            wn.meta_phone_number_id = new_pnid

    if req.waba_id is not None:
        wn.waba_id = req.waba_id.strip() or None

    if req.display_name is not None:
        wn.display_name = req.display_name.strip() or None

    if req.assigned_user_id is not None:
        if req.assigned_user_id == "":
            wn.assigned_user_id = None
        else:
            u = (
                await db.execute(
                    select(User).where(User.id == req.assigned_user_id, User.tenant_id == owner.tenant_id)
                )
            ).scalar_one_or_none()
            if not u:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Assigned team member not found in your business.",
                )
            wn.assigned_user_id = u.id

    if req.status is not None:
        wn.status = req.status

    if req.clear_custom_token:
        wn.access_token_encrypted = None
    elif req.access_token and req.access_token.strip():
        wn.access_token_encrypted = encrypt_secret(req.access_token.strip())

    await AuditService.log_event(
        db=db,
        tenant_id=owner.tenant_id,
        actor_type="USER",
        action="WHATSAPP_LINE_UPDATED",
        entity_type="whatsapp_number",
        entity_id=wn.id,
        details={"by_owner": owner.user_id, "pnid": wn.meta_phone_number_id, "status": wn.status},
    )
    await db.commit()

    wn = (
        await db.execute(
            select(WhatsAppNumber)
            .where(WhatsAppNumber.id == wn.id)
            .options(selectinload(WhatsAppNumber.assigned_user))
        )
    ).scalar_one()
    return {"status": "ok", "whatsapp_line": _serialize_line(wn)}
