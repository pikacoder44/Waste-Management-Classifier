from fastapi import HTTPException
from .connection import db

user_collection = db["users"] if db is not None else None
waste_records_collection = db["waste_records"] if db is not None else None
dataset_collection = db["datasets"] if db is not None else None
model_evaluation_collection = db["model_evaluations"] if db is not None else None


def require_collection(collection):
    if collection is None:
        raise HTTPException(
            status_code=503, detail="Database connection unavailable"
        )
    return collection
