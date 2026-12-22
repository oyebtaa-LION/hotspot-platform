"""Phase 8 PMS integrations: tenant management and idempotent inbound events."""
from __future__ import annotations
import hashlib, hmac, json, secrets
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Query
from pydantic import BaseModel, Field
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import TenantContext, get_tenant_context
from app.db.session import get_db
from app.services.radius_provisioning import provision_radius_user, deprovision_radius_user

router=APIRouter(tags=["PMS Integrations"])

class IntegrationCreate(BaseModel):
 name:str=Field(...,min_length=2,max_length=150); provider:Literal['opera','ids','custom']; location_id:Optional[UUID]=None; package_id:UUID; auto_issue_voucher:bool=True; align_expiry_to_checkout:bool=True; folio_posting_enabled:bool=False; config:dict={}
class PMSEvent(BaseModel):
 event_id:str=Field(...,min_length=1,max_length=255); event_type:Literal['check_in','check_out','reservation_update','folio_result']; reservation_id:str=Field(...,min_length=1,max_length=255); guest_reference:Optional[str]=None; guest_name:Optional[str]=None; room_number:Optional[str]=None; arrival_at:Optional[datetime]=None; departure_at:Optional[datetime]=None; folio_amount:Optional[Decimal]=None; currency:str='USD'; metadata:dict={}

def _tid(c):
 if not c.tenant: raise HTTPException(403,'Tenant context required')
 return str(c.tenant.id)
async def _set(db,tid): await db.execute(sql_text("SELECT set_config('app.current_tenant_id',:t,true)"),{'t':tid})
def _safe(r):
 d=dict(r); d.pop('webhook_token_hash',None); return d

def _code(): return ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(12))

@router.post('/tenant/pms/integrations')
async def create_integration(b:IntegrationCreate,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 tid=_tid(c); await _set(db,tid)
 for table,col,val in [('locations','id',b.location_id),('hotspot_packages','id',b.package_id)]:
  if val and not (await db.execute(sql_text(f"SELECT 1 FROM {table} WHERE {col}=:id AND tenant_id=CAST(:t AS uuid) AND deleted_at IS NULL"),{'id':val,'t':tid})).first(): raise HTTPException(404,f'{table[:-1].title()} not found')
 token=secrets.token_urlsafe(32); iid=uuid4()
 row=(await db.execute(sql_text("""INSERT INTO pms_integrations(id,tenant_id,location_id,package_id,name,provider,webhook_token_hash,webhook_token_prefix,config,auto_issue_voucher,align_expiry_to_checkout,folio_posting_enabled) VALUES(:id,CAST(:t AS uuid),:l,:p,:n,:provider,:h,:prefix,CAST(:cfg AS jsonb),:auto,:align,:folio) RETURNING *"""),{'id':iid,'t':tid,'l':b.location_id,'p':b.package_id,'n':b.name,'provider':b.provider,'h':hashlib.sha256(token.encode()).hexdigest(),'prefix':token[:8],'cfg':json.dumps(b.config),'auto':b.auto_issue_voucher,'align':b.align_expiry_to_checkout,'folio':b.folio_posting_enabled})).mappings().one(); await db.commit()
 return {**_safe(row),'webhook_token':token,'webhook_url':f'/pms/webhook/{iid}','token_notice':'Save this token now; it cannot be displayed again.'}

@router.get('/tenant/pms/integrations')
async def integrations(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 tid=_tid(c); await _set(db,tid); rows=(await db.execute(sql_text("SELECT * FROM pms_integrations WHERE tenant_id=CAST(:t AS uuid) AND deleted_at IS NULL ORDER BY created_at DESC"),{'t':tid})).mappings().all(); return [_safe(x) for x in rows]

@router.post('/tenant/pms/integrations/{iid}/rotate-token')
async def rotate(iid:UUID,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 tid=_tid(c); await _set(db,tid); token=secrets.token_urlsafe(32); r=await db.execute(sql_text("UPDATE pms_integrations SET webhook_token_hash=:h,webhook_token_prefix=:p,updated_at=now() WHERE id=:id AND tenant_id=CAST(:t AS uuid) AND deleted_at IS NULL RETURNING id"),{'h':hashlib.sha256(token.encode()).hexdigest(),'p':token[:8],'id':iid,'t':tid});
 if not r.first(): raise HTTPException(404,'Integration not found')
 await db.commit(); return {'integration_id':str(iid),'webhook_token':token,'token_notice':'Previous token is now invalid.'}

@router.get('/tenant/pms/events')
async def events(limit:int=Query(50,ge=1,le=200),c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 tid=_tid(c); await _set(db,tid); return [dict(x) for x in (await db.execute(sql_text("SELECT id,integration_id,event_id,event_type,reservation_id,status,result,error,received_at,processed_at FROM pms_events WHERE tenant_id=CAST(:t AS uuid) ORDER BY received_at DESC LIMIT :l"),{'t':tid,'l':limit})).mappings().all()]
@router.get('/tenant/pms/guest-vouchers')
async def guests(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 tid=_tid(c); await _set(db,tid); return [dict(x) for x in (await db.execute(sql_text("SELECT g.*,v.code,v.expires_at,p.name package_name FROM guest_vouchers g JOIN vouchers v ON v.id=g.voucher_id LEFT JOIN hotspot_packages p ON p.id=v.package_id WHERE g.tenant_id=CAST(:t AS uuid) ORDER BY g.created_at DESC"),{'t':tid})).mappings().all()]
@router.get('/tenant/pms/folio-posts')
async def folios(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 tid=_tid(c); await _set(db,tid); return [dict(x) for x in (await db.execute(sql_text("SELECT * FROM folio_posts WHERE tenant_id=CAST(:t AS uuid) ORDER BY created_at DESC"),{'t':tid})).mappings().all()]

@router.post('/pms/webhook/{iid}')
async def webhook(iid:UUID,b:PMSEvent,request:Request,x_pms_token:Optional[str]=Header(None),db:AsyncSession=Depends(get_db)):
 integ=(await db.execute(sql_text("SELECT * FROM resolve_pms_webhook(:id)"),{'id':iid})).mappings().first()
 if not integ or not x_pms_token or not hmac.compare_digest(hashlib.sha256(x_pms_token.encode()).hexdigest(),integ['webhook_token_hash']): raise HTTPException(401,'Invalid PMS token')
 tid=str(integ['tenant_id']); await _set(db,tid)
 eid=uuid4()
 inserted=(await db.execute(sql_text("INSERT INTO pms_events(id,tenant_id,integration_id,event_id,event_type,reservation_id,payload) VALUES(:id,CAST(:t AS uuid),:i,:e,:type,:r,CAST(:p AS jsonb)) ON CONFLICT(integration_id,event_id) DO NOTHING RETURNING id"),{'id':eid,'t':tid,'i':iid,'e':b.event_id,'type':b.event_type,'r':b.reservation_id,'p':b.model_dump_json()})).first()
 if not inserted:
  existing=(await db.execute(sql_text("SELECT status,result FROM pms_events WHERE integration_id=:i AND event_id=:e"),{'i':iid,'e':b.event_id})).mappings().first()
  return {'duplicate':True,'status':existing['status'],**(existing['result'] or {})}
 # Persist the ledger entry before business processing so a later rollback keeps
 # an auditable failed/received event instead of erasing it.
 await db.commit(); await _set(db,tid)
 result={}
 try:
  gv=(await db.execute(sql_text("SELECT g.*,v.code FROM guest_vouchers g JOIN vouchers v ON v.id=g.voucher_id WHERE g.integration_id=:i AND g.reservation_id=:r FOR UPDATE"),{'i':iid,'r':b.reservation_id})).mappings().first()
  if b.event_type=='check_in':
   if gv: result={'guest_voucher_id':str(gv['id']),'voucher_code':gv['code'],'reused':True}
   elif integ['auto_issue_voucher']:
    pkg=(await db.execute(sql_text("SELECT * FROM hotspot_packages WHERE id=:p AND tenant_id=CAST(:t AS uuid) AND is_active=true AND deleted_at IS NULL"),{'p':integ['package_id'],'t':tid})).mappings().first()
    if not pkg: raise ValueError('Configured package unavailable')
    code=_code(); vid,gid=uuid4(),uuid4(); expiry=b.departure_at if integ['align_expiry_to_checkout'] else None
    await db.execute(sql_text("INSERT INTO vouchers(id,tenant_id,package_id,code,password,status,expires_at,notes) VALUES(:id,CAST(:t AS uuid),:p,:c,:c,'unused',:x,:n)"),{'id':vid,'t':tid,'p':pkg['id'],'c':code,'x':expiry,'n':f'pms:{iid}:{b.reservation_id}'})
    await db.execute(sql_text("INSERT INTO guest_vouchers(id,tenant_id,integration_id,location_id,voucher_id,reservation_id,guest_reference,guest_name,room_number,arrival_at,departure_at) VALUES(:id,CAST(:t AS uuid),:i,:l,:v,:r,:gr,:gn,:room,:a,:d)"),{'id':gid,'t':tid,'i':iid,'l':integ['location_id'],'v':vid,'r':b.reservation_id,'gr':b.guest_reference,'gn':b.guest_name,'room':b.room_number,'a':b.arrival_at,'d':b.departure_at})
    await db.commit(); await provision_radius_user(db,tenant_id=tid,username=code,password=code,package=dict(pkg)); result={'guest_voucher_id':str(gid),'voucher_code':code,'expires_at':expiry.isoformat() if expiry else None,'reused':False}
    if integ['folio_posting_enabled'] and b.folio_amount is not None:
     fid=uuid4(); await _set(db,tid); await db.execute(sql_text("INSERT INTO folio_posts(id,tenant_id,integration_id,guest_voucher_id,reservation_id,amount,currency,description,request_payload) VALUES(:id,CAST(:t AS uuid),:i,:g,:r,:a,:c,:d,CAST(:p AS jsonb))"),{'id':fid,'t':tid,'i':iid,'g':gid,'r':b.reservation_id,'a':b.folio_amount,'c':b.currency.upper(),'d':'Guest WiFi access','p':b.model_dump_json()}); result['folio_post_id']=str(fid); result['folio_status']='pending'
  elif b.event_type=='check_out' and gv:
   await db.execute(sql_text("UPDATE guest_vouchers SET status='checked_out',departure_at=COALESCE(:d,now()),updated_at=now() WHERE id=:id"),{'d':b.departure_at,'id':gv['id']}); await db.execute(sql_text("UPDATE vouchers SET status='expired',expires_at=LEAST(COALESCE(expires_at,now()),now()),updated_at=now() WHERE id=:v"),{'v':gv['voucher_id']}); await db.commit(); await deprovision_radius_user(db,tenant_id=tid,username=gv['code']); result={'guest_voucher_id':str(gv['id']),'access_revoked':True}
  else: result={'handled':False,'reason':'No lifecycle change required'}
  await _set(db,tid); await db.execute(sql_text("UPDATE pms_events SET status='processed',result=CAST(:r AS jsonb),processed_at=now() WHERE id=:id"),{'r':json.dumps(result),'id':eid}); await db.execute(sql_text("UPDATE pms_integrations SET last_event_at=now(),last_error=NULL,updated_at=now() WHERE id=:id"),{'id':iid}); await db.commit(); return {'duplicate':False,'status':'processed',**result}
 except Exception as exc:
  await db.rollback(); await _set(db,tid); await db.execute(sql_text("UPDATE pms_events SET status='failed',error=:e,processed_at=now() WHERE id=:id"),{'e':str(exc),'id':eid}); await db.execute(sql_text("UPDATE pms_integrations SET last_error=:e,updated_at=now() WHERE id=:id"),{'e':str(exc),'id':iid}); await db.commit(); raise HTTPException(422,f'PMS event failed: {exc}')
