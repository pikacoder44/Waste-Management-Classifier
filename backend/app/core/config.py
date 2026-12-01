import os
import cloudinary
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# JWT Configuration
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = "HS256"
# Access token lifetime in minutes.
ACCESS_TOKEN_EXPIRE_MINUTES = 480  # 8 hours


# Cloudinary Configuration
cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET"),
    secure=True,
)


def get_secret_key() -> str:
    key = SECRET_KEY or os.getenv("SECRET_KEY")
    if not key or not key.strip():
        raise RuntimeError("SECRET_KEY environment variable is not set")
    return key


def validate_cloudinary_config() -> None:
    cfg = cloudinary.config()
    missing = []
    if not (cfg.cloud_name or os.getenv("CLOUDINARY_CLOUD_NAME")):
        missing.append("CLOUDINARY_CLOUD_NAME")
    if not (cfg.api_key or os.getenv("CLOUDINARY_API_KEY")):
        missing.append("CLOUDINARY_API_KEY")
    if not (cfg.api_secret or os.getenv("CLOUDINARY_API_SECRET")):
        missing.append("CLOUDINARY_API_SECRET")
    if missing:
        raise RuntimeError(
            f"Missing required Cloudinary environment variable(s): {', '.join(missing)}"
        )


def log_missing_env_warnings() -> None:
    optional_or_feature_vars = (
        "SECRET_KEY",
        "CLOUDINARY_CLOUD_NAME",
        "CLOUDINARY_API_KEY",
        "CLOUDINARY_API_SECRET",
    )
    missing = [name for name in optional_or_feature_vars if not os.getenv(name, "").strip()]
    if missing:
        print(
            f"Warning: Missing environment variable(s) at startup: {', '.join(missing)}"
        )