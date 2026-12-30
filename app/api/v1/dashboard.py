from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import CurrentUser, get_current_user
from app.core.database import get_db
from app.models.customer import Customer
from app.models.message import Message
from app.models.tenant import Tenant
from app.models.whatsapp_number import WhatsAppNumber
from app.schemas.dashboard import DashboardFeedResponse
from app.services.dashboard_service import DashboardService

router = APIRouter(prefix="/dashboard", tags=["Owner Dashboard & Salesman Inbox"])


@router.get("/feed", response_model=DashboardFeedResponse, summary="Role-Scoped Live Feed")
async def get_dashboard_feed(
    tenant_id: Optional[str] = Query(None, description="Ignored; derived from authenticated user"),
    worker_id: Optional[str] = Query(None, description="Owner filter by salesman ID"),
    customer_id: Optional[str] = Query(None, description="Filter by Customer ID (Customer 360°)"),
    customer_phone: Optional[str] = Query(None, description="Filter by Customer Phone Number"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns the real-time aggregated message timeline.
    - OWNER / MANAGER: full business view across all WhatsApp lines.
    - WORKER (Salesman): strictly isolated to their own assigned WhatsApp line(s).
    """
    scoped_worker_id = None if current_user.is_owner_or_manager else current_user.user_id

    return await DashboardService.get_dashboard_feed(
        db=db,
        tenant_id=current_user.tenant_id,
        worker_id=worker_id,
        customer_id=customer_id,
        customer_phone=customer_phone,
        scoped_worker_id=scoped_worker_id,
        limit=limit,
        offset=offset,
    )


@router.get("/customers", summary="List Tenant Customers (Role-Scoped)")
async def list_customers(
    tenant_id: Optional[str] = Query(None, description="Ignored; derived from authenticated user"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.is_owner_or_manager:
        stmt = (
            select(Customer)
            .where(Customer.tenant_id == current_user.tenant_id)
            .order_by(Customer.company_name)
        )
    else:
        subq = (
            select(Message.customer_id)
            .join(Message.whatsapp_number)
            .where(
                Message.tenant_id == current_user.tenant_id,
                Message.customer_id.is_not(None),
                WhatsAppNumber.assigned_user_id == current_user.user_id,
            )
            .distinct()
        )
        stmt = (
            select(Customer)
            .where(Customer.tenant_id == current_user.tenant_id, Customer.id.in_(subq))
            .order_by(Customer.company_name)
        )

    customers = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": c.id,
            "company_name": c.company_name,
            "contact_person": c.contact_person,
            "primary_phone": c.primary_phone,
            "credit_limit": c.credit_limit,
            "current_outstanding": c.current_outstanding,
            "is_blocked": c.is_blocked,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in customers
    ]


@router.get("/tenants", summary="Get Caller's Tenant & Accessible WhatsApp Lines")
async def list_tenants(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns the authenticated user's business tenant and accessible WhatsApp lines:
    - OWNER / MANAGER: all active lines in the business.
    - WORKER (Salesman): only lines assigned to them.
    """
    stmt = (
        select(Tenant)
        .where(Tenant.id == current_user.tenant_id, Tenant.is_active == True)
        .options(
            selectinload(Tenant.whatsapp_numbers).selectinload(WhatsAppNumber.assigned_user)
        )
    )
    t = (await db.execute(stmt)).scalar_one_or_none()
    if not t:
        return []

    lines = []
    for wn in t.whatsapp_numbers:
        if not current_user.is_owner_or_manager and wn.assigned_user_id != current_user.user_id:
            continue
        lines.append(
            {
                "number_id": wn.id,
                "meta_phone_number_id": wn.meta_phone_number_id,
                "waba_id": wn.waba_id,
                "display_phone_number": wn.display_phone_number,
                "assigned_worker": wn.assigned_user.full_name if wn.assigned_user else "Unassigned",
                "worker_id": wn.assigned_user.id if wn.assigned_user else None,
                "status": wn.status,
                "has_custom_token": bool(wn.access_token_encrypted),
            }
        )

    return [
        {
            "tenant_id": t.id,
            "business_name": t.business_name,
            "city": t.city,
            "connected_lines_count": len(lines),
            "whatsapp_lines": lines,
        }
    ]
