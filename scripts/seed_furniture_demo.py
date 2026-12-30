"""
Idempotent demo seed script for a Furniture Store tenant:
  "Royal Timber & Living Furniture" (Jaipur, Rajasthan)

Populates:
  - 1 Business Tenant
  - 1 Owner login (email/phone + password hash)
  - 5 Salesmen logins + 5 WhatsApp Business lines (with WABA IDs;
    reuses META_PHONE_NUMBER_ID for Showroom Sales if configured & free)
  - 4 realistic Furniture Customers with credit limits & outstanding balances
  - 14 multi-worker WhatsApp messages (inbound + outbound)

Demo passwords can be overridden via environment variables:
  DEMO_OWNER_PASSWORD (default: Owner@2026)
  DEMO_STAFF_PASSWORD (default: Sales@2026)

Usage:
    python scripts/seed_furniture_demo.py
"""

import asyncio
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

root_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root_dir))

from sqlalchemy import select
from app.core.auth import hash_password
from app.core.config import settings
from app.core.database import AsyncSessionFactory, init_db
from app.core.logging import logger, setup_logging
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.message import Message
from app.models.tenant import Tenant
from app.models.user import User
from app.models.whatsapp_number import WhatsAppNumber

TENANT_NAME = "Royal Timber & Living Furniture"
OWNER_EMAIL = "owner@royaltimber.demo"
OWNER_PASSWORD = os.getenv("DEMO_OWNER_PASSWORD", "Owner@2026")
STAFF_PASSWORD = os.getenv("DEMO_STAFF_PASSWORD", "Sales@2026")


async def seed_furniture_demo() -> str:
    setup_logging()
    await init_db()

    live_pnid = settings.whatsapp.phone_number_id or "PNID_FURN_001"
    live_waba = settings.whatsapp.waba_id or "WABA_SHOWROOM_001"

    async with AsyncSessionFactory() as db:
        t_res = await db.execute(select(Tenant).where(Tenant.business_name == TENANT_NAME))
        tenant = t_res.scalar_one_or_none()

        if tenant:
            logger.info(f"Demo tenant '{TENANT_NAME}' already exists (id={tenant.id}). Syncing users & data...")
        else:
            tenant = Tenant(
                business_name=TENANT_NAME,
                legal_entity_name="Royal Timber & Living Furniture Pvt. Ltd.",
                city="Jaipur",
                state="Rajasthan",
                currency="INR",
                is_active=True,
            )
            db.add(tenant)
            await db.flush()
            logger.info(f"Created demo tenant '{TENANT_NAME}' (id={tenant.id})")

        # Ensure Owner with login credentials
        owner = (
            await db.execute(
                select(User).where(User.tenant_id == tenant.id, User.role == "OWNER")
            )
        ).scalar_one_or_none()
        if not owner:
            owner = User(
                tenant_id=tenant.id,
                full_name="Vikram Singhania",
                email=OWNER_EMAIL,
                phone_number="+919829010000",
                password_hash=hash_password(OWNER_PASSWORD),
                role="OWNER",
                designation="Managing Director",
                is_active=True,
            )
            db.add(owner)
            await db.flush()
        else:
            if not owner.email:
                owner.email = OWNER_EMAIL
            if not owner.password_hash:
                owner.password_hash = hash_password(OWNER_PASSWORD)

        # Check if live_pnid is already taken by another tenant
        pnid_owner = (
            await db.execute(
                select(WhatsAppNumber).where(WhatsAppNumber.meta_phone_number_id == live_pnid)
            )
        ).scalar_one_or_none()
        showroom_pnid = live_pnid if (not pnid_owner or pnid_owner.tenant_id == tenant.id) else "PNID_FURN_001"

        workers_spec = [
            ("showroom", "Aarav Mehta", "aarav@royaltimber.demo", "+15556751665", showroom_pnid, live_waba, "Showroom Sales & Walk-ins"),
            ("custom", "Priya Nair", "priya@royaltimber.demo", "+919829020002", "PNID_FURN_002", "WABA_CUSTOM_002", "Custom Orders & Interior Projects"),
            ("dispatch", "Rohan Verma", "rohan@royaltimber.demo", "+919829030003", "PNID_FURN_003", "WABA_DISPATCH_003", "Warehouse & Delivery Dispatch"),
            ("accounts", "Neha Kapoor", "neha@royaltimber.demo", "+919829040004", "PNID_FURN_004", "WABA_ACCOUNTS_004", "Accounts, Advance & EMI"),
            ("support", "Karan Joshi", "karan@royaltimber.demo", "+919829050005", "PNID_FURN_005", "WABA_SUPPORT_005", "After-Sales, Assembly & Warranty"),
        ]

        wa_map: dict[str, WhatsAppNumber] = {}
        for key, name, email, phone, pnid, waba_id, designation in workers_spec:
            worker = (
                await db.execute(
                    select(User).where(User.tenant_id == tenant.id, User.full_name == name)
                )
            ).scalar_one_or_none()
            if not worker:
                worker = User(
                    tenant_id=tenant.id,
                    full_name=name,
                    email=email,
                    phone_number=phone,
                    password_hash=hash_password(STAFF_PASSWORD),
                    role="WORKER",
                    designation=designation,
                    is_active=True,
                )
                db.add(worker)
                await db.flush()
            else:
                if not worker.email:
                    worker.email = email
                if not worker.password_hash:
                    worker.password_hash = hash_password(STAFF_PASSWORD)

            wn = (
                await db.execute(
                    select(WhatsAppNumber).where(
                        WhatsAppNumber.tenant_id == tenant.id,
                        WhatsAppNumber.assigned_user_id == worker.id,
                    )
                )
            ).scalar_one_or_none()
            if not wn:
                wn = WhatsAppNumber(
                    tenant_id=tenant.id,
                    assigned_user_id=worker.id,
                    meta_phone_number_id=pnid,
                    waba_id=waba_id,
                    display_phone_number=phone,
                    display_name=f"{name} ({designation})",
                    status="ACTIVE",
                )
                db.add(wn)
                await db.flush()
            elif not wn.waba_id:
                wn.waba_id = waba_id
            wa_map[key] = wn

        customers_spec = [
            ("aura", "Studio Aura Interiors", "Meera Deshmukh", "+919414011111", 500000.0, 185000.0),
            ("heritage", "Heritage Courtyard Hotel", "Rajesh Rathore", "+919414022222", 1200000.0, 420000.0),
            ("sharma_res", "Sharma Residence (Vaishali)", "Ankit Sharma", "+919414033333", 250000.0, 65000.0),
            ("khandelwal", "Khandelwal Realty Showflat", "Deepak Khandelwal", "+919414044444", 800000.0, 310000.0),
        ]

        cust_map: dict[str, Customer] = {}
        for key, company, contact, phone, cr_limit, outstanding in customers_spec:
            cust = (
                await db.execute(
                    select(Customer).where(Customer.tenant_id == tenant.id, Customer.primary_phone == phone)
                )
            ).scalar_one_or_none()
            if not cust:
                cust = Customer(
                    tenant_id=tenant.id,
                    company_name=company,
                    contact_person=contact,
                    primary_phone=phone,
                    credit_limit=cr_limit,
                    current_outstanding=outstanding,
                )
                db.add(cust)
                await db.flush()
            cust_map[key] = cust

        now = datetime.utcnow()
        messages_spec = [
            ("wamid.DEMO_FURN_001", 210, "showroom", "aura", "INBOUND", "Hi Aarav, kal jo 7-seater teak L-shape sofa aur marble coffee table dekha tha, uske fabric swatches bhej do.", "INQUIRY_PRICE_STOCK", 0.94),
            ("wamid.DEMO_FURN_002", 202, "showroom", "aura", "OUTBOUND", "Hi Meera ji! Velvet Beige, Sage Green aur Charcoal Grey swatches ready hain. Aapke studio bhej raha hoon.", None, None),
            ("wamid.DEMO_FURN_003", 175, "custom", "aura", "INBOUND", "Priya, client ko Beige velvet final hai. 10x7 ft custom L-shape + 2 accent chairs ka final quotation bhejo.", "CREATE_ORDER", 0.96),
            ("wamid.DEMO_FURN_004", 160, "custom", "aura", "OUTBOUND", "Confirmed Meera ji! Total quotation ₹1,95,000 GST incl. Lead time 14 days after 40% advance.", None, None),
            ("wamid.DEMO_FURN_005", 135, "accounts", "aura", "INBOUND", "Neha ji, Sofa order ka ₹78,000 advance RTGS kar diya hai. Receipt share kar dijiye.", "PAYMENT_UPDATE", 0.97),
            ("wamid.DEMO_FURN_006", 122, "dispatch", "aura", "INBOUND", "Rohan bhai, Studio Aura ke walnut dining chairs Saturday subah 10 baje site par delivery ho jayegi?", "DISPATCH_STATUS", 0.93),
            ("wamid.DEMO_FURN_007", 110, "custom", "heritage", "INBOUND", "12 king-size sheesham beds + bedside tables chahiye Heritage Courtyard wing-B ke liye. Bulk discount rate bhejo.", "INQUIRY_PRICE_STOCK", 0.95),
            ("wamid.DEMO_FURN_008", 95, "custom", "heritage", "OUTBOUND", "Rajesh ji, bulk order par 12% trade discount apply karke ₹6,85,000 ka proposal share kar diya hai.", None, None),
            ("wamid.DEMO_FURN_009", 80, "accounts", "heritage", "INBOUND", "Purane lobby sofa invoice ka ₹2.1 Lakh NEFT process kar diya hai aaj subah.", "PAYMENT_UPDATE", 0.96),
            ("wamid.DEMO_FURN_010", 62, "showroom", "sharma_res", "INBOUND", "Hello, 6-seater solid wood dining set Vaishali Nagar showroom mein display pe hai kya? Aaj shaam dekhna tha.", "INQUIRY_PRICE_STOCK", 0.92),
            ("wamid.DEMO_FURN_011", 48, "support", "sharma_res", "INBOUND", "Karan ji, sliding wardrobe ka right hinge thoda loose hai. Kal carpenter visit schedule kar do.", "SUPPORT_COMPLAINT", 0.95),
            ("wamid.DEMO_FURN_012", 36, "support", "sharma_res", "OUTBOUND", "Bilkul Ankit ji, kal 11:30 AM technician Rajesh ji visit karenge (warranty covered, ₹0 charge).", None, None),
            ("wamid.DEMO_FURN_013", 22, "dispatch", "khandelwal", "INBOUND", "Showflat ke TV unit aur modular study desk ka truck kab tak niklega? Photographer 4 baje aa raha hai.", "DISPATCH_STATUS", 0.94),
            ("wamid.DEMO_FURN_014", 12, "dispatch", "khandelwal", "OUTBOUND", "Deepak ji, tempo dispatch ho chuka hai! 2:15 PM tak site pe pahunch jayega, assembly team saath hai.", None, None),
        ]

        conv_cache: dict[tuple[str, str], Conversation] = {}
        inserted = 0
        for wamid, mins_ago, line_key, cust_key, direction, text, intent, conf in messages_spec:
            existing_msg = (
                await db.execute(select(Message).where(Message.wamid == wamid))
            ).scalar_one_or_none()
            if existing_msg:
                continue

            wn = wa_map[line_key]
            cust = cust_map[cust_key]
            msg_ts = now - timedelta(minutes=mins_ago)

            ckey = (wn.id, cust.primary_phone)
            conv = conv_cache.get(ckey)
            if not conv:
                conv = (
                    await db.execute(
                        select(Conversation).where(
                            Conversation.whatsapp_number_id == wn.id,
                            Conversation.customer_phone == cust.primary_phone,
                        )
                    )
                ).scalar_one_or_none()
                if not conv:
                    conv = Conversation(
                        tenant_id=tenant.id,
                        whatsapp_number_id=wn.id,
                        customer_id=cust.id,
                        customer_phone=cust.primary_phone,
                        status="OPEN",
                        last_message_at=msg_ts,
                    )
                    db.add(conv)
                    await db.flush()
                conv_cache[ckey] = conv

            if msg_ts > (conv.last_message_at or datetime.min):
                conv.last_message_at = msg_ts

            sender = cust.primary_phone if direction == "INBOUND" else wn.display_phone_number
            recipient = wn.display_phone_number if direction == "INBOUND" else cust.primary_phone
            db.add(
                Message(
                    tenant_id=tenant.id,
                    conversation_id=conv.id,
                    whatsapp_number_id=wn.id,
                    customer_id=cust.id,
                    wamid=wamid,
                    direction=direction,
                    sender_phone=sender,
                    recipient_phone=recipient,
                    message_type="text",
                    raw_content=text,
                    parsed_intent=intent,
                    confidence_score=conf,
                    status="PROCESSED" if direction == "INBOUND" else "SENT",
                    created_at=msg_ts,
                )
            )
            inserted += 1

        await db.commit()
        logger.info(
            f"Furniture demo seed complete for '{TENANT_NAME}' (id={tenant.id}): "
            f"inserted {inserted} new messages across {len(wa_map)} salesmen & {len(cust_map)} customers."
        )
        return tenant.id


if __name__ == "__main__":
    asyncio.run(seed_furniture_demo())
