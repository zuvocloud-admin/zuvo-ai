from typing import Optional, List
from sqlalchemy import select, func, desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.models.tenant import Tenant
from app.models.user import User
from app.models.whatsapp_number import WhatsAppNumber
from app.models.customer import Customer
from app.models.conversation import Conversation
from app.models.message import Message
from app.schemas.dashboard import (
    DashboardFeedResponse,
    DashboardMetrics,
    WorkerSummary,
    DashboardMessageItem,
)


class DashboardService:
    """
    Implements Owner Command Center and role-scoped Salesman Inbox views.
    When `scoped_worker_id` is provided (WORKER role), ALL lists, metrics,
    and messages are strictly isolated to that salesman's assigned line(s).
    """

    @staticmethod
    async def get_dashboard_feed(
        db: AsyncSession,
        tenant_id: str,
        worker_id: Optional[str] = None,
        customer_id: Optional[str] = None,
        customer_phone: Optional[str] = None,
        scoped_worker_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> DashboardFeedResponse:
        # Strict RBAC override: a scoped worker can never query outside their own ID
        effective_worker_id = scoped_worker_id or worker_id

        # 1. Fetch Tenant Profile
        tenant = await db.get(Tenant, tenant_id)
        business_name = tenant.business_name if tenant else "Unknown Business"

        # 2. Fetch Active Workers & Line Summaries (scoped for WORKER role)
        stmt_workers = (
            select(User)
            .where(User.tenant_id == tenant_id, User.is_active == True)
            .options(selectinload(User.assigned_numbers))
        )
        if scoped_worker_id:
            stmt_workers = stmt_workers.where(User.id == scoped_worker_id)
        workers_list = (await db.execute(stmt_workers)).scalars().all()

        # Per-worker message & conversation counts
        msg_counts_rows = (
            await db.execute(
                select(WhatsAppNumber.assigned_user_id, func.count(Message.id))
                .join(Message, Message.whatsapp_number_id == WhatsAppNumber.id)
                .where(Message.tenant_id == tenant_id)
                .group_by(WhatsAppNumber.assigned_user_id)
            )
        ).all()
        msg_count_by_worker = {uid: cnt for uid, cnt in msg_counts_rows if uid}

        conv_counts_rows = (
            await db.execute(
                select(WhatsAppNumber.assigned_user_id, func.count(Conversation.id))
                .join(Conversation, Conversation.whatsapp_number_id == WhatsAppNumber.id)
                .where(Conversation.tenant_id == tenant_id)
                .group_by(WhatsAppNumber.assigned_user_id)
            )
        ).all()
        conv_count_by_worker = {uid: cnt for uid, cnt in conv_counts_rows if uid}

        worker_summaries: List[WorkerSummary] = []
        for w in workers_list:
            assigned_num = w.assigned_numbers[0] if w.assigned_numbers else None
            worker_summaries.append(
                WorkerSummary(
                    worker_id=w.id,
                    worker_name=w.full_name,
                    designation=w.designation,
                    phone_number=w.phone_number,
                    meta_phone_number_id=assigned_num.meta_phone_number_id if assigned_num else "N/A",
                    total_messages_today=msg_count_by_worker.get(w.id, 0),
                    active_conversations_count=conv_count_by_worker.get(w.id, 0),
                )
            )

        # 3. Build Dynamic Filtering Query
        stmt_msg = (
            select(Message)
            .where(Message.tenant_id == tenant_id)
            .options(
                selectinload(Message.customer),
                selectinload(Message.whatsapp_number).selectinload(WhatsAppNumber.assigned_user),
            )
            .order_by(desc(Message.created_at))
            .limit(limit)
            .offset(offset)
        )

        # Filter 1: Worker Isolation
        if effective_worker_id:
            stmt_msg = stmt_msg.join(Message.whatsapp_number).where(
                WhatsAppNumber.assigned_user_id == effective_worker_id
            )

        # Filter 2: Customer 360° Unified View
        if customer_id:
            stmt_msg = stmt_msg.where(Message.customer_id == customer_id)
        elif customer_phone:
            stmt_msg = stmt_msg.where(
                (Message.sender_phone == customer_phone) | (Message.recipient_phone == customer_phone)
            )

        messages = (await db.execute(stmt_msg)).scalars().all()

        message_items: List[DashboardMessageItem] = []
        for m in messages:
            wa_num = m.whatsapp_number
            worker = wa_num.assigned_user if wa_num else None
            cust = m.customer

            message_items.append(
                DashboardMessageItem(
                    id=m.id,
                    wamid=m.wamid,
                    direction=m.direction,
                    sender_phone=m.sender_phone,
                    recipient_phone=m.recipient_phone,
                    message_type=m.message_type,
                    content=m.raw_content,
                    parsed_intent=m.parsed_intent,
                    confidence_score=m.confidence_score,
                    worker_id=worker.id if worker else None,
                    worker_name=worker.full_name if worker else "Unassigned",
                    worker_phone=wa_num.display_phone_number if wa_num else None,
                    customer_id=cust.id if cust else None,
                    customer_name=cust.company_name if cust else "Unknown",
                    customer_phone=cust.primary_phone
                    if cust
                    else (m.sender_phone if m.direction == "INBOUND" else m.recipient_phone),
                    created_at=m.created_at,
                )
            )

        # 4. Aggregate Metrics (strictly scoped when WORKER logs in)
        if scoped_worker_id:
            total_inbound = await db.scalar(
                select(func.count(Message.id))
                .join(Message.whatsapp_number)
                .where(
                    Message.tenant_id == tenant_id,
                    Message.direction == "INBOUND",
                    WhatsAppNumber.assigned_user_id == scoped_worker_id,
                )
            ) or 0
            total_outbound = await db.scalar(
                select(func.count(Message.id))
                .join(Message.whatsapp_number)
                .where(
                    Message.tenant_id == tenant_id,
                    Message.direction == "OUTBOUND",
                    WhatsAppNumber.assigned_user_id == scoped_worker_id,
                )
            ) or 0
            active_customers = await db.scalar(
                select(func.count(func.distinct(Message.customer_id)))
                .join(Message.whatsapp_number)
                .where(
                    Message.tenant_id == tenant_id,
                    Message.customer_id.is_not(None),
                    WhatsAppNumber.assigned_user_id == scoped_worker_id,
                )
            ) or 0
        else:
            total_inbound = await db.scalar(
                select(func.count(Message.id)).where(
                    Message.tenant_id == tenant_id, Message.direction == "INBOUND"
                )
            ) or 0
            total_outbound = await db.scalar(
                select(func.count(Message.id)).where(
                    Message.tenant_id == tenant_id, Message.direction == "OUTBOUND"
                )
            ) or 0
            active_customers = await db.scalar(
                select(func.count(Customer.id)).where(Customer.tenant_id == tenant_id)
            ) or 0

        metrics = DashboardMetrics(
            tenant_id=tenant_id,
            business_name=business_name,
            total_messages_today=total_inbound + total_outbound,
            total_inbound=total_inbound,
            total_outbound=total_outbound,
            active_workers_count=len(workers_list),
            active_customers_count=active_customers,
            pending_approvals_count=0,
        )

        filter_applied = {
            "worker_id": effective_worker_id,
            "customer_id": customer_id,
            "customer_phone": customer_phone,
            "limit": limit,
            "offset": offset,
        }

        return DashboardFeedResponse(
            metrics=metrics,
            workers=worker_summaries,
            messages=message_items,
            filter_applied=filter_applied,
        )
