"""Verified Stripe and PayPal webhook reconciliation."""
import json
from decimal import Decimal
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_db
from app.services.stripe_billing import verify_signature,event_json,is_webhook_configured,StripeError
from app.services.paypal_billing import verify_webhook_signature, configured as paypal_configured
from app.services.provider_billing import reconcile
router=APIRouter(tags=['Stripe and PayPal Webhooks'])
@router.post('/webhooks/stripe-checkout')
async def stripe(request:Request,stripe_signature:str|None=Header(None,alias='Stripe-Signature'),db:AsyncSession=Depends(get_db)):
 if not is_webhook_configured():raise HTTPException(503,'Stripe webhook is not configured')
 raw=await request.body()
 if not verify_signature(raw,stripe_signature):raise HTTPException(401,'Invalid Stripe signature')
 try:event=event_json(raw)
 except StripeError as e:raise HTTPException(400,str(e))
 if event['type']!='checkout.session.completed':return {'received':True,'status':'ignored'}
 data=event.get('data',{}).get('object',{})
 if data.get('payment_status')!='paid' or data.get('status')!='complete':return {'received':True,'status':'ignored'}
 reference=data.get('id');amount=Decimal(data.get('amount_total',0))/100;currency=str(data.get('currency','')).upper()
 result=await reconcile(db,'stripe',reference,event['id'],event['type'],amount,currency,event);return {'received':True,**result}
@router.post('/webhooks/paypal-checkout')
async def paypal(request:Request,db:AsyncSession=Depends(get_db)):
 if not paypal_configured(webhooks=True):raise HTTPException(503,'PayPal webhook is not configured')
 event=await request.json();headers={k.lower():v for k,v in request.headers.items()}
 if not await verify_webhook_signature(headers,event):raise HTTPException(401,'Invalid PayPal signature')
 if event.get('event_type')!='PAYMENT.CAPTURE.COMPLETED':return {'received':True,'status':'ignored'}
 resource=event.get('resource',{});supp=resource.get('supplementary_data',{}).get('related_ids',{});reference=supp.get('order_id')
 amount_info=resource.get('amount',{});amount=Decimal(str(amount_info.get('value','0')));currency=str(amount_info.get('currency_code','')).upper()
 if not reference:raise HTTPException(422,'PayPal event omitted order ID')
 result=await reconcile(db,'paypal',reference,event.get('id',''),event['event_type'],amount,currency,event);return {'received':True,**result}
