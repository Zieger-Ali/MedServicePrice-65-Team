import asyncio
import sys
from decimal import Decimal
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from src.db.base import Base
from src.db.models.raw import RawClinic, RawService
from src.db.models.normalized import Clinic, Service, ServiceCatalog
from src.schemas.clinic import RawClinicCreate
from src.schemas.service import RawServiceCreate
from src.db.crud import ingest_raw_clinic_and_services
from src.init_db import seed_catalog
from src.db.normalization import run_normalization_pipeline, clean_text, find_best_catalog_match, fuzz


async def test_normalization_module() -> None:
    print("--- Starting Normalization & Fuzzy Match Integration Test ---")

    # 1. Setup SQLite async in-memory database with attached 'raw' schema
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async_session = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False
    )

    async with engine.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS raw;"))
        await conn.run_sync(Base.metadata.create_all)
        print("[OK] Schemas and tables initialized.")

    # 2. Seed Catalog
    async with async_session() as session:
        await seed_catalog(session)
        
        # Verify 50 catalog items
        q_count = await session.execute(select(ServiceCatalog))
        catalog_items = q_count.scalars().all()
        print(f"[OK] Seeded {len(catalog_items)} items into the ServiceCatalog reference table.")
        assert len(catalog_items) == 50, f"Expected 50 items, got {len(catalog_items)}"

    # 3. Add Raw Test Services containing name variants to match or send to unmatched queue
    raw_clinic_in = RawClinicCreate(
        name="Test Normalization Lab",
        city="Almaty",
        address="Kazybek Bi 50",
        phone="+77771112233",
        working_hours="24/7",
        source_url="https://testnorm.kz",
        raw_payload={}
    )

    # List of raw services to test mapping variations
    # We will test common abbreviations, word order swaps, thyroid synonyms, and a completely unknown service
    raw_services_in = [
        RawServiceCreate(
            raw_name="ОАК",  # Abbreviation -> "Общий анализ крови" -> should match catalog
            raw_price="3500",
            currency="KZT",
            category="Общие анализы"
        ),
        RawServiceCreate(
            raw_name="анализ мочи общий с микроскопией осадка",  # Swapped word order -> should match OAM catalog item
            raw_price="2200",
            currency="KZT",
            category="Моча"
        ),
        RawServiceCreate(
            raw_name="УЗИ щитовидки",  # Synonym -> "УЗИ щитовидной железы" -> should match
            raw_price="5000",
            currency="KZT",
            category="Ультразвук"
        ),
        RawServiceCreate(
            raw_name="Первичная консультация врача-невролога",  # Complex name variance -> should match "Прием невролога"
            raw_price="12000",
            currency="KZT",
            category="Приемы"
        ),
        RawServiceCreate(
            raw_name="Экзотическая китайская акупунктура иглоукалывание",  # Completely unknown service -> should fail threshold (unmatched)
            raw_price="15000",
            currency="KZT",
            category="Нетрадиционная медицина"
        )
    ]

    async with async_session() as session:
        raw_clinic = await ingest_raw_clinic_and_services(session, raw_clinic_in, raw_services_in)
        print(f"[OK] Ingested {len(raw_services_in)} raw services for fuzzy matching tests.")

    # 4. Execute Normalization Pipeline
    async with async_session() as session:
        print("\nRunning ETL normalization pipeline...")
        stats = await run_normalization_pipeline(session, threshold=85.0)
        print(f"Pipeline Stats: {stats}")
        assert stats["services_processed"] == 5
        assert stats["services_auto_matched"] == 4
        assert stats["services_unmatched_queue"] == 1

    # 5. Query and Assert Mapped Results
    async with async_session() as session:
        # Check matched services
        q_matched = await session.execute(
            select(Service).where(Service.catalog_service_id.is_not(None))
        )
        matched_services = q_matched.scalars().all()
        print(f"\n[OK] Auto-matched services (Confidence >= 85%):")
        for s in matched_services:
            # Fetch related catalog name
            q_cat = await session.execute(select(ServiceCatalog).where(ServiceCatalog.id == s.catalog_service_id))
            cat_item = q_cat.scalar_one()
            
            # Print similarity score to verify
            score = fuzz.token_sort_ratio(clean_text(s.raw_name), clean_text(cat_item.name))
            print(f"     Raw: '{s.raw_name}'")
            print(f"     -> Matched Catalog: '{cat_item.name}' | Category: '{cat_item.category}' | Similarity: {score:.1f}%")
            
            # Specific assertions
            if s.raw_name == "ОАК":
                assert cat_item.name == "Общий анализ крови (ОАК) с лейкоцитарной формулой"
            elif "мочи" in s.raw_name:
                assert cat_item.name == "Общий анализ мочи (ОАМ) с микроскопией осадка"
            elif "щитовидки" in s.raw_name:
                assert cat_item.name == "УЗИ щитовидной железы"
            elif "невролога" in s.raw_name:
                assert cat_item.name == "Прием невролога (первичная консультация)"

        # Check Unmatched Queue (Confidence < 85%)
        print("\nQuerying 'Unmatched Queue' (norm_name IS NULL):")
        q_unmatched = await session.execute(
            select(Service).where(Service.catalog_service_id.is_(None))
        )
        unmatched_services = q_unmatched.scalars().all()
        assert len(unmatched_services) == 1, f"Expected 1 unmatched service, got {len(unmatched_services)}"
        
        for s in unmatched_services:
            print(f"     [Unmatched] Raw: '{s.raw_name}' | Temp Category: '{s.category}' | Norm Name: {s.norm_name} (None)")
            assert s.raw_name == "Экзотическая китайская акупунктура иглоукалывание"
            assert s.catalog_service_id is None
            assert s.norm_name is None

    print("\n--- All normalization tests completed successfully! ---")


if __name__ == "__main__":
    if sys.platform.startswith("win"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

    asyncio.run(test_normalization_module())
