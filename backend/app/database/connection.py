from pymongo import MongoClient
from pymongo.errors import (
    ConfigurationError,
    ConnectionFailure,
    InvalidURI,
    ServerSelectionTimeoutError,
)
import os
from dotenv import load_dotenv

# Load environment variables first
load_dotenv()

MONGO_URL = os.getenv("MONGO_URL")

if not MONGO_URL or not MONGO_URL.strip():
    raise ValueError("MONGO_URL environment variable is not set")

MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "waste_classifier").strip() or "waste_classifier"

client = None
db = None

try:
    client = MongoClient(
        MONGO_URL, serverSelectionTimeoutMS=5000
    )  # server timeout - 5 seconds
    db = client[MONGO_DB_NAME]
    # test connection
    client.admin.command("ping")
    print("MongoDB connection successful")
except (InvalidURI, ValueError):
    raise ValueError("Invalid MONGO_URL environment variable")
except (ConnectionFailure, ServerSelectionTimeoutError, ConfigurationError) as e:
    print(f"MongoDB connection failed at startup ({type(e).__name__})")
except Exception as e:
    print(f"Error connecting to MongoDB ({type(e).__name__})")
    raise RuntimeError(f"Database initialization failed ({type(e).__name__})")
