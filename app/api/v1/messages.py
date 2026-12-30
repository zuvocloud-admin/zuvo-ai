from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, decrypt_secret, get_current_user
from app.core.database import get_db
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.message import Message
from app.models.whatsapp_number import WhatsAppNumber
from app.schemas.message import (
    MessageDispatchResult,
    OutboundTextMessageRequest,
    SimulateInboundRequest,
)
from app.schemas.webhook import (
    Change,
    Contact,
    ContactProfile,
    Entry,
    MetaWebhookPayload,
    Metadata,
    TextContent,
    Value,
    WebhookMessage,
)
from app.services.audit_service import AuditService
from app.services.ingestion_service import IngestionService
from app.services.whatsapp_client import MetaWhatsAppClient, whatsapp_client

router = APIRouter(prefix="/messages", tags=["Messages & Dispatch"])


@router.post("/send", response_model=MessageDispatchResult, summary="Send Outbound WhatsApp Message")
async def send_outbound_message(
    req: OutboundTextMessageRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Sends an outbound WhatsApp message using either the line's own per-WABA token
    (when configured) or the global system user token.
    - OWNER / MANAGER: may send from any active line in their tenant.
    - WORKER (Salesman): may send ONLY from their own assigned WhatsApp line(s).
    """
    tenant_id = current_user.tenant_id

    stmt = select(WhatsAppNumber).where(
        WhatsAppNumber.tenant_id == tenant_id,
        WhatsAppNumber.status == "ACTIVE",
    )
    if req.sender_number_id:
        stmt = stmt.where(
            (WhatsAppNumber.id == req.sender_number_id)
            | (WhatsAppNumber.meta_phone_number_id == req.sender_number_id)
        )
    elif not current_user.is_owner_or_manager:
        stmt = stmt.where(WhatsAppNumber.assigned_user_id == current_user.user_id)

    wa_number = (await db.execute(stmt)).scalars().first()
    if not wa_number:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Active sender WhatsApp line not found for your account",
        )

    if not current_user.is_owner_or_manager and wa_number.assigned_user_id != current_user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only send replies from your own assigned WhatsApp line",
        )

    clean_phone = (
        req.recipient_phone.replace(" ", "")
        .replace("-", "")
        .replace("(", "")
        .replace(")", "")
        .strip()
    )
    clean_without_plus = clean_phone.replace("+", "")
    if clean_without_plus.isdigit() and len(clean_without_plus) == 10:
        clean_without_plus = f"91{clean_without_plus}"
        clean_phone = f"+{clean_without_plus}"
    clean_with_plus = clean_phone if clean_phone.startswith("+") else f"+{clean_phone}"

    # Per-WABA token support (falls back to global MetaWhatsAppClient)
    custom_token = decrypt_secret(wa_number.access_token_encrypted)
    client = MetaWhatsAppClient(token=custom_token) if custom_token else whatsapp_client

    dispatch_res = await client.send_text_message(
        phone_number_id=wa_number.meta_phone_number_id,
        recipient_phone=clean_without_plus,
        text_body=req.message_text,
    )

    if not dispatch_res.success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=dispatch_res.error_message or "Failed to dispatch message",
        )

    # Resolve Customer & Conversation
    stmt_cust = select(Customer).where(
        Customer.tenant_id == tenant_id,
        (Customer.primary_phone == clean_phone)
        | (Customer.primary_phone == clean_with_plus)
        | (Customer.primary_phone == clean_without_plus),
    )
    customer = (await db.execute(stmt_cust)).scalar_one_or_none()
    if not customer:
        customer = Customer(
            tenant_id=tenant_id,
            company_name=f"Customer {clean_phone}",
            primary_phone=clean_phone,
        )
        db.add(customer)
        await db.flush()

    stmt_conv = select(Conversation).where(
        Conversation.whatsapp_number_id == wa_number.id,
        (Conversation.customer_phone == clean_phone)
        | (Conversation.customer_phone == clean_with_plus)
        | (Conversation.customer_phone == clean_without_plus),
    )
    conv = (await db.execute(stmt_conv)).scalar_one_or_none()
    if not conv:
        conv = Conversation(
            tenant_id=tenant_id,
            whatsapp_number_id=wa_number.id,
            customer_id=customer.id,
            customer_phone=clean_phone,
            status="OPEN",
            last_message_at=datetime.utcnow(),
        )
        db.add(conv)
        await db.flush()
    else:
        conv.last_message_at = datetime.utcnow()

    wamid = dispatch_res.wamid or f"wamid.OUT_{int(datetime.utcnow().timestamp())}"
    db_msg = Message(
        tenant_id=tenant_id,
        conversation_id=conv.id,
        whatsapp_number_id=wa_number.id,
        customer_id=customer.id,
        wamid=wamid,
        direction="OUTBOUND",
        sender_phone=wa_number.display_phone_number,
        recipient_phone=clean_phone,
        message_type="text",
        raw_content=req.message_text,
        status="SENT",
    )
    db.add(db_msg)

    await AuditService.log_event(
        db=db,
        tenant_id=tenant_id,
        actor_type="USER",
        action="DISPATCH_OUTBOUND_MESSAGE",
        entity_type="message",
        entity_id=db_msg.id,
        details={
            "by_user_id": current_user.user_id,
            "by_role": current_user.role,
            "to": clean_phone,
            "from_line": wa_number.id,
            "wamid": wamid,
        },
    )

    await db.commit()
    return dispatch_res


@router.post("/simulate-inbound", summary="Simulate Inbound Customer WhatsApp Message (Demo/Testing)")
async def simulate_inbound_message(
    req: SimulateInboundRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    wn = (
        await db.execute(
            select(WhatsAppNumber).where(
                WhatsAppNumber.tenant_id == current_user.tenant_id,
                WhatsAppNumber.meta_phone_number_id == req.phone_number_id,
            )
        )
    ).scalar_one_or_none()
    if not wn:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target WhatsApp line not found in your business",
        )
    if not current_user.is_owner_or_manager and wn.assigned_user_id != current_user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only simulate inbound messages on your own assigned line",
        )

    simulated_wamid = f"wamid.SIM_{req.sender_phone}_{int(datetime.utcnow().timestamp() * 1000)}"

    simulated_payload = MetaWebhookPayload(
        object="whatsapp_business_account",
        entry=[
            Entry(
                id=wn.waba_id or "WHATSAPP_BUSINESS_ACCOUNT_ID_SIM",
                changes=[
                    Change(
                        field="messages",
                        value=Value(
                            messaging_product="whatsapp",
                            metadata=Metadata(
                                display_phone_number=wn.display_phone_number,
                                phone_number_id=req.phone_number_id,
                            ),
                            contacts=[
                                Contact(
                                    profile=ContactProfile(name=req.sender_name),
                                    wa_id=req.sender_phone,
                                )
                            ],
                            messages=[
                                WebhookMessage(
                                    from_=req.sender_phone,
                                    id=simulated_wamid,
                                    timestamp=str(int(datetime.utcnow().timestamp())),
                                    type="text",
                                    text=TextContent(body=req.message_text),
                                )
                            ],
                        ),
                    )
                ],
            )
        ],
    )

    results = await IngestionService.process_webhook_payload(db, simulated_payload)
    return {"status": "ok", "simulated_wamid": simulated_wamid, "details": results}
