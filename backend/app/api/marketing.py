"""Phase 9 consent-first marketing automation APIs."""
import hashlib,secrets,json
from datetime import datetime,timezone
from typing import Optional,Literal
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,HTTPException,Request,Query
from pydantic import BaseModel,EmailStr,Field
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import TenantContext,get_tenant_context
from app.db.session import get_db
from app.tasks.marketing import dispatch_campaign
router=APIRouter(tags=['Marketing'])
class OptIn(BaseModel):
 nasid:str; email:Optional[EmailStr]=None; phone:Optional[str]=None; first_name:Optional[str]=None; email_consent:bool=False; sms_consent:bool=False; tags:list[str]=[]
class CampaignIn(BaseModel):
 name:str=Field(...,min_length=2,max_length=180); channel:Literal['email','sms']; subject:Optional[str]=None; content:str=Field(...,min_length=1); location_id:Optional[UUID]=None; audience:dict={}
class ScheduleIn(BaseModel): scheduled_at:datetime
def tid(c):
 if not c.tenant:raise HTTPException(403,'Tenant context required')
 return str(c.tenant.id)
async def sett(db,t):await db.execute(sql_text("SELECT set_config('app.current_tenant_id',:t,true)"),{'t':t})
@router.post('/portal/marketing/opt-in')
async def optin(b:OptIn,r:Request,db:AsyncSession=Depends(get_db)):
 if not b.email_consent and not b.sms_consent:raise HTTPException(422,'Explicit email or SMS consent is required.')
 nas=(await db.execute(sql_text("SELECT id,tenant_id,location FROM nas WHERE (CAST(id AS text)=:n OR name=:n) AND deleted_at IS NULL"),{'n':b.nasid})).mappings().first()
 if not nas:raise HTTPException(404,'Access point not found')
 if b.email_consent and not b.email:raise HTTPException(422,'Email is required for email consent')
 if b.sms_consent and not b.phone:raise HTTPException(422,'Phone is required for SMS consent')
 t=str(nas['tenant_id']);await sett(db,t); token=secrets.token_urlsafe(32); h=hashlib.sha256(token.encode()).hexdigest(); cid=uuid4()
 row=(await db.execute(sql_text("""INSERT INTO marketing_contacts(id,tenant_id,location_id,email,phone,first_name,email_consent,sms_consent,consent_source,consent_at,consent_ip,consent_evidence,unsubscribe_token_hash,tags) VALUES(:id,CAST(:t AS uuid),CAST(:l AS uuid),:e,:p,:f,:ec,:sc,'portal_explicit',now(),CAST(:ip AS inet),CAST(:ev AS jsonb),:h,CAST(:tags AS jsonb)) ON CONFLICT(tenant_id,email) DO UPDATE SET email_consent=EXCLUDED.email_consent OR marketing_contacts.email_consent,sms_consent=EXCLUDED.sms_consent OR marketing_contacts.sms_consent,consent_at=now(),consent_ip=EXCLUDED.consent_ip,consent_evidence=EXCLUDED.consent_evidence,unsubscribe_token_hash=EXCLUDED.unsubscribe_token_hash,unsubscribed_at=NULL,updated_at=now() RETURNING id,email,email_consent,sms_consent"""),{'id':cid,'t':t,'l':nas['location'] or None,'e':str(b.email) if b.email else None,'p':b.phone,'f':b.first_name,'ec':b.email_consent,'sc':b.sms_consent,'ip':r.client.host if r.client else None,'ev':json.dumps({'affirmative':True,'source':'portal'}),'h':h,'tags':json.dumps(b.tags)})).mappings().one();await db.commit()
 return {**dict(row),'unsubscribe_token':token,'notice':'Save this token to manage consent.'}
@router.post('/portal/marketing/unsubscribe/{token}')
async def unsubscribe(token:str,db:AsyncSession=Depends(get_db)):
 h=hashlib.sha256(token.encode()).hexdigest(); row=(await db.execute(sql_text("UPDATE marketing_contacts SET email_consent=false,sms_consent=false,unsubscribed_at=now(),updated_at=now() WHERE unsubscribe_token_hash=:h RETURNING id,tenant_id"),{'h':h})).mappings().first()
 if not row:raise HTTPException(404,'Unsubscribe token not found'); await db.commit()
 await db.commit();return {'status':'unsubscribed'}
@router.post('/tenant/marketing/campaigns')
async def create(b:CampaignIn,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t); cid=uuid4(); row=(await db.execute(sql_text("INSERT INTO campaigns(id,tenant_id,location_id,name,channel,subject,content,audience,created_by) VALUES(:id,CAST(:t AS uuid),:l,:n,:ch,:s,:content,CAST(:a AS jsonb),CAST(:u AS uuid)) RETURNING *"),{'id':cid,'t':t,'l':b.location_id,'n':b.name,'ch':b.channel,'s':b.subject,'content':b.content,'a':json.dumps(b.audience),'u':None})).mappings().one();await db.commit();return dict(row)
@router.get('/tenant/marketing/campaigns')
async def listing(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t);return [dict(x) for x in (await db.execute(sql_text("SELECT * FROM campaigns WHERE tenant_id=CAST(:t AS uuid) ORDER BY created_at DESC"),{'t':t})).mappings().all()]
@router.post('/tenant/marketing/campaigns/{cid}/schedule')
async def schedule(cid:UUID,b:ScheduleIn,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t); camp=(await db.execute(sql_text("SELECT * FROM campaigns WHERE id=:id AND tenant_id=CAST(:t AS uuid) AND status='draft' FOR UPDATE"),{'id':cid,'t':t})).mappings().first()
 if not camp:raise HTTPException(409,'Draft campaign not found')
 consent='email_consent' if camp['channel']=='email' else 'sms_consent'; dest='email' if camp['channel']=='email' else 'phone'
 await db.execute(sql_text(f"INSERT INTO campaign_recipients(tenant_id,campaign_id,contact_id,destination) SELECT tenant_id,:c,id,{dest} FROM marketing_contacts WHERE tenant_id=CAST(:t AS uuid) AND {consent}=true AND unsubscribed_at IS NULL AND {dest} IS NOT NULL ON CONFLICT DO NOTHING"),{'c':cid,'t':t})
 count=(await db.execute(sql_text("SELECT count(*) FROM campaign_recipients WHERE campaign_id=:c"),{'c':cid})).scalar_one();await db.execute(sql_text("UPDATE campaigns SET status='scheduled',scheduled_at=:s,updated_at=now() WHERE id=:c"),{'s':b.scheduled_at,'c':cid});await db.commit()
 if b.scheduled_at<=datetime.now(timezone.utc):dispatch_campaign.delay(str(cid))
 return {'status':'scheduled','recipients':count,'scheduled_at':b.scheduled_at}
@router.get('/tenant/marketing/campaigns/{cid}/report')
async def report(cid:UUID,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t); camp=(await db.execute(sql_text("SELECT * FROM campaigns WHERE id=:c AND tenant_id=CAST(:t AS uuid)"),{'c':cid,'t':t})).mappings().first()
 if not camp:raise HTTPException(404,'Campaign not found')
 rows=(await db.execute(sql_text("SELECT status,count(*) count FROM campaign_recipients WHERE campaign_id=:c GROUP BY status"),{'c':cid})).mappings().all();return {'campaign':dict(camp),'counts':{x['status']:x['count'] for x in rows},'verified_at':datetime.now(timezone.utc)}
@router.post('/tenant/marketing/campaigns/{cid}/cancel')
async def cancel(cid:UUID,c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t);r=await db.execute(sql_text("UPDATE campaigns SET status='cancelled',updated_at=now() WHERE id=:c AND tenant_id=CAST(:t AS uuid) AND status IN('draft','scheduled') RETURNING id"),{'c':cid,'t':t});
 if not r.first():raise HTTPException(409,'Campaign cannot be cancelled')
 await db.commit();return {'status':'cancelled'}
@router.get('/tenant/marketing/contacts')
async def contacts(c:TenantContext=Depends(get_tenant_context),db:AsyncSession=Depends(get_db)):
 t=tid(c);await sett(db,t);return [dict(x) for x in (await db.execute(sql_text("SELECT id,location_id,email,phone,first_name,email_consent,sms_consent,consent_source,consent_at,unsubscribed_at,tags,created_at FROM marketing_contacts WHERE tenant_id=CAST(:t AS uuid) ORDER BY created_at DESC"),{'t':t})).mappings().all()]
