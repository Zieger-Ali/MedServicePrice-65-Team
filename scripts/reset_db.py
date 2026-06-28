import asyncio
import sys
import os

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.db.session import engine
from sqlalchemy import text

async def reset_db():
    async with engine.begin() as conn:
        print("Truncating tables raw.raw_scrapes, public.clinics, public.services...")
        await conn.execute(text("TRUNCATE TABLE raw.raw_services, raw.raw_scrapes CASCADE;"))
        await conn.execute(text("TRUNCATE TABLE public.services, public.clinics CASCADE;"))
        
        print("Ensuring latitude and longitude columns exist on public.clinics...")
        await conn.execute(text("ALTER TABLE public.clinics ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION;"))
        await conn.execute(text("ALTER TABLE public.clinics ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION;"))
        
        print("Database reset and updated successfully!")

if __name__ == "__main__":
    asyncio.run(reset_db())
