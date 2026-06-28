import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from src.db.base import Base
from src.db.models.raw import RawClinic, RawService
from src.db.models.normalized import Clinic, Service
from src.schemas.clinic import RawClinicCreate
from src.schemas.service import RawServiceCreate
from src.db.crud import (
    ingest_raw_clinic_and_services,
    normalize_and_upsert_clinic,
    normalize_and_deduplicate_services,
    deactivate_stale_services
)


async def run_verification() -> None:
    print("--- Starting database and logic verification ---")
    
    # 1. Setup in-memory SQLite async engine
    # In SQLite, schemas are implemented by attaching another database.
    # We will attach an in-memory database as 'raw'.
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    
    async_session = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False
    )
    
    async with engine.begin() as conn:
        # Attach in-memory DB as 'raw' schema so SQLite matches PostgreSQL schema behavior
        await conn.execute(text("ATTACH DATABASE ':memory:' AS raw;"))
        # Create all tables across both schemas
        await conn.run_sync(Base.metadata.create_all)
        print("[OK] Schemas and tables initialized in SQLite.")

    async with async_session() as session:
        # Prepare mock raw parsed data
        raw_clinic_in = RawClinicCreate(
            name=" MedCenter Almaty  ",
            city="Almaty",
            address="ul. Abaya 42",
            phone="+7 (727) 123-45-67",
            working_hours="09:00 - 18:00",
            source_url="https://medcenter.kz/almaty",
            raw_payload={"scraped_by": "almaty_scraper", "version": 1.0}
        )
        
        raw_services_in = [
            RawServiceCreate(
                raw_name="УЗИ брюшной полости",
                raw_price=" 15 000 тг ",
                currency="KZT",
                category="Ультразвуковая диагностика",
                raw_payload={"duration": "20 min"}
            ),
            RawServiceCreate(
                raw_name="Прием терапевта",
                raw_price="8000 KZT",
                currency="KZT",
                category="Консультации",
                raw_payload={"duration": "30 min"}
            )
        ]
        
        # 2. Ingest raw data
        print("\nStep 1: Ingesting raw clinic and service data...")
        raw_db_clinic = await ingest_raw_clinic_and_services(
            session=session,
            clinic_data=raw_clinic_in,
            services_data=raw_services_in
        )
        print(f"[OK] Ingested raw clinic. ID: {raw_db_clinic.id}, Name: '{raw_db_clinic.name}'")
        
        # Query and assert raw services
        q_raw_services = await session.execute(
            select(RawService).where(RawService.raw_clinic_id == raw_db_clinic.id)
        )
        raw_services_list = q_raw_services.scalars().all()
        assert len(raw_services_list) == 2, f"Expected 2 raw services, got {len(raw_services_list)}"
        print(f"[OK] Verified 2 raw services stored in database.")

        # 3. Normalize and upsert clinic
        print("\nStep 2: Normalizing and upserting clinic...")
        norm_clinic = await normalize_and_upsert_clinic(session, raw_db_clinic)
        print(f"[OK] Normalized clinic. ID: {norm_clinic.id}")
        print(f"     Name: '{norm_clinic.name}' (Cleaned)")
        print(f"     Phone: '{norm_clinic.phone}' (Sanitized)")
        assert norm_clinic.name == "MedCenter Almaty"
        assert norm_clinic.phone == "+77271234567"

        # 4. Normalize and deduplicate services (First Run)
        print("\nStep 3: Processing first batch of services...")
        now = datetime.now(timezone.utc)
        first_batch = await normalize_and_deduplicate_services(
            session=session,
            clinic_id=norm_clinic.id,
            raw_services=raw_services_list,
            parsed_at=now
        )
        print(f"[OK] Processed {len(first_batch)} services.")
        for s in first_batch:
            print(f"     Service: '{s.raw_name}' -> Price: {s.price_kzt} {s.currency}, Active: {s.is_active}")
            assert s.is_active is True
            assert s.price_kzt in (Decimal("15000.00"), Decimal("8000.00"))

        # 5. Ingest updated raw services (Second Run with new price)
        print("\nStep 4: Parsing same services again with updated price...")
        updated_raw_services_in = [
            RawServiceCreate(
                raw_name="УЗИ брюшной полости",
                raw_price=" 16 500 тг ",  # Price increased from 15k to 16.5k
                currency="KZT",
                category="Ультразвуковая диагностика",
                raw_payload={"duration": "20 min"}
            )
        ]
        
        # Save raw again
        raw_db_clinic_2 = await ingest_raw_clinic_and_services(
            session=session,
            clinic_data=raw_clinic_in,
            services_data=updated_raw_services_in
        )
        
        q_raw_services_2 = await session.execute(
            select(RawService)
            .where(RawService.raw_clinic_id == raw_db_clinic_2.id)
            .where(RawService.raw_name == "УЗИ брюшной полости")
        )
        raw_services_2_list = q_raw_services_2.scalars().all()
        
        # Run normalization & deduplication
        later = now + timedelta(hours=1)
        second_batch = await normalize_and_deduplicate_services(
            session=session,
            clinic_id=norm_clinic.id,
            raw_services=raw_services_2_list,
            parsed_at=later
        )
        
        q_all_uzi = await session.execute(
            select(Service)
            .where(Service.clinic_id == norm_clinic.id)
            .where(Service.raw_name == "УЗИ брюшной полости")
            .order_by(Service.parsed_at.desc())
        )
        uzi_versions = q_all_uzi.scalars().all()
        
        print(f"[OK] Verified historical versions of 'УЗИ брюшной полости':")
        assert len(uzi_versions) == 2, f"Expected 2 versions in history, got {len(uzi_versions)}"
        
        # Newest should be active
        assert uzi_versions[0].price_kzt == Decimal("16500.00")
        assert uzi_versions[0].is_active is True
        print(f"     Current: Price: {uzi_versions[0].price_kzt}, Active: {uzi_versions[0].is_active}")
        
        # Oldest should be inactive
        assert uzi_versions[1].price_kzt == Decimal("15000.00")
        assert uzi_versions[1].is_active is False
        print(f"     Historical: Price: {uzi_versions[1].price_kzt}, Active: {uzi_versions[1].is_active}")

        # 6. Test stale services deactivation (30+ days)
        print("\nStep 5: Testing deactivation of stale services (older than 30 days)...")
        # Let's manually set one service's parsed_at to 32 days ago
        stale_parsed_at = datetime.now(timezone.utc) - timedelta(days=32)
        q_stale_svc = await session.execute(
            select(Service).where(Service.raw_name == "Прием терапевта")
        )
        therapist_svc = q_stale_svc.scalar_one()
        therapist_svc.parsed_at = stale_parsed_at
        await session.commit()
        
        # Run deactivation logic
        deactivated_count = await deactivate_stale_services(session, days=30)
        print(f"[OK] Deactivated {deactivated_count} stale service(s).")
        assert deactivated_count == 1
        
        # Refresh and verify
        await session.refresh(therapist_svc)
        assert therapist_svc.is_active is False
        print(f"     Therapist service (parsed 32 days ago) - Active: {therapist_svc.is_active}")

        print("\n--- All tests completed successfully! ---")

if __name__ == "__main__":
    asyncio.run(run_verification())
