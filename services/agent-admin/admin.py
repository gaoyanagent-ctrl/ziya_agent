"""NatureDAO service console. A single worker owns short-lived admin sessions."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import httpx
import providers
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
ORIGIN = os.environ["PUBLIC_ORIGIN"]
COOKIE = "__Host-nd_admin"
ZONE = timezone(timedelta(hours=8))
AUTH = Path("/auth")
STATS = Path("/stats")
VERIFIER = Path("/run/verifier")
sessions = {}
endpoints = {
    "search": "http://agent-search-api-1:8000",
    "sandbox": "http://agent-sandbox-api-1:8000",
}
Service = Literal["search", "sandbox"]


def error(code, message):
    return JSONResponse(
        {"detail": message}, status_code=code, headers={"Cache-Control": "no-store"}
    )


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        if request.method != "GET":
            if request.headers.get("origin") != ORIGIN or request.headers.get("x-console") != "1":
                return error(403, "请求来源无效")
            if not request.headers.get("content-type", "").startswith("application/json"):
                return error(415, "请使用 JSON")
        if request.url.path != "/api/login":
            session = request.cookies.get(COOKIE)
            if not session or sessions.get(session, 0) <= time.monotonic():
                return error(401, "请重新登录")
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return error(422, "输入格式不正确，请检查名称、地址或密钥长度")


class Login(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


@app.post("/api/login")
async def login(body: Login, response: Response):
    salt, stored = VERIFIER.read_text().strip().split(":")
    actual = hashlib.scrypt(body.password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    if not hmac.compare_digest(actual.hex(), stored) or body.username != "admin":
        raise HTTPException(401, "账号或密码不正确")
    now = time.monotonic()
    for token, expiry in list(sessions.items()):
        if expiry <= now:
            sessions.pop(token)
    if len(sessions) >= 16:
        sessions.pop(next(iter(sessions)))
    token = secrets.token_urlsafe(32)
    sessions[token] = now + 28800
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="strict", max_age=28800)
    return {"ok": True}


@app.post("/api/logout")
async def logout(request: Request, response: Response):
    sessions.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
    return {"ok": True}


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=512)
    provider: Literal["searxng", "tavily"]
    key: str = Field(default="", max_length=512)
    fallback: bool = False
    clear: bool = False
    revision: int


def public(cfg):
    return {k: cfg[k] for k in ("provider", "url", "revision")} | {
        "has_key": bool(cfg["secret"]),
        "fallback": cfg.get("fallback", False),
    }


def draft(body):
    cfg = providers.load()
    if body.revision != cfg["revision"]:
        raise HTTPException(409, "配置已更新，请刷新后重试")
    try:
        url = providers.endpoint(body.url)
    except ValueError:
        raise HTTPException(422, "请填写有效的公网 HTTPS 地址，不能包含参数或凭据") from None
    secret = cfg["secret"]
    if body.clear:
        secret = ""
    elif body.key:
        key = body.key.strip()
        if not key.isascii() or not key.isprintable() or " " in key or not key:
            raise HTTPException(422, "API Key 格式无效")
        secret = providers.encrypt(key)
    elif url != cfg["url"] and secret:
        raise HTTPException(422, "修改 API 地址需要重新输入密钥，或先清除已保存的密钥")
    if body.provider == "tavily" and not secret:
        raise HTTPException(422, "请先填写 Tavily API Key")
    return dict(
        provider=body.provider,
        url=url,
        secret=secret,
        fallback=body.fallback,
        revision=body.revision + 1,
    )


@app.post("/api/provider")
async def save(body: Config):
    cfg = draft(body)
    tmp = providers.CONFIG.with_suffix(".new")
    tmp.write_text(json.dumps(cfg))
    tmp.chmod(0o600)
    tmp.replace(providers.CONFIG)
    return public(cfg)


@app.post("/api/test")
async def test(body: Config):
    cfg = draft(body) if body.provider == "tavily" else {"provider": "searxng"}
    started = time.monotonic()
    try:
        data = await providers.query(cfg, "Python programming", 1, "zh-CN")
        if not any(isinstance(i, dict) and i.get("url") for i in data["results"]):
            raise HTTPException(502, "连接成功，但未收到有效搜索结果")
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            502, f"上游返回 HTTP {exc.response.status_code}，请检查地址、密钥和额度"
        ) from None
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "连接超时，请检查上游网络") from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "测试失败，请检查公网 HTTPS 地址、证书和密钥") from None
    return {"ms": round(1000 * (time.monotonic() - started))}


class Token(BaseModel):
    service: Service
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    action: Literal["issue", "rotate", "revoke"]
    fingerprint: str = ""


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


@app.post("/api/tokens")
async def tokens(body: Token):
    path = AUTH / body.service / body.name
    if body.action != "issue":
        if not path.is_file() or fingerprint(path) != body.fingerprint:
            raise HTTPException(409, "凭据已变更，请刷新后重试")
        if body.action == "revoke":
            path.unlink()
            return {"ok": True}
    value = body.name + "." + secrets.token_urlsafe(32)
    tmp = path.with_name("." + secrets.token_hex(12))
    try:
        with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(hashlib.sha256(value.encode()).hexdigest())
        if body.action == "issue":
            os.link(tmp, path)
        else:
            tmp.replace(path)
    except FileExistsError:
        raise HTTPException(409, "此服务已签发同名 Token") from None
    finally:
        tmp.unlink(missing_ok=True)
    return {"token": value}


def metrics(service, first):
    db = STATS / service / "usage.db"
    if not db.exists():
        return []
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        return [
            dict(row, service=service)
            for row in conn.execute("SELECT * FROM usage WHERE day>=? ORDER BY day", (first,))
        ]


async def probe(client, base):
    try:
        r = await client.get(base + "/readyz")
        return r.status_code == 200 and r.json().get("status") == "ready"
    except (httpx.HTTPError, ValueError):
        return False


@app.get("/api/overview")
async def overview(days: int = 7):
    if days not in (1, 7, 30):
        raise HTTPException(422, "时间范围无效")
    today = datetime.now(ZONE).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in reversed(range(days))]
    async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
        health = await asyncio.gather(*(probe(client, url) for url in endpoints.values()))
    keys = []
    rows = []
    for service in endpoints:
        for path in sorted((AUTH / service).iterdir()):
            if path.is_file() and not path.name.startswith("."):
                keys.append(
                    dict(
                        service=service,
                        name=path.name,
                        fingerprint=fingerprint(path),
                        created=int(path.stat().st_mtime),
                    )
                )
        rows.extend(metrics(service, dates[0]))
    return dict(
        dates=dates,
        services=dict(zip(endpoints, health, strict=True)),
        tokens=keys,
        config=public(providers.load()),
        rows=rows,
    )


@app.get("/livez")
async def live():
    return {"status": "live"}


@app.get("/")
async def index():
    return FileResponse("static/index.html")


app.mount("/static", StaticFiles(directory="static"))
