"""Unified tenant Stripe/PayPal checkout and history APIs."""
import json
from decimal import Decimal,ROUND_HALF_UP
from typing import Literal, Optional
from uuid import uuid4
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import TenantContext,get_tenant_context
from app.core.config import settings
from app.db.session import get_db
from app.services.stripe_billing import create_checkout_session,is_checkout_configured,StripeError
from app.services.paypal_billing import create_order, configured as paypal_configured, PayPalError
router=APIRouter(tags=['Stripe and PayPal Billing'])
class Checkout(BaseModel):
 provider:Literal['stripe','paypal'];amount:Decimal=Field(...,gt=0,decimal_places=2);currency:str=Field('USD',min_length=3,max_length=3);plan_interval:Literal['month','year']='month';idempotency_key:str=Field(...,min_length=8,max_length=120);tenant_id:Optional[str]=None
def tid(c, b=None):
 if c.tenant:return str(c.tenant.id)
 if b is not None and getattr(b,'tenant_id',None):return str(b.tenant_id)
 raise HTTPException(403,'Tenant context required')
async def sett(db,t):await db.execute(sql_text("SELECT set_config('app.current_tenant_id',:t,true)"),{'t':t})
@router.get('/tenant/billing/providers')
async def providers():return {'stripe':{'checkout_configured':is_checkout_configured(),'webhook_configured':bool(settings.STRIPE_BILLING_ENABLED and settings.STRIPE_WEBHOOK_SECRET)},'paypal':{'checkout_configured':paypal_configured(),'webhook_configured':paypal_configured(webhooks=True)}}
@router.post('/tenant/billing/provider-checkout')
async def checkout(b:Checkout,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db),token_data=None):
 if b.provider=='stripe' and not is_checkout_configured():raise HTTPException(503,'Stripe Checkout is not configured')
 if b.provider=='paypal' and not paypal_configured():raise HTTPException(503,'PayPal Checkout is not configured')
 t=tid(c,b);await sett(db,t);existing=(await db.execute(sql_text("SELECT id,provider,reference,status,checkout_url FROM provider_checkouts WHERE tenant_id=CAST(:t AS uuid) AND idempotency_key=:k"),{'t':t,'k':b.idempotency_key})).mappings().first()
 if existing:return {'duplicate':True,**dict(existing)}
 cid=uuid4();local_ref=f'CHK-{uuid4().hex[:20].upper()}';await db.execute(sql_text("INSERT INTO provider_checkouts(id,tenant_id,provider,reference,idempotency_key,amount,currency,plan_interval,request_payload) VALUES(:id,CAST(:t AS uuid),:p,:r,:k,:a,:c,:i,CAST(:q AS jsonb))"),{'id':cid,'t':t,'p':b.provider,'r':local_ref,'k':b.idempotency_key,'a':b.amount,'c':b.currency.upper(),'i':b.plan_interval,'q':b.model_dump_json()});await db.commit()
 try:
  if b.provider=='stripe':
   minor=int((b.amount*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP));response=await create_checkout_session(amount_minor=minor,currency=b.currency,success_url=settings.STRIPE_SUCCESS_URL,cancel_url=settings.STRIPE_CANCEL_URL,metadata={'tenant_id':t,'checkout_id':str(cid),'local_reference':local_ref,'interval':b.plan_interval},idempotency_key=f'stripe:{t}:{b.idempotency_key}');reference=response['id'];url=response['url']
  else:
   response=await create_order(amount=b.amount,currency=b.currency,tenant_id=t,idempotency_key=f'paypal:{t}:{b.idempotency_key}',return_url=settings.PAYPAL_RETURN_URL,cancel_url=settings.PAYPAL_CANCEL_URL);reference=response['id'];url=response['approval_url']
 except (StripeError,PayPalError) as e:
  await sett(db,t);await db.execute(sql_text("UPDATE provider_checkouts SET status='failed',failure_reason=:e,updated_at=now() WHERE id=:id"),{'e':str(e),'id':cid});await db.commit();raise HTTPException(502,str(e))
 await sett(db,t);await db.execute(sql_text("UPDATE provider_checkouts SET reference=:r,status='submitted',checkout_url=:u,response_payload=CAST(:q AS jsonb),submitted_at=now(),updated_at=now() WHERE id=:id"),{'r':reference,'u':url,'q':json.dumps(response),'id':cid});await db.commit();return {'duplicate':False,'checkout_id':cid,'provider_reference':reference,'checkout_url':url,'status':'submitted'}
@router.get('/tenant/billing/provider-checkouts')
async def history(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t);return [dict(x) for x in (await db.execute(sql_text("SELECT id,provider,reference,amount,currency,plan_interval,status,checkout_url,invoice_id,failure_reason,submitted_at,completed_at,created_at FROM provider_checkouts WHERE tenant_id=CAST(:t AS uuid) ORDER BY created_at DESC"),{'t':t})).mappings().all()]
