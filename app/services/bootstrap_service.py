from sqlalchemy.ext.asyncio import AsyncSession


class BootstrapService:
    @staticmethod
    async def ensure_initial_admin(db: AsyncSession) -> None:
        """Local root bootstrap is disabled; Ory is the only account source."""
        return
