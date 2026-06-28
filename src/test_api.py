"""
MedServicePrice.kz — API Integration and Route Verification Test
==================================================================
Файл: src/test_api.py
"""

import asyncio
import sys
import uuid
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from fastapi.testclient import TestClient

from src.db.base import Base
from src.db.models.normalized import Clinic, Service, ServiceCatalog, ServiceCategory
from src.db.session import get_db
from src.api.main import app

# Create SQLite in-memory engine for API testing
engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
async_session = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False
)

async def override_get_db():
    """Override get_db to use SQLite test session."""
    async with async_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

# Apply dependency override
app.dependency_overrides[get_db] = override_get_db

async def seed_test_data() -> dict:
    """Seed sample data in test database."""
    async with engine.begin() as conn:
        await conn.execute(text("ATTACH DATABASE ':memory:' AS raw;"))
        await conn.run_sync(Base.metadata.create_all)

    data = {}
    async with async_session() as session:
        # 1. Seed ServiceCatalog
        c1 = ServiceCatalog(
            id=uuid.uuid4(),
            name="Общий анализ крови (ОАК) с лейкоцитарной формулой",
            category=ServiceCategory.LABORATORY
        )
        c2 = ServiceCatalog(
            id=uuid.uuid4(),
            name="УЗИ щитовидной железы",
            category=ServiceCategory.ULTRASOUND
        )
        session.add_all([c1, c2])

        # 2. Seed Clinics
        clinic1 = Clinic(
            id=uuid.uuid4(),
            name="Clinica Almaty",
            city="Almaty",
            address="ul. Abaya 10",
            phone="+77271112233",
            working_hours="08:00 - 20:00",
            source_url="https://clinica1.kz"
        )
        clinic2 = Clinic(
            id=uuid.uuid4(),
            name="Clinica Astana",
            city="Astana",
            address="ul. Mangilik El 5",
            phone="+77172223344",
            working_hours="09:00 - 18:00",
            source_url="https://clinica2.kz"
        )
        session.add_all([clinic1, clinic2])
        await session.flush()

        # 3. Seed Services
        s1 = Service(
            id=uuid.uuid4(),
            clinic_id=clinic1.id,
            catalog_service_id=c1.id,
            raw_name="ОАК",
            norm_name=c1.name,
            category=c1.category.value,
            price_kzt=Decimal("4500.00"),
            currency="KZT",
            parsed_at=datetime.now(timezone.utc),
            is_active=True
        )
        s2 = Service(
            id=uuid.uuid4(),
            clinic_id=clinic1.id,
            catalog_service_id=c2.id,
            raw_name="УЗИ щитовидки",
            norm_name=c2.name,
            category=c2.category.value,
            price_kzt=Decimal("6000.00"),
            currency="KZT",
            parsed_at=datetime.now(timezone.utc),
            is_active=True
        )
        s3 = Service(
            id=uuid.uuid4(),
            clinic_id=clinic2.id,
            catalog_service_id=c1.id,
            raw_name="Анализ крови общий",
            norm_name=c1.name,
            category=c1.category.value,
            price_kzt=Decimal("4800.00"),
            currency="KZT",
            parsed_at=datetime.now(timezone.utc),
            is_active=True
        )
        # Price history entry (inactive)
        s1_old = Service(
            id=uuid.uuid4(),
            clinic_id=clinic1.id,
            catalog_service_id=c1.id,
            raw_name="ОАК",
            norm_name=c1.name,
            category=c1.category.value,
            price_kzt=Decimal("4000.00"),
            currency="KZT",
            parsed_at=datetime.now(timezone.utc) - timedelta(days=5),
            is_active=False
        )
        session.add_all([s1, s2, s3, s1_old])
        await session.commit()

        data["clinics"] = [clinic1, clinic2]
        data["services"] = [s1, s2, s3, s1_old]
        data["catalog"] = [c1, c2]
    
    return data

async def run_tests():
    print("--- Starting API Endpoint Integration Tests ---")
    data = await seed_test_data()
    clinic1_id = data["clinics"][0].id
    s1_id = data["services"][0].id
    s2_id = data["services"][1].id

    # Create test client
    client = TestClient(app)

    # Test 1: Autocomplete
    print("\nTesting: GET /api/v1/search/autocomplete")
    resp = client.get("/api/v1/search/autocomplete?q=ОАК")
    assert resp.status_code == 200, resp.text
    json_data = resp.json()
    print("Response:", json_data)
    assert len(json_data["results"]) == 1
    assert "ОАК" in json_data["results"][0]["name"]

    # Test 2: Search with Filters
    print("\nTesting: GET /api/v1/search")
    resp = client.get("/api/v1/search?city=Almaty&sort_by=price_asc")
    assert resp.status_code == 200, resp.text
    json_data = resp.json()
    print(f"Response (Almaty active services): {len(json_data)} found")
    for s in json_data:
        print(f"  Service: '{s['raw_name']}' | Price: {s['price_kzt']} | Clinic: {s['clinic']['name']}")
        assert s["clinic"]["city"] == "Almaty"
        assert s["is_active"] is True
    assert len(json_data) == 2

    # Test 3: Clinic Card Details
    print(f"\nTesting: GET /api/v1/clinics/{clinic1_id}")
    resp = client.get(f"/api/v1/clinics/{clinic1_id}")
    assert resp.status_code == 200, resp.text
    json_data = resp.json()
    print(f"Clinic: '{json_data['name']}' | Services inside: {len(json_data['services'])}")
    assert len(json_data["services"]) == 2
    for s in json_data["services"]:
        assert s["is_active"] is True

    # Test 4: Price History
    print(f"\nTesting: GET /api/v1/services/{s1_id}/history")
    resp = client.get(f"/api/v1/services/{s1_id}/history")
    assert resp.status_code == 200, resp.text
    json_data = resp.json()
    print(f"Service: '{json_data['raw_name']}' | Clinic: '{json_data['clinic_name']}'")
    print("History Entries:")
    for h in json_data["history"]:
        print(f"  Price: {h['price_kzt']} | Active: {h['is_active']} | Parsed At: {h['parsed_at']}")
    assert len(json_data["history"]) == 2
    assert json_data["history"][0]["price_kzt"] == "4500.00"  # Newest first
    assert json_data["history"][1]["price_kzt"] == "4000.00"

    # Test 5: Comparison Matrix
    print(f"\nTesting: GET /api/v1/compare")
    resp = client.get(f"/api/v1/compare?service_ids={s1_id}&service_ids={s2_id}")
    assert resp.status_code == 200, resp.text
    json_data = resp.json()
    print("Compared Services:", json_data["compared_services"])
    print("Clinics in Comparison:")
    for c in json_data["clinics"]:
        print(f"  Clinic: {c['clinic_name']} ({c['city']})")
        for s in c["services"]:
            print(f"    Service: '{s['raw_name']}' | Price: {s['price_kzt']}")
    assert len(json_data["compared_services"]) == 2
    assert len(json_data["clinics"]) == 1  # Only clinic1 has both services

    print("\n--- All FastAPI Route Tests Completed Successfully! ---")

if __name__ == "__main__":
    if sys.platform.startswith("win"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

    asyncio.run(run_tests())
