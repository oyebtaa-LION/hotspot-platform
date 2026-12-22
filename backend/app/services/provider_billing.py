"""Shared reconciliation for already-verified Stripe/PayPal events."""
import json
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import text as sql_text
async def set_tenant(db,tid):await db.execute(sql_text("SELECT set_config('app.current_tenant_id',:t,true)"),{'t':tid})
async def reconcile(db,provider,reference,event_id,event_type,amount,currency,payload):
 checkout=(await db.execute(sql_text("SELECT * FROM resolve_provider_checkout(:p,:r)"),{'p':provider,'r':reference})).mappings().first()
 if not checkout:raise HTTPException(404,'Checkout not found')
 if checkout['amount']!=amount or checkout['currency'].upper()!=currency.upper():raise HTTPException(422,'Payment amount or currency mismatch')
 tid=str(checkout['tenant_id']);await set_tenant(db,tid)
 inserted=(await db.execute(sql_text("INSERT INTO provider_checkout_events(tenant_id,checkout_id,provider,event_id,event_type,payload,verified) VALUES(CAST(:t AS uuid),:c,:p,:e,:type,CAST(:q AS jsonb),true) ON CONFLICT(provider,event_id) DO NOTHING RETURNING id"),{'t':tid,'c':checkout['id'],'p':provider,'e':event_id,'type':event_type,'q':json.dumps(payload)})).first()
 if not inserted:return {'duplicate':True,'status':checkout['status'],'invoice_id':str(checkout['invoice_id']) if checkout['invoice_id'] else None}
 if checkout['status']=='successful':
  stored={'status':'successful','invoice_id':str(checkout['invoice_id']) if checkout['invoice_id'] else None}
  await db.execute(sql_text("UPDATE provider_checkout_events SET processed=true,result=CAST(:r AS jsonb),processed_at=now() WHERE provider=:p AND event_id=:e"),{'r':json.dumps(stored),'p':provider,'e':event_id});await db.commit()
  return {'duplicate':True,**stored}
 existing_invoice=(await db.execute(sql_text("SELECT id FROM invoices WHERE provider=:p AND provider_invoice_id=:r LIMIT 1"),{'p':provider,'r':reference})).scalar_one_or_none()
 if existing_invoice:
  stored={'status':'successful','invoice_id':str(existing_invoice)}
  await db.execute(sql_text("UPDATE provider_checkouts SET status='successful',invoice_id=:i,completed_at=COALESCE(completed_at,now()),updated_at=now() WHERE id=:id"),{'i':existing_invoice,'id':checkout['id']});await db.execute(sql_text("UPDATE provider_checkout_events SET processed=true,result=CAST(:r AS jsonb),processed_at=now() WHERE provider=:p AND event_id=:e"),{'r':json.dumps(stored),'p':provider,'e':event_id});await db.commit()
  return {'duplicate':True,**stored}
 now=datetime.now(timezone.utc);days=365 if checkout['plan_interval']=='year' else 30
 sub=(await db.execute(sql_text("SELECT id,current_period_end FROM tenant_subscriptions WHERE tenant_id=CAST(:t AS uuid) ORDER BY created_at DESC LIMIT 1"),{'t':tid})).mappings().first();end=(sub['current_period_end'] if sub and sub['current_period_end'] and sub['current_period_end']>now else now)+timedelta(days=days)
 if sub:await db.execute(sql_text("UPDATE tenant_subscriptions SET status='active',provider=:p,payment_provider=:p,current_period_start=:n,current_period_end=:e,updated_at=:n WHERE id=:id"),{'p':provider,'n':now,'e':end,'id':sub['id']})
 inv=uuid4();await db.execute(sql_text("INSERT INTO invoices(id,tenant_id,provider,provider_invoice_id,invoice_number,status,currency,amount_due,amount_paid,amount_remaining,paid_at,metadata) VALUES(:id,CAST(:t AS uuid),:p,:ref,:num,'paid',:cur,:amt,:amt,0,:n,CAST(:m AS jsonb))"),{'id':inv,'t':tid,'p':provider,'ref':reference,'num':f'{provider.upper()}-{reference[-12:]}','cur':currency.upper(),'amt':amount,'n':now,'m':json.dumps({'provider_checkout_id':str(checkout['id'])})})
 result={'status':'successful','invoice_id':str(inv),'period_end':end.isoformat()};await db.execute(sql_text("UPDATE provider_checkouts SET status='successful',invoice_id=:i,response_payload=CAST(:q AS jsonb),completed_at=now(),updated_at=now() WHERE id=:id"),{'i':inv,'q':json.dumps(payload),'id':checkout['id']});await db.execute(sql_text("UPDATE provider_checkout_events SET processed=true,result=CAST(:r AS jsonb),processed_at=now() WHERE provider=:p AND event_id=:e"),{'r':json.dumps(result),'p':provider,'e':event_id});await db.commit();return {'duplicate':False,**result}
