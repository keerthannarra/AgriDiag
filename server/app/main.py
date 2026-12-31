from contextlib import asynccontextmanager
import asyncio
import logging
from uuid import uuid4

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import os
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.database import close_db, init_db
from app.errors import (
    AgriDiagError,
    agridiag_error_handler,
    database_error_handler,
    http_error_handler,
    unexpected_error_handler,
    validation_error_handler,
)
from app.routers import auth, chat, diagnosis, history, plants, feedback


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database and preload custom ML model on startup."""
    try:
        await init_db()
    except Exception as exc:
        logging.getLogger("agridiag.startup").error(
            "Database initialization failed on startup: %s", exc
        )
    try:
        from app.ml.inference import load_custom_model

        await asyncio.to_thread(load_custom_model)
    except Exception as exc:
        logging.getLogger("agridiag.startup").warning(
            "Custom ML model preload skipped/failed on startup: %s", exc
        )
    # Ensure upload directory exists
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    try:
        yield
    finally:
        await close_db()


app = FastAPI(
    title="AgriDiag API",
    description="AI-Powered Plant Disease Diagnosis & Agricultural Knowledge Platform",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)


@app.middleware("http")
async def request_id_middleware(request, call_next):
    request_id = str(uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


app.add_exception_handler(AgriDiagError, agridiag_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(StarletteHTTPException, http_error_handler)
app.add_exception_handler(SQLAlchemyError, database_error_handler)
app.add_exception_handler(Exception, unexpected_error_handler)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static file serving for uploaded images
if os.path.exists(settings.UPLOAD_DIR):
    app.mount("/uploads", StaticFiles(directory=settings.UPLOAD_DIR), name="uploads")

# Routers
app.include_router(auth.router, prefix="/api/auth", tags=["Authentication"])
app.include_router(chat.router, prefix="/api/chat", tags=["Live Chat"])
app.include_router(diagnosis.router, prefix="/api/diagnosis", tags=["Diagnosis"])
app.include_router(history.router, prefix="/api/history", tags=["History"])
app.include_router(plants.router, prefix="/api/plants", tags=["Plants & Diseases"])
app.include_router(feedback.router, prefix="/api/feedback", tags=["Feedback"])


@app.get("/", tags=["Health"])
async def root():
    return {
        "message": "AgriDiag API is running",
        "version": "1.0.0",
        "docs": "/docs",
    }


@app.get("/health", tags=["Health"])
async def health():
    return {"status": "healthy"}
