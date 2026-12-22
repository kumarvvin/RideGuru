# SPDX-License-Identifier: AGPL-3.0-only
"""Local pilot credentials. Synthetic accounts only; no identity provider or real KYC."""
from datetime import timedelta
from hashlib import scrypt, sha256
from hmac import compare_digest
from secrets import token_hex, token_urlsafe
import re
from .app import Problem, dt

MAX_ACCOUNTS=100
SESSION_TTL=timedelta(hours=8)
LOGIN_WINDOW=timedelta(minutes=15)
LOGIN_LIMIT=5
GLOBAL_LOGIN_LIMIT=100

def username(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-z][a-z0-9_-]{2,31}",value):
        raise Problem(400,"Use a synthetic username: 3–32 lowercase letters, digits, underscores or hyphens")
    return value

def password(value):
    if not isinstance(value,str) or not 12<=len(value)<=128 or len(value.encode())>512:
        raise Problem(400,"Test password must be 12–128 characters")
    return value

def password_hash(value,salt):
    return scrypt(value.encode(),salt=bytes.fromhex(salt),n=2**14,r=8,p=1,dklen=32).hex()

def credentials(value):
    salt=token_hex(16)
    return {"salt":salt,"password_hash":password_hash(password(value),salt)}

def matches(value,account):
    # Dummy KDF for non-existent accounts, avoids a cheap username timing oracle.
    salt=account["salt"] if account else "0"*32
    expected=account["password_hash"] if account else "0"*64
    return compare_digest(password_hash(value,salt),expected) and account is not None

def new_session():
    return token_urlsafe(32)

def token_digest(token):
    if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",token):
        return None
    return sha256(token.encode()).hexdigest()

def account_view(account):
    return {"id":account["id"],"username":account["username"],"role":account["role"],
            "display_name":account.get("display_name"),"synthetic":True}

def prune_sessions(sessions,now):
    for digest in list(sessions):
        if dt(sessions[digest]["expires_at"])<=now:
            del sessions[digest]

def login_budget(guard,name,now):
    """Bound memory and per-account/global failures; unknown names count globally."""
    for key in list(guard):
        if now>=dt(guard[key]["until"]):del guard[key]
    return guard.get(name,{}).get("count",0)<LOGIN_LIMIT and guard.get("*",{}).get("count",0)<GLOBAL_LOGIN_LIMIT

def failed_login(guard,name,now):
    for key in (name,"*"):
        row=guard.setdefault(key,{"count":0,"until":(now+LOGIN_WINDOW).isoformat()})
        row["count"]+=1
