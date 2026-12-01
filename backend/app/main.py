import os
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from app.api.routes import auth_routes
from app.api.routes import classification_routes
from app.api.routes import admin_routes

load_dotenv()

app = FastAPI(
    title="Waste Classifier API",
    description="Secure waste classification system",
    version="1.0.0",
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc: RequestValidationError):
    # Map Pydantic validation errors to friendlier messages.

    errors = exc.errors()  # get all validation errors
    new_errors = []
    for err in errors:
        new_err = err.copy()
        loc = err.get("loc", [])
        field = loc[-1] if loc else None
        type_ = err.get("type", "")
        ctx = err.get("ctx") or {}

        # Shorter/softer, field-specific messages
        if "min_length" in type_:
            limit = ctx.get("limit_value")
            if field == "password":
                new_err["msg"] = "Please use a password with at least 8 characters."
            elif field == "username":
                new_err["msg"] = "Username must be at least 3 characters."
            else:
                if limit:
                    new_err["msg"] = (
                        f"{str(field).capitalize() if field else 'Field'} must be at least {limit} characters."
                    )
                else:
                    new_err["msg"] = "Value is too short."
        elif "max_length" in type_:
            limit = ctx.get("limit_value")
            if limit:
                new_err["msg"] = (
                    f"{str(field).capitalize() if field else 'Field'} must be at most {limit} characters."
                )
            else:
                new_err["msg"] = "Value is too long."
        elif "missing" in type_ or type_.endswith("value_error.missing"):
            new_err["msg"] = (
                f"{str(field).capitalize() if field else 'Field'} is required."
            )
        else:
            # Default to the original message but keep it user-friendly
            new_err["msg"] = err.get("msg", "Invalid input.")

        new_errors.append(new_err)

    # Build a concise error string plus the detailed list for clients
    messages = [e.get("msg", "Invalid input") for e in new_errors]
    error_text = ", ".join([m for m in messages if m])
    return JSONResponse(
        status_code=422, content={"error": error_text, "detail": new_errors}
    )


DEFAULT_ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.1",
    "*.localhost",
    "localhost:8000",
    "127.0.0.1:8000",
    "waste-management-classifier-production.up.railway.app",
    "*.up.railway.app",
]


def _get_allowed_hosts() -> list[str]:
    """Combine default hosts with comma-separated entries from ALLOWED_HOSTS."""
    hosts = list(DEFAULT_ALLOWED_HOSTS)
    raw_hosts = os.getenv("ALLOWED_HOSTS", "")
    for entry in raw_hosts.split(","):
        host = entry.strip()
        if not host or host == "*":
            continue
        if host not in hosts:
            hosts.append(host)
    return hosts


app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=_get_allowed_hosts(),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "https://waste-management-classifier.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root():
    return {"message": "Waste Classifier API is running"}


app.include_router(auth_routes.router)
app.include_router(classification_routes.router)
app.include_router(admin_routes.router)
