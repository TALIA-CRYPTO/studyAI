"""Private-account registration, login and revocable sessions."""
import re
import os
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.database import get_db
from app.services.cloud_config import hosted,max_upload_bytes
from app.security import COOKIE, password_hash, verify_password, start_session, require_user, token_hash

router = APIRouter(prefix="/auth",tags=["auth"])


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3,max_length=64,pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=1,max_length=128)


def registration_enabled():
    return os.getenv("STUDYAI_REGISTRATION_ENABLED","0" if hosted() else "1")=="1"


@router.get("/config")
def auth_config():
    result={"registration_enabled":registration_enabled()}
    if hosted(): result["max_upload_bytes"]=max_upload_bytes()
    return result


@router.post("/register",status_code=201)
def register(payload: Credentials,response: Response):
    if not registration_enabled():raise HTTPException(403,"Registration is closed")
    if len(payload.password)<12:
        raise HTTPException(422,"Password must have at least 12 characters")
    username=payload.username.lower()
    encoded=password_hash(payload.password)
    try:
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Never assign an existing legacy owner ID to a self-registered account.
            owner_max=conn.execute("""
                SELECT MAX(n) FROM (
                    SELECT COALESCE(MAX(id),1) AS n FROM users
                    UNION ALL SELECT COALESCE(MAX(user_id),1) FROM documents
                    UNION ALL SELECT COALESCE(MAX(user_id),1) FROM questions
                )
            """).fetchone()[0]
            user_id=max(1,owner_max)+1
            conn.execute("INSERT INTO users(id,username,password_hash) VALUES(?,?,?)",
                         (user_id,username,encoded))
    except sqlite3.IntegrityError:
        raise HTTPException(409,"Username unavailable")
    start_session(response,user_id)
    return {"username":username}


@router.post("/login")
def login(payload: Credentials,response: Response,request: Request):
    with get_db() as conn:
        row=conn.execute("SELECT id,password_hash FROM users WHERE username=?",(payload.username.lower(),)).fetchone()
    # Perform similar work even when username is not registered.
    if not row:
        password_hash(payload.password,"0"*32)
        raise HTTPException(401,"Invalid username or password")
    if not verify_password(payload.password,row["password_hash"]):
        raise HTTPException(401,"Invalid username or password")
    old=request.cookies.get(COOKIE)
    if old:
        with get_db() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?",(token_hash(old),))
    start_session(response,row["id"])
    return {"username":payload.username.lower()}


@router.get("/me")
def me(user_id:int=Depends(require_user)):
    with get_db() as conn:
        row=conn.execute("SELECT username FROM users WHERE id=?",(user_id,)).fetchone()
    return {"username":row["username"]}


@router.post("/logout",status_code=204)
def logout(request:Request,response:Response,user_id:int=Depends(require_user)):
    with get_db() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?",(token_hash(request.cookies[COOKIE]),))
    response.delete_cookie(COOKIE,path="/",httponly=True,samesite="strict",secure=os.getenv("STUDYAI_INSECURE_HTTP") != "1")
