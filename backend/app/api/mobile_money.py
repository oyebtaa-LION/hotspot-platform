"""Phase 10 African mobile-money collection APIs."""
import hashlib,hmac,json,secrets
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from typing import Literal,Optional
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,Header,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import TenantContext,get_tenant_context
from app.core.config import settings
from app.db.session import get_db
from app.services.mobile_money import initiate,validate,configured,ProviderNotConfigured,MobileMoneyError
router=APIRouter(tags=['Mobile Money'])
class Start(BaseModel):
 provider:Literal['mpesa','mtn_momo','airtel_money'];phone:str=Field(...,min_length=8,max_length=32);amount:Decimal=Field(...,gt=0);currency:str=Field(...,min_length=3,max_length=3);plan_interval:Literal['month','year']='month';idempotency_key:str=Field(...,min_length=8,max_length=120)
class Callback(BaseModel):
 event_id:str;status:Literal['successful','failed','cancelled'];provider_reference:Optional[str]=None;provider_status:Optional[str]=None;amount:Decimal;currency:str;failure_reason:Optional[str]=None;metadata:dict={}
def tid(c):
 if not c.tenant:raise HTTPException(403,'Tenant context required')
 return str(c.tenant.id)
async def sett(db,t):await db.execute(sql_text("SELECT set_config('app.current_tenant_id',:t,true)"),{'t':t})
@router.get('/tenant/billing/mobile-money/providers')
async def providers():
 return {'providers':[{'id':p,'configured':configured(p),'currencies':sorted(c)} for p,c in __import__('app.services.mobile_money',fromlist=['SUPPORTED']).SUPPORTED.items()]}
@router.post('/tenant/billing/mobile-money/initialize')
async def initialize(b:Start,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);cur=b.currency.upper()
 try:validate(b.provider,cur)
 except MobileMoneyError as e:raise HTTPException(422,str(e))
 if not configured(b.provider):raise HTTPException(503,f'{b.provider} is not configured')
 await sett(db,t);existing=(await db.execute(sql_text("SELECT * FROM mobile_money_transactions WHERE tenant_id=CAST(:t AS uuid) AND idempotency_key=:k"),{'t':t,'k':b.idempotency_key})).mappings().first()
 if existing:return {'duplicate':True,**dict(existing)}
 ref=f'MM-{uuid4().hex[:20].upper()}';token=secrets.token_urlsafe(32);txid=uuid4();callback=f"{settings.MOBILE_MONEY_CALLBACK_BASE_URL or ''}/mobile-money/callback/{b.provider}/{ref}"
 await db.execute(sql_text("INSERT INTO mobile_money_transactions(id,tenant_id,provider,reference,idempotency_key,phone,amount,currency,plan_interval,callback_token_hash,request_payload) VALUES(:id,CAST(:t AS uuid),:p,:r,:k,:phone,:a,:c,:i,:h,CAST(:q AS jsonb))"),{'id':txid,'t':t,'p':b.provider,'r':ref,'k':b.idempotency_key,'phone':b.phone,'a':b.amount,'c':cur,'i':b.plan_interval,'h':hashlib.sha256(token.encode()).hexdigest(),'q':b.model_dump_json()});await db.commit()
 try:resp=await initiate(b.provider,ref,b.phone,b.amount,cur,callback)
 except (ProviderNotConfigured,MobileMoneyError) as e:
  await sett(db,t);await db.execute(sql_text("UPDATE mobile_money_transactions SET status='failed',failure_reason=:e,updated_at=now() WHERE id=:id"),{'e':str(e),'id':txid});await db.commit();raise HTTPException(502,str(e))
 await sett(db,t);await db.execute(sql_text("UPDATE mobile_money_transactions SET status='submitted',response_payload=CAST(:r AS jsonb),submitted_at=now(),updated_at=now() WHERE id=:id"),{'r':json.dumps(resp),'id':txid});await db.commit();return {'transaction_id':txid,'reference':ref,'status':'submitted','callback_token':token}
@router.get('/tenant/billing/mobile-money/transactions')
async def transactions(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t);return [dict(x) for x in (await db.execute(sql_text("SELECT id,provider,reference,phone,amount,currency,plan_interval,status,provider_reference,provider_status,failure_reason,submitted_at,completed_at,created_at FROM mobile_money_transactions WHERE tenant_id=CAST(:t AS uuid) ORDER BY created_at DESC"),{'t':t})).mappings().all()]
@router.post('/mobile-money/callback/{provider}/{reference}')
async def callback(provider:str,reference:str,b:Callback,x_callback_token:Optional[str]=Header(None),db:AsyncSession=Depends(get_db)):
 tx=(await db.execute(sql_text("SELECT * FROM resolve_mobile_money_callback(:p,:r)"),{'p':provider,'r':reference})).mappings().first()
 if not tx or not x_callback_token or not hmac.compare_digest(hashlib.sha256(x_callback_token.encode()).hexdigest(),tx['callback_token_hash']):raise HTTPException(401,'Invalid callback token')
 if b.amount!=tx['amount'] or b.currency.upper()!=tx['currency']:raise HTTPException(422,'Callback amount or currency mismatch')
 t=str(tx['tenant_id']);await sett(db,t);inserted=(await db.execute(sql_text("INSERT INTO mobile_money_events(tenant_id,transaction_id,provider,event_id,event_type,payload) VALUES(CAST(:t AS uuid),:x,:p,:e,'payment_result',CAST(:q AS jsonb)) ON CONFLICT(provider,event_id) DO NOTHING RETURNING id"),{'t':t,'x':tx['id'],'p':provider,'e':b.event_id,'q':b.model_dump_json()})).first()
 if not inserted:return {'duplicate':True,'status':tx['status']}
 if tx['status']=='successful':return {'duplicate':True,'status':'successful'}
 await db.execute(sql_text("UPDATE mobile_money_transactions SET status=:s,provider_reference=:pr,provider_status=:ps,failure_reason=:f,response_payload=CAST(:q AS jsonb),completed_at=now(),updated_at=now() WHERE id=:id"),{'s':b.status,'pr':b.provider_reference,'ps':b.provider_status,'f':b.failure_reason,'q':b.model_dump_json(),'id':tx['id']})
 result={'status':b.status}
 if b.status=='successful':
  now=datetime.now(timezone.utc);days=365 if tx['plan_interval']=='year' else 30;sub=(await db.execute(sql_text("SELECT id,current_period_end FROM tenant_subscriptions WHERE tenant_id=CAST(:t AS uuid) ORDER BY created_at DESC LIMIT 1"),{'t':t})).mappings().first();end=(sub['current_period_end'] if sub and sub['current_period_end'] and sub['current_period_end']>now else now)+timedelta(days=days)
  if sub:await db.execute(sql_text("UPDATE tenant_subscriptions SET status='active',payment_provider=:p,provider=:p,current_period_start=:n,current_period_end=:e,updated_at=:n WHERE id=:id"),{'p':provider,'n':now,'e':end,'id':sub['id']})
  inv=uuid4();await db.execute(sql_text("INSERT INTO invoices(id,tenant_id,provider,provider_invoice_id,invoice_number,status,currency,amount_due,amount_paid,amount_remaining,paid_at,metadata) VALUES(:id,CAST(:t AS uuid),:p,:ref,:num,'paid',:c,:a,:a,0,:n,CAST(:m AS jsonb))"),{'id':inv,'t':t,'p':provider,'ref':reference,'num':f'MM-{reference[-12:]}','c':tx['currency'],'a':tx['amount'],'n':now,'m':json.dumps({'mobile_money_transaction_id':str(tx['id'])})});result.update({'invoice_id':str(inv),'period_end':end.isoformat()})
 await db.execute(sql_text("UPDATE mobile_money_events SET processed=true,result=CAST(:r AS jsonb),processed_at=now() WHERE provider=:p AND event_id=:e"),{'r':json.dumps(result),'p':provider,'e':b.event_id});await db.commit();return {'duplicate':False,**result}
