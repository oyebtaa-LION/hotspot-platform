"""Platform administrator profile and restricted sub-admin management."""
from typing import Optional
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import TokenData, get_current_user
from app.core.security import get_password_hash, verify_password
from app.db.session import get_db

router=APIRouter(prefix="/superadmin",tags=["Platform Administrators"])
ALLOWED_MODULE_PERMISSIONS={"dashboard","tenants","plans","subscriptions","audit_logs","admin_management"}

def normalize_permissions(values):
 out=[]
 for value in values or []:
  if value not in ALLOWED_MODULE_PERMISSIONS: raise ValueError(f"Unknown module permission: {value}")
  if value not in out: out.append(value)
 return out

def require_platform(token:TokenData):
 if token.role not in ("superadmin","platform_admin"): raise HTTPException(403,"Platform administrator access required")
 return token

def require_superadmin(token:TokenData):
 if token.role!="superadmin": raise HTTPException(403,"Only a superadmin can manage sub-admins")
 return token

def require_module_permission(permission:str):
 async def check(token_data:TokenData=Depends(get_current_user)):
  require_platform(token_data)
  if token_data.role!="superadmin" and permission not in token_data.permissions: raise HTTPException(403,f"Permission denied: {permission}")
  return token_data
 return check

class ProfileUpdate(BaseModel):
 email:Optional[EmailStr]=None;full_name:Optional[str]=Field(None,min_length=1,max_length=255)
class PasswordChange(BaseModel):
 current_password:str=Field(min_length=1);new_password:str=Field(min_length=10,max_length=255)
class AdminCreate(BaseModel):
 email:EmailStr;full_name:str=Field(min_length=1,max_length=255);password:str=Field(min_length=10,max_length=255);permissions:list[str]=[];is_active:bool=True
 @field_validator("permissions")
 @classmethod
 def valid_permissions(cls,v):return normalize_permissions(v)
class AdminUpdate(BaseModel):
 email:Optional[EmailStr]=None;full_name:Optional[str]=Field(None,min_length=1,max_length=255);password:Optional[str]=Field(None,min_length=10,max_length=255);permissions:Optional[list[str]]=None;is_active:Optional[bool]=None
 @field_validator("permissions")
 @classmethod
 def valid_permissions(cls,v):return None if v is None else normalize_permissions(v)

def rowdict(row):return dict(row) if row else None
async def fetch_admin(db,uid):
 r=await db.execute(sql_text("SELECT id,email::text email,full_name,LOWER(role::text) role,permissions,is_active,is_verified,last_login_at,created_at,updated_at FROM admin_users WHERE id=CAST(:id AS uuid)"),{"id":str(uid)})
 return rowdict(r.mappings().first())

@router.get("/profile")
async def get_profile(token_data:TokenData=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
 require_platform(token_data);row=await fetch_admin(db,token_data.sub)
 if not row:raise HTTPException(404,"Administrator not found")
 return row
@router.patch("/profile")
async def update_profile(data:ProfileUpdate,token_data:TokenData=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
 require_platform(token_data);sets=[];params={"id":token_data.sub}
 if data.email is not None:sets.append("email=:email");params["email"]=str(data.email)
 if data.full_name is not None:sets.append("full_name=:full_name");params["full_name"]=data.full_name
 if not sets:return await get_profile(token_data,db)
 try:
  await db.execute(sql_text(f"UPDATE admin_users SET {','.join(sets)},updated_at=now() WHERE id=CAST(:id AS uuid)"),params);await db.commit()
 except Exception as e:
  await db.rollback()
  if "unique" in str(e).lower():raise HTTPException(409,"Email address is already in use")
  raise
 return await fetch_admin(db,token_data.sub)
@router.post("/profile/password")
async def change_password(data:PasswordChange,token_data:TokenData=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
 require_platform(token_data);r=await db.execute(sql_text("SELECT password_hash FROM admin_users WHERE id=CAST(:id AS uuid)"),{"id":token_data.sub});row=r.mappings().first()
 if not row or not verify_password(data.current_password,row["password_hash"]):raise HTTPException(400,"Current password is incorrect")
 await db.execute(sql_text("UPDATE admin_users SET password_hash=:h,updated_at=now() WHERE id=CAST(:id AS uuid)"),{"h":get_password_hash(data.new_password),"id":token_data.sub});await db.commit();return {"message":"Password changed successfully"}
@router.get("/admins")
async def list_admins(token_data:TokenData=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
 require_superadmin(token_data);r=await db.execute(sql_text("SELECT id,email::text email,full_name,LOWER(role::text) role,permissions,is_active,is_verified,last_login_at,created_at,updated_at FROM admin_users WHERE role='PLATFORM_ADMIN' ORDER BY created_at DESC"));return [dict(x) for x in r.mappings().all()]
@router.post("/admins",status_code=201)
async def create_admin(data:AdminCreate,token_data:TokenData=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
 require_superadmin(token_data);existing=await db.execute(sql_text("SELECT id FROM admin_users WHERE email=:email"),{"email":str(data.email)})
 if existing.mappings().first():raise HTTPException(409,"Email address is already in use")
 uid=uuid4();params={"id":str(uid),"email":str(data.email),"full_name":data.full_name,"hash":get_password_hash(data.password),"permissions":normalize_permissions(data.permissions),"active":data.is_active,"role":"platform_admin","tenant_id":None}
 await db.execute(sql_text("INSERT INTO admin_users(id,email,password_hash,full_name,role,tenant_id,permissions,is_active,is_verified,created_at,updated_at) VALUES(CAST(:id AS uuid),:email,:hash,:full_name,'PLATFORM_ADMIN',CAST(:tenant_id AS uuid),CAST(:permissions AS jsonb),:active,true,now(),now())"),{**params,"permissions":__import__('json').dumps(params['permissions'])});await db.commit();return await fetch_admin(db,uid)
@router.patch("/admins/{admin_id}")
async def update_admin(admin_id:UUID,data:AdminUpdate,token_data:TokenData=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
 require_superadmin(token_data)
 if str(admin_id)==token_data.sub and data.is_active is False:raise HTTPException(400,"You cannot disable your own account")
 current=await fetch_admin(db,admin_id)
 if not current or current["role"]!="platform_admin":raise HTTPException(404,"Sub-admin not found")
 sets=[];params={"id":str(admin_id)}
 for field in ("email","full_name","is_active"):
  value=getattr(data,field)
  if value is not None:sets.append(f"{field}=:{field}");params[field]=str(value) if field=="email" else value
 if data.permissions is not None:sets.append("permissions=CAST(:permissions AS jsonb)");params["permissions"]=__import__('json').dumps(normalize_permissions(data.permissions))
 if data.password:sets.append("password_hash=:password_hash");params["password_hash"]=get_password_hash(data.password)
 if sets:
  try:await db.execute(sql_text(f"UPDATE admin_users SET {','.join(sets)},updated_at=now() WHERE id=CAST(:id AS uuid) AND role='PLATFORM_ADMIN'"),params);await db.commit()
  except Exception as e:
   await db.rollback()
   if "unique" in str(e).lower():raise HTTPException(409,"Email address is already in use")
   raise
 return await fetch_admin(db,admin_id)
@router.delete("/admins/{admin_id}")
async def delete_admin(admin_id:UUID,token_data:TokenData=Depends(get_current_user),db:AsyncSession=Depends(get_db)):
 require_superadmin(token_data)
 if str(admin_id)==token_data.sub:raise HTTPException(400,"You cannot delete your own account")
 r=await db.execute(sql_text("DELETE FROM admin_users WHERE id=CAST(:id AS uuid) AND role='PLATFORM_ADMIN' RETURNING id"),{"id":str(admin_id)})
 if not r.mappings().first():raise HTTPException(404,"Sub-admin not found")
 await db.commit();return {"message":"Sub-admin deleted"}
