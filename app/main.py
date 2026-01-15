from ast import pattern
import hmac, hashlib, time, uuid
from fastapi import FastAPI, Request, HTTPException
from pydantic import BaseModel, Field
from datetime import datetime
from app.config import DATABASE_URL, WEBHOOK_SECRET
from app.storage import get_conn, insert_message, list_messages, stats
from app.models import init_db
from app.logging_utils import setup_logger

app = FastAPI()
logger = setup_logger()

conn = get_conn(DATABASE_URL.replace("sqlite:///", ""))
init_db(conn)

class WebhookMsg(BaseModel):
    message_id: str = Field(..., min_length=1)
    from_: str = Field(..., alias="from", pattern=r"^\+\d+$")
    to: str = Field(..., pattern=r"^\+\d+$")
    ts: str
    text: str | None = Field(None, max_length=4096)

@app.middleware("http")
async def log_middleware(request: Request, call_next):
    rid = str(uuid.uuid4())
    start = time.time()
    response = await call_next(request)
    latency = int((time.time() - start) * 1000)

    logger.info("request", extra={
        "extra": {
            "request_id": rid,
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "latency_ms": latency
        }
    })
    return response

@app.post("/webhook")
async def webhook(request: Request):
    if not WEBHOOK_SECRET:
        raise HTTPException(status_code=503)

    raw = await request.body()
    sig = request.headers.get("X-Signature")

    expected = hmac.new(
        WEBHOOK_SECRET.encode(),
        raw,
        hashlib.sha256
    ).hexdigest()

    if not sig or not hmac.compare_digest(sig, expected):
        logger.error("invalid signature", extra={"extra": {"result": "invalid_signature"}})
        raise HTTPException(status_code=401, detail="invalid signature")

    payload = WebhookMsg.model_validate_json(raw)

    created = insert_message(conn, payload.model_dump(by_alias=True))
    logger.info("webhook processed", extra={"extra": {
    "message_id": payload.message_id,
    "dup": (not created),
    "result": "created" if created else "duplicate"
}})
    return {"status": "ok"}

@app.get("/messages")
def messages(limit: int = 50, offset: int = 0, from_: str | None = None, since: str | None = None, q: str | None = None):
    total, data = list_messages(conn, limit, offset, from_, since, q)
    return {"data": data, "total": total, "limit": limit, "offset": offset}

@app.get("/stats")
def stats_ep():
    return stats(conn)

@app.get("/health/live")
def live():
    return {"status": "live"}

@app.get("/health/ready")
def ready():
    if not WEBHOOK_SECRET:
        raise HTTPException(status_code=503)
    return {"status": "ready"}
