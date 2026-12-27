"""Cloud access is server opt-in, and never automatic for new accounts."""
import os
from fastapi import HTTPException


def configured_providers():
    if os.getenv("STUDYAI_ENABLE_CLOUD") != "1":
        return {}
    return {name: key for name,key in (
        ("gemini",os.getenv("GEMINI_API_KEY")),
        ("openai",os.getenv("OPENAI_API_KEY")),
    ) if key}


def user_preference(conn,user_id):
    row=conn.execute("SELECT default_provider FROM user_settings WHERE user_id=?",(user_id,)).fetchone()
    return row[0] if row else "local_simulated"


def resolve_provider(conn,user_id,requested):
    provider=requested or user_preference(conn,user_id)
    if provider=="local_simulated":
        return provider,None
    available=configured_providers()
    if provider=="auto":
        for name in ("gemini","openai"):
            if name in available:
                return name,available[name]
        return "local_simulated",None
    if provider not in available:
        raise HTTPException(409,"Selected AI provider is not enabled by the server")
    return provider,available[provider]
