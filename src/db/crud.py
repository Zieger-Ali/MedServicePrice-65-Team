import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Optional, Tuple
from sqlalchemy import select, update, and_
from sqlalchemy.ext.asyncio import AsyncSession

# Models
from src.db.models.raw import RawClinic, RawService
from src.db.models.normalized import Clinic, Service

# Schemas
from src.schemas.clinic import RawClinicCreate, ClinicCreate
from src.schemas.service import RawServiceCreate


def parse_raw_price(price_str: Optional[str]) -> Decimal:
    """
    Robust utility to parse raw scraped price strings into Decimal.
    Handles formats like '15 000 тг', '12,500.50 KZT', 'Цена: 8000'.
    """
    if not price_str:
        return Decimal("0.00")
    
    # Remove any whitespaces and non-numeric/non-decimal characters
    # Keep digits, dots, and commas
    cleaned = re.sub(r"[^\d.,]", "", price_str)
    
    # Replace Russian-style decimal commas with dots
    if "," in cleaned and "." in cleaned:
        # If both are present, assume comma is a thousands separator, remove it
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
        
    # If multiple dots exist (e.g. from bad parsing), keep only the last one
    if cleaned.count(".") > 1:
        parts = cleaned.split(".")
        cleaned = "".join(parts[:-1]) + "." + parts[-1]
        
    try:
        return Decimal(cleaned) if cleaned else Decimal("0.00")
    except Exception:
        return Decimal("0.00")


def clean_phone(phone_str: Optional[str]) -> Optional[str]:
    """Helper to sanitize and standardize phone numbers."""
    if not phone_str:
        return None
    # Keep only digits and plus sign
    cleaned = re.sub(r"[^\d+]", "", phone_str)
    return cleaned if cleaned else None


# =====================================================================
# RAW LAYER OPERATIONS
# =====================================================================

async def check_raw_data_changed(
    session: AsyncSession,
    source_url: Optional[str],
    new_services: List[RawServiceCreate]
) -> Tuple[bool, Optional[RawClinic]]:
    """
    Compares incoming raw services with the latest ingested raw run for this source_url.
    Returns:
        (has_changed, latest_clinic_record)
    """
    if not source_url:
        return True, None

    # Fetch latest raw clinic for this source_url
    query = (
        select(RawClinic)
        .where(RawClinic.source_url == source_url)
        .order_by(RawClinic.scraped_at.desc())
        .limit(1)
    )
    result = await session.execute(query)
    latest_clinic = result.scalar_one_or_none()

    if not latest_clinic:
        return True, None

    # Fetch services of this raw clinic
    svc_query = select(RawService).where(RawService.raw_clinic_id == latest_clinic.id)
    svc_result = await session.execute(svc_query)
    existing_services = svc_result.scalars().all()

    # Compare length
    if len(existing_services) != len(new_services):
        return True, latest_clinic

    # Create mapping sets of (name, price, currency, category)
    existing_set = {
        (s.raw_name, s.raw_price, s.currency, s.category)
        for s in existing_services
    }
    new_set = {
        (s.raw_name.strip() if s.raw_name else None, s.raw_price.strip() if s.raw_price else None, s.currency, s.category)
        for s in new_services
    }

    if existing_set != new_set:
        return True, latest_clinic

    return False, latest_clinic


async def ingest_raw_clinic_and_services(
    session: AsyncSession,
    clinic_data: RawClinicCreate,
    services_data: List[RawServiceCreate]
) -> RawClinic:
    """
    Saves raw clinic and its parsed services as-is into the raw staging area.
    If no changes in services or clinic details are detected, updates the existing scraped_at
    timestamp to avoid duplicate entries.
    """
    # Check if data changed
    changed, latest_clinic = await check_raw_data_changed(
        session, clinic_data.source_url, services_data
    )
    
    if not changed and latest_clinic:
        # No changes detected, update scraped_at of the existing clinic
        # Note: scraped_at is a PK, so we can't mutate it directly in partitioned table easily,
        # but in test mode or if not actual PK change needed, we can update it or just return it.
        # Since it is a PK, changing it in SQLite or Postgres would recreate or update row,
        # let's try updating it.
        latest_clinic.scraped_at = datetime.now(timezone.utc)
        await session.commit()
        return latest_clinic

    # Otherwise, insert new raw run
    now_time = datetime.now(timezone.utc)
    raw_clinic = RawClinic(
        parser_name=clinic_data.name or "Unknown Scraper",
        city=clinic_data.city,
        source_url=clinic_data.source_url,
        raw_payload=clinic_data.raw_payload or {},
        scraped_at=now_time,
    )
    session.add(raw_clinic)
    await session.flush()  # Gen raw_clinic.id

    for s_data in services_data:
        raw_service = RawService(
            scrape_id=raw_clinic.id,
            scraped_at=now_time,
            clinic_name=clinic_data.name,
            clinic_address=clinic_data.address,
            clinic_phone=clinic_data.phone,
            clinic_hours=clinic_data.working_hours,
            service_raw_name=s_data.raw_name,
            service_raw_price=s_data.raw_price,
            service_currency=s_data.currency,
            service_category=s_data.category,
            item_payload=s_data.raw_payload
        )
        session.add(raw_service)
        
    await session.commit()
    return raw_clinic


# =====================================================================
# NORMALIZED LAYER OPERATIONS
# =====================================================================

async def normalize_and_upsert_clinic(
    session: AsyncSession,
    raw_clinic: RawClinic
) -> Clinic:
    """
    Processes raw clinic data, normalizes attributes, and upserts into public.clinics.
    Matches clinic via `source_url`.
    """
    if not raw_clinic.source_url:
        raise ValueError("Cannot normalize a clinic without a source_url")

    # Normalize fields - safe async retrieval of first RawService for clinic details
    first_svc = None
    try:
        if raw_clinic.raw_services:
            first_svc = raw_clinic.raw_services[0]
    except Exception:
        pass

    if not first_svc:
        # Load from DB to avoid greenlet/lazy-load errors
        res = await session.execute(
            select(RawService).where(RawService.scrape_id == raw_clinic.id).limit(1)
        )
        first_svc = res.scalar_one_or_none()

    if first_svc:
        norm_name = (first_svc.clinic_name or raw_clinic.parser_name or "Unknown Clinic").strip()
        norm_city = (raw_clinic.city or "Unknown City").strip()
        norm_address = first_svc.clinic_address.strip() if first_svc.clinic_address else None
        norm_phone = clean_phone(first_svc.clinic_phone)
        norm_working_hours = first_svc.clinic_hours.strip() if first_svc.clinic_hours else None
    else:
        norm_name = (raw_clinic.parser_name or "Unknown Clinic").strip()
        norm_city = (raw_clinic.city or "Unknown City").strip()
        norm_address = None
        norm_phone = None
        norm_working_hours = None

    # Check if clinic already exists by source_url
    query = select(Clinic).where(Clinic.source_url == raw_clinic.source_url)
    result = await session.execute(query)
    existing_clinic = result.scalar_one_or_none()

    if existing_clinic:
        # Update existing clinic
        existing_clinic.name = norm_name
        existing_clinic.city = norm_city
        existing_clinic.address = norm_address
        existing_clinic.phone = norm_phone
        existing_clinic.working_hours = norm_working_hours
        db_clinic = existing_clinic
    else:
        # Create new clinic
        db_clinic = Clinic(
            id=uuid.uuid4(),
            name=norm_name,
            city=norm_city,
            address=norm_address,
            phone=norm_phone,
            working_hours=norm_working_hours,
            source_url=raw_clinic.source_url
        )
        session.add(db_clinic)

    await session.flush()
    return db_clinic


async def normalize_and_deduplicate_services(
    session: AsyncSession,
    clinic_id: uuid.UUID,
    raw_services: List[RawService],
    parsed_at: datetime
) -> List[Service]:
    """
    Normalizes services for a clinic and saves them.
    Deduplication strategy:
    1. Find all active services for this clinic whose `raw_name` matches the current batch.
    2. Deactivate them (set `is_active=False`).
    3. Insert the new batch of services as `is_active=True`.
    """
    if not raw_services:
        return []

    # 1. Bulk deactivate existing active services matching the names of the incoming batch
    raw_names = [s.raw_name for s in raw_services if s.raw_name]
    
    if raw_names:
        deactivate_stmt = (
            update(Service)
            .where(
                and_(
                    Service.clinic_id == clinic_id,
                    Service.raw_name.in_(raw_names),
                    Service.is_active == True
                )
            )
            .values(is_active=False)
        )
        await session.execute(deactivate_stmt)

    # 2. Insert new normalized services
    new_services = []
    for raw_s in raw_services:
        if not raw_s.raw_name:
            continue

        price_kzt = parse_raw_price(raw_s.raw_price)
        if raw_s.currency and raw_s.currency.upper() == "USD":
            from src.config import settings
            price_kzt = price_kzt * Decimal(str(settings.USD_TO_KZT_RATE))
        
        # Simple heuristic mapping for MVP category/norm_name
        # In a real app, this would use a mapping catalog or an LLM
        norm_name = raw_s.raw_name.strip()
        category = raw_s.category.strip() if raw_s.category else "General"

        db_service = Service(
            id=uuid.uuid4(),
            clinic_id=clinic_id,
            raw_name=raw_s.raw_name.strip(),
            norm_name=norm_name,
            category=category,
            price_kzt=price_kzt,
            currency="KZT",
            duration_days=None,  # parsed if available in payload
            parsed_at=parsed_at,
            is_active=True
        )
        session.add(db_service)
        new_services.append(db_service)

    await session.commit()
    return new_services


async def deactivate_stale_services(
    session: AsyncSession,
    days: int = 30
) -> int:
    """
    Sets is_active=False for all services whose parsed_at is older than `days` ago.
    Returns the number of affected rows.
    """
    # Use timezone-aware UTC datetime since parsed_at uses timezone=True
    threshold = datetime.now(timezone.utc) - timedelta(days=days)
    
    stmt = (
        update(Service)
        .where(
            and_(
                Service.is_active == True,
                Service.parsed_at < threshold
            )
        )
        .values(is_active=False)
    )
    
    result = await session.execute(stmt)
    await session.commit()
    return result.rowcount
