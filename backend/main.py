import hmac
import os
import sys
import uuid

# Ensure the backend directory is in Python path
backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routes import APIError, router
from config import settings
from utils.security import redact_secrets

app = FastAPI(title="Research OS API", version="2.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_and_request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id

    # Optional API key enforcement when API_KEY_AUTH is configured (production mode)
    if settings.api_key_auth and request.url.path.startswith("/api/") and request.url.path not in ("/api/health", "/api/ready"):
        provided = request.headers.get("X-API-Key") or ""
        auth_header = request.headers.get("Authorization") or ""
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        provided_ok = bool(provided) and hmac.compare_digest(provided, settings.api_key_auth)
        bearer_ok = bool(bearer) and hmac.compare_digest(bearer, settings.api_key_auth)
        if not provided_ok and not bearer_ok:
            return JSONResponse(status_code=401, content={"error": "Unauthorized", "request_id": request_id})

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(APIError)
async def api_error_handler(_request: Request, exc: APIError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": redact_secrets(exc.message), "details": exc.details},
    )


app.include_router(router)

if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
