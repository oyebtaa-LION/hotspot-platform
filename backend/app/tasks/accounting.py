"""Scheduled RADIUS accounting enrichment."""
import asyncio
from sqlalchemy.ext.asyncio import AsyncSession,async_sessionmaker,create_async_engine
from sqlalchemy.pool import NullPool
from app.core.config import settings
from app.services.accounting_enrichment import enrich_all
from app.tasks.celery_app import celery_app
@celery_app.task(name='hotspot.accounting.enrich_all',queue='default')
def enrich_all_task():
 async def run():
  engine=create_async_engine(settings.DATABASE_URL,poolclass=NullPool);factory=async_sessionmaker(engine,class_=AsyncSession,expire_on_commit=False)
  try:
   async with factory() as db:return await enrich_all(db)
  finally:await engine.dispose()
 return asyncio.run(run())
celery_app.conf.beat_schedule={**(celery_app.conf.beat_schedule or {}),'accounting-enrich-every-15-minutes':{'task':'hotspot.accounting.enrich_all','schedule':900.0}}
