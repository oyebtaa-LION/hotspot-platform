"""Set-based device profile enrichment from live RADIUS accounting."""
from sqlalchemy import text as sql_text

async def set_tenant(db,tenant_id):
    await db.execute(sql_text("SELECT set_config('app.current_tenant_id',:tid,true)"),{"tid":str(tenant_id)})

async def enrich_tenant(db,tenant_id):
    tenant_id=str(tenant_id);await set_tenant(db,tenant_id)
    result=await db.execute(sql_text("""
    INSERT INTO device_profiles(
      tenant_id,device_mac,first_seen_at,last_seen_at,last_username,last_nas_ip,last_location_id,
      usernames,location_ids,total_sessions,total_seconds,total_upload_bytes,total_download_bytes,is_currently_active,enriched_at)
    SELECT CAST(:tid AS uuid),a.callingstationid,min(a.acctstarttime),
      max(COALESCE(a.acctupdatetime,a.acctstoptime,a.acctstarttime)),
      (array_agg(a.username ORDER BY COALESCE(a.acctupdatetime,a.acctstoptime,a.acctstarttime) DESC))[1],
      (array_agg(a.nasipaddress ORDER BY COALESCE(a.acctupdatetime,a.acctstoptime,a.acctstarttime) DESC))[1],
      (array_agg(l.id ORDER BY COALESCE(a.acctupdatetime,a.acctstoptime,a.acctstarttime) DESC) FILTER(WHERE l.id IS NOT NULL))[1],
      to_jsonb(array_agg(DISTINCT a.username)),
      to_jsonb(COALESCE(array_agg(DISTINCT CAST(l.id AS text)) FILTER(WHERE l.id IS NOT NULL),ARRAY[]::text[])),
      count(*),COALESCE(sum(a.acctsessiontime),0),COALESCE(sum(a.acctinputoctets),0),COALESCE(sum(a.acctoutputoctets),0),
      bool_or(a.acctstoptime IS NULL),now()
    FROM radacct a
    LEFT JOIN nas n ON n.tenant_id=a.tenant_id AND CAST(n.ip_address AS text)=a.nasipaddress
    LEFT JOIN locations l ON l.tenant_id=a.tenant_id AND CAST(l.id AS text)=n.location
    WHERE a.tenant_id=CAST(:tid AS uuid) AND a.callingstationid IS NOT NULL AND a.callingstationid<>''
    GROUP BY a.callingstationid
    ON CONFLICT(tenant_id,device_mac) DO UPDATE SET
      first_seen_at=EXCLUDED.first_seen_at,last_seen_at=EXCLUDED.last_seen_at,last_username=EXCLUDED.last_username,
      last_nas_ip=EXCLUDED.last_nas_ip,last_location_id=EXCLUDED.last_location_id,usernames=EXCLUDED.usernames,
      location_ids=EXCLUDED.location_ids,total_sessions=EXCLUDED.total_sessions,total_seconds=EXCLUDED.total_seconds,
      total_upload_bytes=EXCLUDED.total_upload_bytes,total_download_bytes=EXCLUDED.total_download_bytes,
      is_currently_active=EXCLUDED.is_currently_active,enriched_at=now(),updated_at=now()
    RETURNING id
    """),{"tid":tenant_id})
    count=len(result.fetchall());await db.commit();return {"profiles_upserted":count}

async def enrich_all(db):
    ids=(await db.execute(sql_text("SELECT DISTINCT tenant_id FROM radacct"))).scalars().all();total=0
    for tenant_id in ids:
        total+=(await enrich_tenant(db,tenant_id))["profiles_upserted"]
    return {"tenants":len(ids),"profiles_upserted":total}
