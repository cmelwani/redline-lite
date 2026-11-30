import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.ai import router as ai_router
from app.api.documents import router as documents_router
from app.api.search import router as search_router
from app.api.suggestions import router as suggestions_router
from app.errors import ApiError, InvalidPayloadError

logger = logging.getLogger("redline")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="Redline Lite", version="0.1.0")
# search first since /documents/search must win over /documents/{document_id}
app.include_router(search_router)
app.include_router(documents_router)
app.include_router(suggestions_router)
app.include_router(ai_router)

# ---------- Errors: every response uses ApiError's shape ----------


@app.exception_handler(ApiError)
async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.to_dict())


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Malformed input is a 400 (not FastAPI's default 422, which we keep for
    # well-formed changes that can't apply). Drop "input": for a missing field
    # it echoes the whole body, which could be 10MB.
    issues = [{k: v for k, v in e.items() if k != "input"} for e in exc.errors()]
    err = InvalidPayloadError("Request is invalid", details={"issues": jsonable_encoder(issues)})
    return JSONResponse(status_code=err.status_code, content=err.to_dict())


HTTP_ERROR_CODES = {404: "ROUTE_NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    body = {
        "error": str(exc.detail),
        "code": exc.status_code,
        "error_code": HTTP_ERROR_CODES.get(exc.status_code, "HTTP_ERROR"),
    }
    return JSONResponse(status_code=exc.status_code, content=body, headers=exc.headers)


@app.exception_handler(Exception)
async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    # Log the details; never leak them to the client.
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content=ApiError("Internal server error").to_dict())


# ---------- Misc ----------


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
