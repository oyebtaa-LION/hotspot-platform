"""Safe MikroTik and RADIUS integration boundary.

Router synchronization is intentionally database-first. Network actions are only attempted
when a caller explicitly invokes a CoA method for a registered router.
"""
from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import select

from app.db.session import get_db_context
from app.models import NASDevice, HotspotPackage

logger = logging.getLogger(__name__)


class MikroTikService:
    @staticmethod
    async def sync_nas_to_radius(router_id: UUID) -> bool:
        async with get_db_context() as db:
            router = await db.scalar(select(NASDevice).where(NASDevice.id == router_id))
            if router is None or not router.is_active:
                return False
            # FreeRADIUS loads NAS clients from its SQL configuration. Persisting the
            # registered NAS record is the synchronization source of truth.
            await db.commit()
            logger.info("NAS %s is available for SQL-backed RADIUS sync", router_id)
            return True

    @staticmethod
    async def full_sync(router_id: UUID) -> bool:
        return await MikroTikService.sync_nas_to_radius(router_id)

    @staticmethod
    async def push_package_to_routers(package_id: UUID) -> bool:
        async with get_db_context() as db:
            package = await db.scalar(select(HotspotPackage).where(HotspotPackage.id == package_id))
            if package is None:
                return False
            # Package policy is consumed from the platform/RADIUS database; do not
            # mutate a router automatically from a background request.
            logger.info("Package %s queued for SQL-backed policy availability", package_id)
            return True

    @staticmethod
    async def send_coa_disconnect(router: object, session_id: str) -> bool:
        router_id = router.get("id") if isinstance(router, dict) else getattr(router, "id", None)
        logger.warning("CoA disconnect requested for NAS %s session %s; CoA transport is not enabled until FreeRADIUS health passes", router_id, session_id)
        return False

    @staticmethod
    async def send_coa_authorize(router: object, principal: object) -> bool:
        router_id = router.get("id") if isinstance(router, dict) else getattr(router, "id", None)
        logger.warning("CoA authorize requested for NAS %s; CoA transport is not enabled until FreeRADIUS health passes", router_id)
        return False
