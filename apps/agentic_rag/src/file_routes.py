"""
File upload and management API routes.

Provides endpoints for:
- File upload with storage mode selection
- File listing and management
- Temporary file cleanup
"""

import uuid
import shutil
from pathlib import Path
from typing import Optional, List

from fastapi import APIRouter, File, UploadFile, Form, HTTPException, Query
from pydantic import BaseModel

from .file_handler import FileHandler, _temporary_files

# Router for file management
router = APIRouter(prefix="/v1/files", tags=["Files"])

# Global file handler (initialized in main.py)
_file_handler: Optional[FileHandler] = None


def init_file_routes(file_handler: FileHandler):
    """Initialize file routes with the file handler."""
    global _file_handler
    _file_handler = file_handler


class FileUploadResponse(BaseModel):
    """Response model for file upload."""
    success: bool
    file_id: Optional[str] = None
    filename: str
    storage_mode: str  # "temporary" or "permanent"
    collection: Optional[str] = None
    chunks_processed: int = 0
    message: str


class FileInfo(BaseModel):
    """Model for file information."""
    file_id: Optional[str] = None
    filename: str
    path: Optional[str] = None
    file_type: str
    size_bytes: int
    storage_mode: Optional[str] = None
    created: Optional[str] = None
    modified: Optional[str] = None


@router.post("", response_model=FileUploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    storage_mode: str = Form("temporary"),  # "temporary" or "permanent"
    collection: str = Form("general"),  # pdf, web, repository, general
):
    """
    Upload a file for RAG processing.

    Args:
        file: The file to upload
        storage_mode: "temporary" (context only) or "permanent" (add to RAG)
        collection: Target collection for permanent storage
    """
    if not _file_handler:
        raise HTTPException(status_code=503, detail="File handler not initialized")

    # Check file type
    if not _file_handler.is_supported(file.filename):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {Path(file.filename).suffix}"
        )

    # Save uploaded file temporarily
    temp_dir = Path("./temp_uploads")
    temp_dir.mkdir(exist_ok=True)
    temp_path = temp_dir / f"{uuid.uuid4()}_{file.filename}"

    try:
        with open(temp_path, "wb") as f:
            content = await file.read()
            f.write(content)

        if storage_mode == "permanent":
            # Add to RAG vector store
            collection_map = {
                "pdf": "PDFCOLLECTION",
                "web": "WEBCOLLECTION",
                "repository": "REPOCOLLECTION",
                "repo": "REPOCOLLECTION",
                "general": "GENERALCOLLECTION",
            }
            target_collection = collection_map.get(collection.lower(), "GENERALCOLLECTION")

            result = _file_handler.add_to_rag(temp_path, target_collection)

            # Also save to documents directory for future @file references
            dest_path = _file_handler.documents_dir / file.filename
            if not dest_path.exists():
                shutil.copy(temp_path, dest_path)

            return FileUploadResponse(
                success=True,
                file_id=result.get("document_id"),
                filename=file.filename,
                storage_mode="permanent",
                collection=target_collection,
                chunks_processed=result.get("chunks_stored", len(result.get("chunks", []))),
                message=f"File added to {target_collection} with {result.get('chunks_stored', 0)} chunks"
            )

        else:
            # Store temporarily
            result = _file_handler.add_temporary(temp_path)

            return FileUploadResponse(
                success=True,
                file_id=result.get("file_id"),
                filename=file.filename,
                storage_mode="temporary",
                chunks_processed=len(result.get("chunks", [])),
                message="File stored temporarily for context injection"
            )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    finally:
        # Clean up temp file
        if temp_path.exists():
            temp_path.unlink()


@router.get("", response_model=List[FileInfo])
async def list_files(
    storage_mode: Optional[str] = Query(None, description="Filter by storage mode"),
    include_documents: bool = Query(True, description="Include files in documents directory"),
):
    """
    List available files.

    Returns files from:
    - Temporary storage (uploaded for context)
    - Documents directory (available for @file references)
    """
    if not _file_handler:
        raise HTTPException(status_code=503, detail="File handler not initialized")

    files = []

    # Add temporary files
    if storage_mode in [None, "temporary"]:
        for temp_file in _file_handler.list_temporary_files():
            files.append(FileInfo(
                file_id=temp_file["file_id"],
                filename=temp_file["filename"],
                file_type=_file_handler.get_file_type(temp_file["filename"]),
                size_bytes=temp_file["size_bytes"],
                storage_mode="temporary",
                created=temp_file["created"],
            ))

    # Add documents directory files
    if include_documents and storage_mode in [None, "documents"]:
        for doc_file in _file_handler.list_documents_dir():
            files.append(FileInfo(
                filename=doc_file["filename"],
                path=doc_file["path"],
                file_type=doc_file["file_type"],
                size_bytes=doc_file["size_bytes"],
                storage_mode="documents",
                modified=doc_file["modified"],
            ))

    return files


@router.get("/{file_id}")
async def get_file(file_id: str):
    """Get information about a specific temporary file."""
    if file_id not in _temporary_files:
        raise HTTPException(status_code=404, detail="File not found")

    data = _temporary_files[file_id]
    return {
        "file_id": file_id,
        "filename": data["metadata"]["filename"],
        "file_type": data["metadata"]["file_type"],
        "size_bytes": data["metadata"]["size_bytes"],
        "created": data["created"],
        "content_preview": data["content"][:500] + "..." if len(data["content"]) > 500 else data["content"],
        "chunks_count": len(data["chunks"]),
    }


@router.delete("/{file_id}")
async def delete_file(file_id: str):
    """Delete a temporary file."""
    if not _file_handler:
        raise HTTPException(status_code=503, detail="File handler not initialized")

    if _file_handler.remove_temporary(file_id):
        return {"success": True, "message": f"File {file_id} deleted"}
    else:
        raise HTTPException(status_code=404, detail="File not found")


@router.delete("")
async def clear_temporary_files():
    """Clear all temporary files."""
    count = len(_temporary_files)
    _temporary_files.clear()
    return {"success": True, "message": f"Cleared {count} temporary files"}


