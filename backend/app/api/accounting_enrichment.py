"""Phase 12 device profiles, heatmaps and transparent forecasts."""
from datetime import datetime,timedelta,timezone
from fastapi import APIRouter,Depends,Query
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import TenantContext,get_tenant_context
from app.db.session import get_db
from app.services.accounting_enrichment import set_tenant,enrich_tenant
router=APIRouter(prefix='/tenant/accounting',tags=['Accounting Enrichment'])
def tid(c):
 if not c.tenant:raise __import__('fastapi').HTTPException(403,'Tenant context required')
 return str(c.tenant.id)
@router.post('/enrich')
async def enrich(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):return await enrich_tenant(db,tid(c))
@router.get('/devices')
async def devices(limit:int=Query(100,ge=1,le=500),active:bool|None=None,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await set_tenant(db,t);where='' if active is None else ' AND is_currently_active=:active';rows=(await db.execute(sql_text(f"SELECT * FROM device_profiles WHERE tenant_id=CAST(:t AS uuid){where} ORDER BY last_seen_at DESC LIMIT :l"),{'t':t,'active':active,'l':limit})).mappings().all();return [dict(x) for x in rows]
@router.get('/heatmap')
async def heatmap(days:int=Query(30,ge=1,le=365),c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await set_tenant(db,t);since=datetime.now(timezone.utc)-timedelta(days=days);rows=(await db.execute(sql_text("""SELECT EXTRACT(ISODOW FROM a.acctstarttime)::int weekday,EXTRACT(HOUR FROM a.acctstarttime)::int hour_of_day,COALESCE(l.name,n.name,'Unassigned') location_name,count(*) sessions,count(DISTINCT a.callingstationid) devices,COALESCE(sum(COALESCE(a.acctinputoctets,0)+COALESCE(a.acctoutputoctets,0)),0) bytes_total,COALESCE(sum(a.acctsessiontime),0) seconds_total FROM radacct a LEFT JOIN nas n ON n.tenant_id=a.tenant_id AND CAST(n.ip_address AS text)=a.nasipaddress LEFT JOIN locations l ON l.tenant_id=a.tenant_id AND CAST(l.id AS text)=n.location WHERE a.tenant_id=CAST(:t AS uuid) AND a.acctstarttime>=:since GROUP BY 1,2,3 ORDER BY 1,2,3"""),{'t':t,'since':since})).mappings().all();return {'window_days':days,'cells':[dict(x) for x in rows]}
@router.get('/forecast')
async def forecast(days:int=Query(60,ge=14,le=365),c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await set_tenant(db,t);since=datetime.now(timezone.utc)-timedelta(days=days);summary=(await db.execute(sql_text("SELECT count(*) sessions,count(DISTINCT acctstarttime::date) observed_days,min(acctstarttime) first_seen,max(acctstarttime) last_seen FROM radacct WHERE tenant_id=CAST(:t AS uuid) AND acctstarttime>=:since"),{'t':t,'since':since})).mappings().one()
 if summary['sessions']<20 or summary['observed_days']<14:return {'status':'insufficient_data','required_sessions':20,'required_observed_days':14,**dict(summary),'forecast':[]}
 rows=(await db.execute(sql_text("""WITH hourly AS(SELECT acctstarttime::date observed_date,EXTRACT(ISODOW FROM acctstarttime)::int weekday,EXTRACT(HOUR FROM acctstarttime)::int hour_of_day,count(*) sessions,count(DISTINCT callingstationid) devices,COALESCE(sum(COALESCE(acctinputoctets,0)+COALESCE(acctoutputoctets,0)),0) bytes_total FROM radacct WHERE tenant_id=CAST(:t AS uuid) AND acctstarttime>=:since GROUP BY 1,2,3) SELECT weekday,hour_of_day,round(avg(sessions),2) expected_sessions,round(avg(devices),2) expected_devices,round(avg(bytes_total),2) expected_bytes,max(sessions) observed_peak_sessions,count(*) samples FROM hourly GROUP BY weekday,hour_of_day ORDER BY expected_sessions DESC,hour_of_day LIMIT 168"""),{'t':t,'since':since})).mappings().all();return {'status':'ready','method':'weekday_hour_historical_average','window_days':days,'confidence':'medium' if summary['observed_days']>=28 else 'low',**dict(summary),'forecast':[dict(x) for x in rows]}
@router.get('/summary')
async def summary(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await set_tenant(db,t);return dict((await db.execute(sql_text("SELECT count(*) profiles,count(*) FILTER(WHERE is_currently_active) active_devices,COALESCE(sum(total_sessions),0) sessions,COALESCE(sum(total_upload_bytes+total_download_bytes),0) bytes_total,max(last_seen_at) last_seen,max(enriched_at) enriched_at FROM device_profiles WHERE tenant_id=CAST(:t AS uuid)"),{'t':t})).mappings().one())
