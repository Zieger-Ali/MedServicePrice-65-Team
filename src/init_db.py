import asyncio
import sys
from sqlalchemy import text
from src.config import settings
from src.db.session import engine
from src.db.models import Base


async def init_db() -> None:
    """
    Initializes the PostgreSQL database by creating schemas and all registered tables.
    """
    print("Connecting to the database to initialize tables...")
    print(f"Target DB URL: {settings.DATABASE_URL.split('@')[-1]}")  # Hide credentials

    try:
        async with engine.begin() as conn:
            # 1. Create the 'raw' schema if it does not exist
            print("Creating schema 'raw' if not exists...")
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS raw;"))
            
            # 2. Create all tables defined in metadata
            print("Creating all tables across schemas...")
            await conn.run_sync(Base.metadata.create_all)
            
        # 3. Seed catalog services
        from src.db.session import AsyncSessionLocal
        async with AsyncSessionLocal() as session:
            await seed_catalog(session)
            
        print("Database initialization completed successfully!")
    except Exception as e:
        print(f"Error initializing database: {e}", file=sys.stderr)
        raise


async def seed_catalog(session: AsyncSessionLocal) -> None:
    from sqlalchemy import select
    from src.db.models.normalized import ServiceCatalog
    from src.db.catalog_data import BASE_CATALOG_SERVICES
    
    # Check if catalog is already seeded
    query = select(ServiceCatalog).limit(1)
    result = await session.execute(query)
    exists = result.scalar_one_or_none() is not None
    
    if exists:
        print("Service catalog already seeded. Skipping.")
        return
        
    print(f"Seeding {len(BASE_CATALOG_SERVICES)} items into ServiceCatalog...")
    for name, cat in BASE_CATALOG_SERVICES:
        db_item = ServiceCatalog(name=name, category=cat)
        session.add(db_item)
    await session.commit()
    print("Catalog seeding complete!")


if __name__ == "__main__":
    # Allow running this script directly
    asyncio.run(init_db())
