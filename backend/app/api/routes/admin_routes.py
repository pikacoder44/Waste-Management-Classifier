# type: ignore
from fastapi import APIRouter, HTTPException, Request, BackgroundTasks
from pymongo.errors import PyMongoError
from app.utils.auth_utils import verify_admin_from_request
from app.models.dataset import Dataset
from app.models.admin_models import (
    BatchUploadRequest,
    DeleteDatasetRequest,
    UpdateDatasetRequest,
)
from app.database.collections import (
    dataset_collection,
    model_evaluation_collection,
    require_collection,
    waste_records_collection,
)
from app.services.admin_dataset_service import (
    validate_and_process_image,
    parse_file_paths_json,
    increment_version,
)
from app.services.cloudinary_image_service import (
    upload_image_bytes,
    delete_cloudinary_image,
)
from app.services.admin_model_service import (
    training_status,
    evaluation_status,
    run_training_logic,
    run_evaluation_logic,
)
from app.utils.db_helpers import sanitize_doc
from datetime import datetime
import json
import traceback
from bson import ObjectId

router = APIRouter()

# Dataset routes


@router.post("/admin/dataset/upload")
async def upload_dataset(request: Request, payload: BatchUploadRequest):
    saved_file_paths = []

    try:
        verify_admin_from_request(request)
        datasets = require_collection(dataset_collection)

        if not payload.datasetName or not payload.datasetName.strip():
            raise HTTPException(status_code=400, detail="Dataset name is required")

        if len(payload.images) == 0:
            raise HTTPException(
                status_code=400, detail="At least one image must be provided"
            )

        dataset_name = payload.datasetName.strip()
        dataset_description = (
            payload.datasetDescription.strip()
            if payload.datasetDescription is not None
            else None
        )

        existing_dataset = list(
            datasets.find({"name": dataset_name})
            .sort("uploadDate", -1)
            .limit(1)
        )
        if existing_dataset:
            raise HTTPException(
                status_code=400,
                detail=f"A dataset with the name '{dataset_name}' already exists. Please choose a different name.",
            )

        uploaded_results = []  # to display back to the user
        errors = []
        all_file_paths = []  # for database storage

        for image_data in payload.images:
            validated = validate_and_process_image(image_data, errors)
            if validated is None:
                continue

            file_bytes = validated["file_bytes"]
            label = validated["label"]
            filename = validated["filename"]

            try:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                upload_result = upload_image_bytes(
                    file_bytes,
                    folder=f"datasets/{dataset_name}/{label}",
                    public_id=f"{label}_{timestamp}",
                    filename=filename,
                )

                all_file_paths.append(
                    {
                        "filePath": upload_result["secure_url"],
                        "public_id": upload_result["public_id"],
                        "label": label,
                        "originalFilename": filename,
                    }
                )
                saved_file_paths.append(upload_result["public_id"])

                uploaded_results.append(
                    {
                        "originalFilename": filename,
                        "savedFilename": upload_result["public_id"],
                        "label": label,
                        "status": "success",
                    }
                )

            except Exception as e:
                errors.append({"file": filename, "error": str(e)})

        if uploaded_results:
            uploadedDataset = Dataset(
                name=dataset_name,
                description=dataset_description,
                version="1.0",
                filePath=json.dumps(all_file_paths),
                imageCount=len(uploaded_results),
                uploadDate=datetime.now(),
                lastUpdated=datetime.now(),
            )
            datasets.insert_one(uploadedDataset.model_dump())

        response = {
            "status": (
                "completed"
                if uploaded_results and not errors
                else "partial" if uploaded_results else "failed"
            ),
            "totalFiles": len(payload.images),
            "successfulUploads": len(uploaded_results),
            "failedUploads": len(errors),
            "uploaded": uploaded_results,
        }

        if errors:
            response["errors"] = errors

        return response

    except HTTPException:
        raise
    except PyMongoError as e:
        for file_path in saved_file_paths:
            try:
                delete_cloudinary_image(file_path)
            except Exception as cleanup_error:
                print(f"Rollback cleanup failed for {file_path}: {cleanup_error}")
        print(f"Database error uploading dataset: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")
    except Exception as e:
        for file_path in saved_file_paths:
            try:
                delete_cloudinary_image(file_path)
            except Exception as cleanup_error:
                print(f"Rollback cleanup failed for {file_path}: {cleanup_error}")

        print(f"Error uploading dataset: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.put("/admin/dataset/update")
async def update_dataset(request: Request, payload: UpdateDatasetRequest):
    try:
        verify_admin_from_request(request)
        datasets = require_collection(dataset_collection)
        objectId = ObjectId(payload.dataset_id)
        requestedDataset = datasets.find_one({"_id": objectId})
        if not requestedDataset:
            raise HTTPException(status_code=404, detail="Dataset not found")

        update_fields = {}

        if payload.new_name:
            update_fields["name"] = payload.new_name.strip()
        if payload.version is not None:
            update_fields["version"] = payload.version
        if payload.datasetDescription is not None:
            update_fields["description"] = payload.datasetDescription.strip()

        # Will store the existing file paths and update them based on deletions and new uploads
        existing_file_paths = []
        if requestedDataset.get("filePath"):
            existing_file_paths = parse_file_paths_json(requestedDataset["filePath"])

        # This will only run if there are images to delete
        if payload.images_to_delete is not None and len(payload.images_to_delete) > 0:

            paths_to_delete_normalized = set(payload.images_to_delete)

            for file_path in paths_to_delete_normalized:
                try:
                    delete_cloudinary_image(file_path)
                except Exception as e:
                    print(f"Error deleting file {file_path}: {e}")

            # Remove the deleted file paths from the existing_file_paths list
            existing_file_paths = [
                item
                for item in existing_file_paths
                if not (
                    (
                        isinstance(item, dict)
                        and item.get("filePath") in paths_to_delete_normalized
                    )
                    or (isinstance(item, str) and item in paths_to_delete_normalized)
                    or (
                        isinstance(item, dict)
                        and item.get("public_id") in paths_to_delete_normalized
                    )
                )
            ]
            print(
                f"Removed {len(payload.images_to_delete)} image(s) from database. Remaining: {len(existing_file_paths)}"
            )

        new_file_paths = []
        upload_errors = []

        # If there are new images to upload, validate and save them
        if payload.images is not None and len(payload.images) > 0:
            for image_data in payload.images:
                validated = validate_and_process_image(image_data, upload_errors)
                if validated is None:
                    continue  # skip

                file_bytes = validated["file_bytes"]
                label = validated["label"]
                filename = validated["filename"]

                try:
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                    upload_result = upload_image_bytes(
                        file_bytes,
                        folder=f"datasets/{requestedDataset.get('name', 'dataset')}/{label}",
                        public_id=f"{label}_{timestamp}",
                        filename=filename,
                    )

                    new_file_paths.append(
                        {
                            "filePath": upload_result["secure_url"],
                            "public_id": upload_result["public_id"],
                            "label": label,
                            "originalFilename": filename,
                        }
                    )
                except Exception as e:
                    upload_errors.append({"file": filename, "error": str(e)})

            all_file_paths = existing_file_paths + new_file_paths
            update_fields["filePath"] = json.dumps(all_file_paths)
            update_fields["imageCount"] = len(all_file_paths)
            update_fields["lastUpdated"] = datetime.now()
            # if version is not provided, increment the current version
            if payload.version is None:
                current_version = requestedDataset.get("version", "1.0")
                update_fields["version"] = increment_version(current_version)

        # If there are images to delete but no new uploads
        elif payload.images_to_delete is not None and len(payload.images_to_delete) > 0:
            update_fields["filePath"] = json.dumps(existing_file_paths)
            update_fields["imageCount"] = len(existing_file_paths)
            update_fields["lastUpdated"] = datetime.now()
            current_version = requestedDataset.get("version", "1.0")
            update_fields["version"] = increment_version(current_version)

        # If there are no new uploads and no deletions, we only update the name, description, or version if provided
        if update_fields:
            datasets.update_one({"_id": objectId}, {"$set": update_fields})

            response = {
                "message": "Dataset updated successfully",
                "status": "completed",
            }
            if upload_errors:
                response["errors"] = upload_errors
            return response
        else:
            raise HTTPException(status_code=400, detail="No valid fields to update")

    except HTTPException:
        raise
    except PyMongoError as e:
        print(f"Database error updating dataset: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")
    except Exception as e:
        print(f"Error updating dataset: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/admin/datasets")
def get_datasets(request: Request):
    try:
        verify_admin_from_request(request)
        datasets_col = require_collection(dataset_collection)

        datasets = [sanitize_doc(ds) for ds in datasets_col.find()]
        return {"message": "Datasets retrieved successfully", "datasets": datasets}
    except HTTPException:
        raise
    except PyMongoError as e:
        print(f"Database error retrieving datasets: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")
    except Exception as e:
        print(f"Error retrieving datasets: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/admin/dataset/{dataset_id}")
def get_dataset_details(request: Request, dataset_id: str):
    verify_admin_from_request(request)
    datasets = require_collection(dataset_collection)
    try:
        object_id = ObjectId(dataset_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid dataset ID format")

    try:
        dataset = datasets.find_one({"_id": object_id})
    except PyMongoError as e:
        print(f"Database error retrieving dataset details: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")

    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    dataset = sanitize_doc(dataset)

    return {"message": "Dataset details retrieved successfully", "dataset": dataset}


@router.delete("/admin/dataset/delete")
def delete_dataset(request: Request, payload: DeleteDatasetRequest):
    verify_admin_from_request(request)
    datasets = require_collection(dataset_collection)
    try:
        object_id = ObjectId(payload.dataset_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid dataset ID format")

    try:
        dataset = datasets.find_one({"_id": object_id})
    except PyMongoError as e:
        print(f"Database error retrieving dataset for deletion: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    # Remove the saved images from disk.
    if dataset.get("filePath"):
        file_paths = parse_file_paths_json(dataset["filePath"])

        deleted_count = 0
        for file_info in file_paths:
            try:
                # File paths can be stored as dicts or strings.
                if isinstance(file_info, dict):
                    file_path = file_info.get("public_id") or file_info.get("filePath")
                else:
                    file_path = file_info

                if file_path:
                    if delete_cloudinary_image(file_path):
                        deleted_count += 1
            except Exception as file_error:
                print(f"Failed to delete file {file_path}: {file_error}")

        print(f"Successfully deleted {deleted_count} image files")
    else:
        print(f"No file paths found in dataset")

    # Now delete the dataset from the database
    try:
        result = datasets.delete_one({"_id": object_id})
    except PyMongoError as e:
        print(f"Database error deleting dataset: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")

    return {
        "message": "Dataset deleted successfully",
        "result": str(result.deleted_count),
    }


# Model training routes


@router.post("/admin/model/retrain")
async def retrain_model(request: Request, background_tasks: BackgroundTasks):
    verify_admin_from_request(request)
    require_collection(dataset_collection)

    if training_status["is_training"]:
        return {
            "status": "error",
            "message": "Training is already in progress. Please wait for it to complete.",
        }

    # Keep training off the request thread.
    background_tasks.add_task(run_training_logic)

    return {"message": "Retraining started offline. Check status for updates."}


@router.get("/admin/model/status")
def get_model_status(request: Request):
    verify_admin_from_request(request)

    return training_status


# Model evaluation routes


@router.post("/admin/model/evaluate")
async def evaluate_model_endpoint(request: Request, background_tasks: BackgroundTasks):
    # Trigger model evaluation on saved model
    verify_admin_from_request(request)
    require_collection(dataset_collection)
    require_collection(model_evaluation_collection)

    if evaluation_status["is_evaluating"]:
        return {
            "status": "error",
            "message": "Evaluation is already in progress. Please wait for it to complete.",
        }

    # Start evaluation in background
    background_tasks.add_task(run_evaluation_logic)

    return {"message": "Evaluation started. Check status for updates."}


@router.get("/admin/model/evaluation/status")
def get_evaluation_status(request: Request):  # Get the current evaluation progress
    # First verify that the requester is an admin
    verify_admin_from_request(request)

    return evaluation_status


@router.get("/admin/model/evaluation/latest")
def get_latest_evaluation(request: Request):
    try:
        verify_admin_from_request(request)
        evaluations = require_collection(model_evaluation_collection)

        latest_evaluation = evaluations.find_one(
            sort=[("evaluationDate", -1)]
        )

        if not latest_evaluation:
            raise HTTPException(
                status_code=404,
                detail="No evaluation results found. Please run model retraining first.",
            )

        return sanitize_doc(latest_evaluation)
    except HTTPException:
        raise
    except PyMongoError as e:
        print(f"Database error fetching evaluation results: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")
    except Exception as e:
        print(f"Error fetching evaluation results: {e}")
        raise HTTPException(
            status_code=500, detail="Failed to fetch evaluation results"
        )


# Classification history route


@router.get("/admin/classification/history")
def get_classification_history(request: Request):
    try:
        # Verify admin access
        verify_admin_from_request(request)
        records = require_collection(waste_records_collection)

        classification_history = [
            sanitize_doc(entry)
            for entry in records.find().sort("createdAt", -1)
        ]

        return {"status": "success", "history": classification_history}
    except HTTPException:
        raise
    except PyMongoError as e:
        print(f"Database error fetching classification history: {e}")
        raise HTTPException(status_code=503, detail="Database operation failed")
    except Exception as e:
        print(f"Error fetching classification history: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.delete("/admin/classification/history/{entry_id}")
def delete_classification_entry_admin(entry_id: str, request: Request):
    try:
        # Verify admin access
        verify_admin_from_request(request)
        records = require_collection(waste_records_collection)

        # Convert entry_id string to ObjectId for MongoDB query
        try:
            object_id = ObjectId(entry_id)
        except Exception as e:
            print(f"Invalid ObjectId format: {entry_id} - {e}")
            raise HTTPException(status_code=400, detail="Invalid entry ID format")

        # Fetch the entry before deletion to get filePath for cleanup
        try:
            entry = records.find_one({"_id": object_id})
        except Exception as e:
            print(f"Database error retrieving entry: {e}")
            raise HTTPException(
                status_code=503, detail="Database error retrieving entry"
            )

        if entry is None:
            raise HTTPException(
                status_code=404, detail="Classification entry not found"
            )

        # Delete the entry from the database (no user ownership check for admin)
        try:
            result = records.delete_one({"_id": object_id})
        except Exception as e:
            print(f"Database error deleting entry: {e}")
            raise HTTPException(
                status_code=503, detail="Failed to delete from database"
            )

        if result.deleted_count == 0:
            raise HTTPException(
                status_code=404, detail="Failed to delete classification entry"
            )

        # Delete image file from Cloudinary storage
        if entry.get("filePath"):
            try:
                delete_cloudinary_image(
                    entry.get("cloudinaryPublicId") or entry["filePath"]
                )
            except Exception as e:
                print(f"Error deleting image file: {e}")
                raise HTTPException(
                    status_code=500, detail="Failed to delete image file"
                )
        else:
            print("No file path found in entry")

        return {"status": "success", "message": "Classification entry deleted"}

    except HTTPException:
        raise
    except Exception as e:
        print(f"Unexpected error deleting classification entry: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")
