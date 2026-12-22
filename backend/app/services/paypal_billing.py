"""PayPal Orders v2 HTTP adapter. No response is treated as paid unless PayPal says COMPLETED."""
from __future__ import annotations
from decimal import Decimal
from typing import Mapping
import httpx
from app.core.config import settings

class PayPalError(RuntimeError): pass
class PayPalConfigurationError(PayPalError): pass
class PayPalProtocolError(PayPalError): pass

_REQUIRED_HEADERS = ("paypal-transmission-id", "paypal-transmission-time", "paypal-transmission-sig", "paypal-cert-url", "paypal-auth-algo")

def configured(webhooks: bool = False) -> bool:
    values = [settings.PAYPAL_CLIENT_ID, settings.PAYPAL_CLIENT_SECRET]
    if webhooks: values.append(settings.PAYPAL_WEBHOOK_ID)
    return all(values)

def _require(webhooks: bool = False) -> None:
    if not configured(webhooks): raise PayPalConfigurationError("PayPal credentials are not configured" + (" (including webhook ID)" if webhooks else ""))

async def _token(client) -> str:
    _require()
    response = await client.post(f"{settings.PAYPAL_BASE_URL.rstrip('/')}/v1/oauth2/token", auth=(settings.PAYPAL_CLIENT_ID, settings.PAYPAL_CLIENT_SECRET), data={"grant_type":"client_credentials"}, headers={"Accept":"application/json"})
    if response.status_code >= 300: raise PayPalProtocolError(f"PayPal OAuth HTTP {response.status_code}: {response.text[:300]}")
    token = response.json().get("access_token")
    if not token: raise PayPalProtocolError("PayPal OAuth response omitted access_token")
    return token

async def create_order(amount: Decimal, currency: str, tenant_id: str, idempotency_key: str, return_url: str | None = None, cancel_url: str | None = None) -> dict:
    _require(); currency = currency.upper(); value = f"{amount:.2f}"
    payload = {"intent":"CAPTURE", "purchase_units":[{"reference_id":tenant_id, "custom_id":tenant_id, "amount":{"currency_code":currency,"value":value}}]}
    if return_url and cancel_url: payload["application_context"]={"return_url":return_url,"cancel_url":cancel_url,"user_action":"PAY_NOW"}
    async with httpx.AsyncClient(timeout=30) as client:
        token=await _token(client); response=await client.post(f"{settings.PAYPAL_BASE_URL.rstrip('/')}/v2/checkout/orders", json=payload, headers={"Authorization":f"Bearer {token}","Content-Type":"application/json","PayPal-Request-Id":idempotency_key})
    if response.status_code not in (200,201): raise PayPalProtocolError(f"PayPal create order HTTP {response.status_code}: {response.text[:500]}")
    body=response.json(); approval=next((x.get("href") for x in body.get("links",[]) if x.get("rel")=="approve"),None)
    if not body.get("id") or not approval: raise PayPalProtocolError("PayPal order response omitted id or approval link")
    return {**body,"approval_url":approval}

async def capture_order(order_id: str, idempotency_key: str) -> dict:
    _require()
    async with httpx.AsyncClient(timeout=30) as client:
        token=await _token(client); response=await client.post(f"{settings.PAYPAL_BASE_URL.rstrip('/')}/v2/checkout/orders/{order_id}/capture", json={}, headers={"Authorization":f"Bearer {token}","Content-Type":"application/json","PayPal-Request-Id":idempotency_key})
    if response.status_code not in (200,201): raise PayPalProtocolError(f"PayPal capture HTTP {response.status_code}: {response.text[:500]}")
    body=response.json()
    if body.get("status") != "COMPLETED": raise PayPalProtocolError(f"PayPal order is not completed: {body.get('status','unknown')}")
    return body

def completed_capture(body: dict) -> dict | None:
    for unit in body.get("purchase_units",[]):
        for capture in unit.get("payments",{}).get("captures",[]):
            if capture.get("status")=="COMPLETED": return capture
    return None

async def verify_webhook_signature(headers: Mapping[str,str], event: dict) -> bool:
    _require(webhooks=True); normalized={k.lower():v for k,v in headers.items()}
    if any(not normalized.get(k) for k in _REQUIRED_HEADERS): return False
    payload={"transmission_id":normalized["paypal-transmission-id"],"transmission_time":normalized["paypal-transmission-time"],"cert_url":normalized["paypal-cert-url"],"auth_algo":normalized["paypal-auth-algo"],"transmission_sig":normalized["paypal-transmission-sig"],"webhook_id":settings.PAYPAL_WEBHOOK_ID,"webhook_event":event}
    async with httpx.AsyncClient(timeout=30) as client:
        token=await _token(client); response=await client.post(f"{settings.PAYPAL_BASE_URL.rstrip('/')}/v1/notifications/verify-webhook-signature",json=payload,headers={"Authorization":f"Bearer {token}","Content-Type":"application/json"})
    if response.status_code >= 300: raise PayPalProtocolError(f"PayPal webhook verification HTTP {response.status_code}: {response.text[:300]}")
    return response.json().get("verification_status")=="SUCCESS"
