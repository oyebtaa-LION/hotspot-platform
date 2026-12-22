"""
Create initial superadmin user on first deployment.
Uses raw SQL to bypass ORM enum handling issues.
"""
import asyncio
import os
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from uuid import uuid4
from datetime import datetime, timezone

sys.path.insert(0, '/app')

from app.core.security import get_password_hash


async def create_superadmin():
    db_url = os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://hotspot:hotspot@postgresql:5432/hotspot",
    )
    superadmin_email = os.getenv("SUPERADMIN_EMAIL", "admin@example.com")
    superadmin_password = os.getenv("SUPERADMIN_PASSWORD", "ChangeMe123!")
    superadmin_name = os.getenv("SUPERADMIN_NAME", "Super Admin")

    engine = create_async_engine(db_url, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        # Check if exists
        result = await session.execute(
            text("SELECT id FROM admin_users WHERE email = :email"),
            {"email": superadmin_email},
        )
        if result.scalar_one_or_none():
            print(f"Superadmin {superadmin_email} already exists, skipping.")
            return

        now = datetime.now(timezone.utc)
        pwd_hash = get_password_hash(superadmin_password)
        admin_id = str(uuid4())

        await session.execute(
            text("""
                INSERT INTO admin_users (id, email, password_hash, full_name, role,
                    is_active, is_verified, created_at, updated_at)
                VALUES (:id, :email, :pwd_hash, :full_name, :role,
                    :is_active, :is_verified, :created_at, :updated_at)
            """),
            {
                "id": admin_id,
                "email": superadmin_email,
                "pwd_hash": pwd_hash,
                "full_name": superadmin_name,
                "role": "SUPERADMIN",
                "is_active": True,
                "is_verified": True,
                "created_at": now,
                "updated_at": now,
            },
        )
        await session.commit()
        print(f"Created superadmin: {superadmin_email}")
        print("IMPORTANT: Change the default password immediately!")


if __name__ == "__main__":
    asyncio.run(create_superadmin())
