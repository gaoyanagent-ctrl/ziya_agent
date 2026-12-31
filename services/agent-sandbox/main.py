"""Agent Sandbox, single-process bounded job manager."""

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

import vm
from fastapi import Depends, FastAPI, HTTPException, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator
from usage import count

AUTH = Path("/auth")
TTL = 600
active = {"queued", "running"}
queue = asyncio.Semaphore(1)
bearer = HTTPBearer(auto_error=False)
log = logging.getLogger("uvicorn.error")
hits = defaultdict(deque)


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["python", "node"]
    code: str = Field(min_length=1, max_length=131072)
    files: dict[str, str] = Field(default_factory=dict, max_length=32)
    args: list[str] = Field(default_factory=list, max_length=32)
    stdin: str = Field(default="", max_length=65536)
    collect: list[str] = Field(default_factory=list, max_length=4)
    timeout: int = Field(default=15, ge=1, le=120, strict=True)

    @property
    def entrypoint(self):
        return "main.py" if self.language == "python" else "main.js"

    @model_validator(mode="after")
    def validate_files(self):
        for name in [*self.files, *self.collect]:
            if len(name) > 160 or not all(
                re.fullmatch(r"[\w-][\w.-]{0,79}", part) for part in name.split("/")
            ):
                raise ValueError("invalid relative path")
        names = {self.entrypoint, *self.files}
        if self.entrypoint in self.files or any(
            any(other.startswith(name + "/") for other in names) for name in names
        ):
            raise ValueError("conflicting file paths")
        if any("\0" in arg or len(arg) > 2048 for arg in self.args):
            raise ValueError("invalid argument")
        for value in [self.code, *self.files.values(), *self.args, self.stdin]:
            value.encode("utf-8")
        return self

    def payload(self):
        return dict(
            language=self.language,
            files={**self.files, self.entrypoint: self.code},
            entrypoint=self.entrypoint,
            stdin=self.stdin,
            args=self.args,
            collect=self.collect,
            timeout=self.timeout,
        )


@dataclass
class Record:
    owner: str
    job_id: str
    agent: str
    language: str
    started: float
    status: str = "queued"
    result: dict | None = None
    task: asyncio.Task | None = None
    finished: float | None = None

    def snapshot(self):
        return {"job_id": self.job_id, "status": self.status}


jobs: dict[str, Record] = {}


def expire():
    now = time.monotonic()
    for key, item in list(jobs.items()):
        if item.finished and now - item.finished >= TTL:
            del jobs[key]


async def clean_loop():
    while True:
        await asyncio.sleep(15)
        expire()


@asynccontextmanager
async def lifespan(app):
    await vm.self_test()
    cleaner = asyncio.create_task(clean_loop())
    try:
        yield
    finally:
        tasks = [cleaner] + [r.task for r in jobs.values() if r.task and not r.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Agent Sandbox", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "POST":
        size = 0
        chunks = []
        async for chunk in request.stream():
            size += len(chunk)
            if size > 524288:
                return JSONResponse({"detail": "BODY_TOO_LARGE"}, status_code=413)
            chunks.append(chunk)
        request._body = b"".join(chunks)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "INVALID_REQUEST"}, status_code=422)


async def owner(credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]):
    token = credentials.credentials if credentials else ""
    match = re.fullmatch(r"([a-zA-Z0-9_-]{1,48})\.[a-zA-Z0-9_-]{43}", token)
    digest = hashlib.sha256(token.encode()).hexdigest()
    expected = ""
    if match:
        with suppress(OSError):
            expected = (AUTH / match[1]).read_text().strip()
    if not match or not hmac.compare_digest(expected, digest):
        raise HTTPException(401, "INVALID_TOKEN", headers={"WWW-Authenticate": "Bearer"})
    return digest, match[1]


Owner = Annotated[tuple[str, str], Depends(owner)]


def check_ready():
    if not vm.available() or not AUTH.is_dir() or not any(AUTH.iterdir()):
        raise HTTPException(503, "SANDBOX_UNAVAILABLE")


@app.get("/livez")
async def live():
    return {"status": "live"}


@app.get("/readyz")
async def ready():
    check_ready()
    return {"status": "ready", "isolation": "kvm", "languages": ["python", "node"]}


async def execute(item, job):
    try:
        async with queue:
            item.status = "running"
            item.result = await vm.launch(job.payload())
            item.status = item.result["status"]
    except asyncio.CancelledError:
        item.status = "cancelled"
    except TimeoutError:
        item.status = "timed_out"
    except Exception as exc:
        log.error("Sandbox VM failure: %s", type(exc).__name__)
        item.status = "error"
    finally:
        complete(item)


def complete(item):
    if item.finished is None:
        item.finished = time.monotonic()
        count(item.agent, item.language, item.status, item.started)


def submit(job, credentials, immediate=False):
    identity, agent = credentials
    check_ready()
    expire()
    pending = [r for r in jobs.values() if r.status in active]
    recent = hits[identity]
    now = time.monotonic()
    while recent and recent[0] <= now - 60:
        recent.popleft()
    if len(recent) >= 12 or sum(r.owner == identity for r in pending) >= 2:
        raise HTTPException(429, "AGENT_LIMIT", headers={"Retry-After": "10"})
    if len(pending) >= 8 or (immediate and pending):
        raise HTTPException(503, "BUSY", headers={"Retry-After": "5"})
    if len(jobs) >= 32:
        oldest = min((r for r in jobs.values() if r.finished), key=lambda r: r.finished)
        del jobs[oldest.job_id]
    recent.append(now)
    item = Record(identity, secrets.token_hex(16), agent, job.language, now)
    jobs[item.job_id] = item
    item.task = asyncio.create_task(execute(item, job))
    return item


def find(job_id, identity):
    expire()
    item = jobs.get(job_id)
    if not item or item.owner != identity[0]:
        raise HTTPException(404, "JOB_NOT_FOUND")
    return item


@app.post("/v1/jobs", status_code=202)
async def create(job: Job, identity: Owner):
    """Submit an asynchronous job to the isolated worker."""
    return submit(job, identity).snapshot()


@app.get("/v1/jobs/{job_id}")
async def status(job_id: str, identity: Owner):
    return find(job_id, identity).snapshot()


@app.get("/v1/jobs/{job_id}/result")
async def collect(job_id: str, identity: Owner):
    item = find(job_id, identity)
    if item.status in active:
        raise HTTPException(409, "NOT_FINISHED")
    return {**(item.result or {}), **item.snapshot()}


@app.delete("/v1/jobs/{job_id}")
async def cancel(job_id: str, identity: Owner):
    item = find(job_id, identity)
    if item.task and item.status in active:
        item.task.cancel()
        with suppress(asyncio.CancelledError):
            await item.task
        if item.status in active:
            item.status = "cancelled"
            complete(item)
    return item.snapshot()


@app.post("/v1/run")
async def run(job: Job, identity: Owner):
    """Run immediately and return the result. Busy workers respond 503."""
    item = submit(job, identity, immediate=True)
    await item.task
    return {**(item.result or {}), **item.snapshot()}
