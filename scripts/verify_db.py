"""
scripts/verify_db.py — Диагностика состояния БД MedServicePrice.kz
"""
import asyncio
import sys
import os

# Устанавливаем UTF-8 вывод для Windows
if sys.platform.startswith("win"):
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from src.db.session import engine
from sqlalchemy import text


async def main():
    async with engine.connect() as conn:
        print("=" * 62)
        print("  ДИАГНОСТИКА БД MedServicePrice.kz")
        print("=" * 62)

        r = await conn.execute(text("SELECT COUNT(*) FROM public.services"))
        total = r.scalar()
        print(f"\nВсего в public.services: {total}")

        r2 = await conn.execute(text(
            "SELECT is_active, COUNT(*) FROM public.services GROUP BY is_active"
        ))
        print("\nПо флагу is_active:")
        for row in r2:
            print(f"  is_active={row[0]}: {row[1]}")

        r3 = await conn.execute(text("""
            SELECT c.city,
                   COUNT(s.id) as total,
                   SUM(CASE WHEN s.is_active THEN 1 ELSE 0 END) as active
            FROM public.services s
            JOIN public.clinics c ON s.clinic_id = c.id
            GROUP BY c.city ORDER BY c.city
        """))
        print("\nПо городам (total / active):")
        for row in r3:
            print(f"  {row[0]}: total={row[1]}, active={row[2]}")

        r4 = await conn.execute(text("""
            SELECT c.name, c.city, c.latitude, c.longitude,
                   COUNT(s.id) as svc_count
            FROM public.clinics c
            LEFT JOIN public.services s ON s.clinic_id = c.id AND s.is_active = TRUE
            GROUP BY c.id, c.name, c.city, c.latitude, c.longitude
            ORDER BY c.city, c.name
        """))
        print("\nКлиники с координатами:")
        for row in r4:
            lat, lon = row[2], row[3]
            coords = f"lat={lat:.4f} lon={lon:.4f}" if lat else "НЕТ КООРДИНАТ"
            print(f"  {str(row[1])[:12]:12s} | {str(row[0])[:30]:30s} | {coords} | svc={row[4]}")

        r5 = await conn.execute(text("""
            SELECT category, COUNT(*) as cnt
            FROM public.services WHERE is_active = TRUE
            GROUP BY category ORDER BY cnt DESC
        """))
        print("\nПо категориям (активные):")
        for row in r5:
            print(f"  {str(row[0] or 'NULL'):35s}: {row[1]}")

        print("\n" + "=" * 62)


if __name__ == "__main__":
    asyncio.run(main())
