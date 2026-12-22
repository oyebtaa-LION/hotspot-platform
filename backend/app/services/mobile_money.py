"""Provider adapters for African mobile-money collections."""
from __future__ import annotations
import base64
from datetime import datetime,timezone
import httpx
from app.core.config import settings
class ProviderNotConfigured(RuntimeError):pass
class MobileMoneyError(RuntimeError):pass
SUPPORTED={'mpesa':{'KES'},'mtn_momo':{'UGX','GHS','XAF','XOF','RWF','ZMW','EUR'},'airtel_money':{'UGX','KES','TZS','RWF','ZMW','MWK','NGN','XAF'}}
def validate(provider,currency):
 if provider not in SUPPORTED:raise MobileMoneyError('Unsupported provider')
 if currency.upper() not in SUPPORTED[provider]:raise MobileMoneyError(f'{provider} does not support {currency}')
def configured(provider):
 if provider=='mpesa':return all([settings.MPESA_CONSUMER_KEY,settings.MPESA_CONSUMER_SECRET,settings.MPESA_SHORTCODE,settings.MPESA_PASSKEY])
 if provider=='mtn_momo':return all([settings.MTN_MOMO_API_KEY,settings.MTN_MOMO_SUBSCRIPTION_KEY,settings.MTN_MOMO_API_USER])
 return all([settings.AIRTEL_CLIENT_ID,settings.AIRTEL_CLIENT_SECRET])
async def initiate(provider,reference,phone,amount,currency,callback_url):
 validate(provider,currency)
 if not configured(provider):raise ProviderNotConfigured(f'{provider} credentials are not configured')
 async with httpx.AsyncClient(timeout=25) as client:
  if provider=='mpesa':
   auth=base64.b64encode(f'{settings.MPESA_CONSUMER_KEY}:{settings.MPESA_CONSUMER_SECRET}'.encode()).decode(); token=(await client.get(f'{settings.MPESA_BASE_URL}/oauth/v1/generate?grant_type=client_credentials',headers={'Authorization':f'Basic {auth}'})).json()['access_token'];ts=datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S');password=base64.b64encode(f'{settings.MPESA_SHORTCODE}{settings.MPESA_PASSKEY}{ts}'.encode()).decode();payload={'BusinessShortCode':settings.MPESA_SHORTCODE,'Password':password,'Timestamp':ts,'TransactionType':'CustomerPayBillOnline','Amount':int(amount),'PartyA':phone,'PartyB':settings.MPESA_SHORTCODE,'PhoneNumber':phone,'CallBackURL':callback_url,'AccountReference':reference,'TransactionDesc':'Hotspot subscription'};r=await client.post(f'{settings.MPESA_BASE_URL}/mpesa/stkpush/v1/processrequest',json=payload,headers={'Authorization':f'Bearer {token}'})
  elif provider=='mtn_momo':
   token=(await client.post(f'{settings.MTN_MOMO_BASE_URL}/collection/token/',auth=(settings.MTN_MOMO_API_USER,settings.MTN_MOMO_API_KEY),headers={'Ocp-Apim-Subscription-Key':settings.MTN_MOMO_SUBSCRIPTION_KEY})).json()['access_token'];payload={'amount':str(amount),'currency':currency,'externalId':reference,'payer':{'partyIdType':'MSISDN','partyId':phone},'payerMessage':'Hotspot subscription','payeeNote':'Hotspot subscription'};r=await client.post(f'{settings.MTN_MOMO_BASE_URL}/collection/v1_0/requesttopay',json=payload,headers={'Authorization':f'Bearer {token}','X-Reference-Id':reference,'X-Target-Environment':'sandbox','Ocp-Apim-Subscription-Key':settings.MTN_MOMO_SUBSCRIPTION_KEY})
  else:
   token=(await client.post(f'{settings.AIRTEL_BASE_URL}/auth/oauth2/token',json={'client_id':settings.AIRTEL_CLIENT_ID,'client_secret':settings.AIRTEL_CLIENT_SECRET,'grant_type':'client_credentials'})).json()['access_token'];payload={'reference':reference,'subscriber':{'country':currency,'currency':currency,'msisdn':phone},'transaction':{'amount':float(amount),'country':currency,'currency':currency,'id':reference}};r=await client.post(f'{settings.AIRTEL_BASE_URL}/merchant/v1/payments/',json=payload,headers={'Authorization':f'Bearer {token}','X-Country':currency,'X-Currency':currency})
  if r.status_code>=300:raise MobileMoneyError(f'Provider HTTP {r.status_code}: {r.text[:300]}')
  return {'http_status':r.status_code,'body':r.json() if r.content else {}}
