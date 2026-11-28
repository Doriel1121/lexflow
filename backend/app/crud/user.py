from datetime import datetime
from typing import List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_password_hash
from app.db.models.user import User as DBUser, UserRole
from app.schemas.user import UserCreate, UserUpdate


def normalize_email(email: Optional[str]) -> str:
    return (email or "").strip().lower()


class CRUDUser:
    async def get(self, db: AsyncSession, user_id: int) -> Optional[DBUser]:
        result = await db.execute(select(DBUser).filter(DBUser.id == user_id))
        return result.scalars().first()

    async def get_by_email(self, db: AsyncSession, email: str) -> Optional[DBUser]:
        # Case-insensitive: legacy rows may have been stored with mixed case.
        result = await db.execute(
            select(DBUser).filter(func.lower(DBUser.email) == normalize_email(email))
        )
        return result.scalars().first()

    async def get_multi(
        self,
        db: AsyncSession,
        skip: int = 0,
        limit: int = 100,
        organization_id: Optional[int] = None,
    ) -> List[DBUser]:
        query = select(DBUser).order_by(DBUser.id)
        if organization_id is not None:
            query = query.filter(DBUser.organization_id == organization_id)
        result = await db.execute(query.offset(max(0, skip)).limit(min(max(1, limit), 200)))
        return list(result.scalars().all())

    async def create(self, db: AsyncSession, user_in: UserCreate, organization_id: Optional[int] = None) -> DBUser:
        db_user = DBUser(
            email=normalize_email(user_in.email),
            hashed_password=get_password_hash(user_in.password),
            full_name=user_in.full_name,
            is_active=True,
            is_superuser=False,
            social_id=user_in.social_id,
            provider=user_in.provider,
            role=user_in.role or UserRole.LAWYER,
            organization_id=organization_id,
            password_changed_at=datetime.utcnow(),
        )
        db.add(db_user)
        await db.commit()
        await db.refresh(db_user)
        return db_user

    async def update(self, db: AsyncSession, user_id: int, user_in: UserUpdate) -> Optional[DBUser]:
        db_user = await self.get(db, user_id)
        if not db_user:
            return None

        update_data = user_in.model_dump(exclude_unset=True)
        if "email" in update_data and update_data["email"]:
            update_data["email"] = normalize_email(update_data["email"])
        if "password" in update_data:
            password = update_data.pop("password")
            if password:
                update_data["hashed_password"] = get_password_hash(password)
                update_data["password_changed_at"] = datetime.utcnow()

        for field, value in update_data.items():
            setattr(db_user, field, value)

        await db.commit()
        await db.refresh(db_user)
        return db_user

    async def set_password(self, db: AsyncSession, user: DBUser, new_password: str) -> DBUser:
        user.hashed_password = get_password_hash(new_password)
        user.password_changed_at = datetime.utcnow()
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user

    async def deactivate(self, db: AsyncSession, user_id: int) -> Optional[DBUser]:
        """Deactivate instead of deleting so audit history and authorship stay intact."""
        db_user = await self.get(db, user_id)
        if not db_user:
            return None
        db_user.is_active = False
        db_user.deactivated_at = datetime.utcnow()
        db_user.google_access_token = None
        db_user.google_refresh_token = None
        await db.commit()
        await db.refresh(db_user)
        return db_user

    # Back-compat name used by older endpoints.
    async def delete(self, db: AsyncSession, user_id: int) -> Optional[DBUser]:
        return await self.deactivate(db, user_id)


user_crud = CRUDUser()
