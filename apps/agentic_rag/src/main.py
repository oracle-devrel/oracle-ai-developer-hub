import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .local_rag_agent import LocalRAGAgent
from .pdf_processor import PDFProcessor
from .store import VectorStore


# Try to import OraDBVectorStore
try:
    from .OraDBVectorStore import OraDBVectorStore
    ORACLE_DB_AVAILABLE = True
except ImportError:
    ORACLE_DB_AVAILABLE = False

# A2A Protocol imports
from .a2a_models import A2ARequest, A2AResponse
from .a2a_handler import A2AHandler
from .agent_card import get_agent_card

# OpenAI-compatible API for Open WebUI integration
from .openai_compat import router as openai_router, init_openai_compat

# Settings API
from .settings import get_current_model, register_model_change_callback, router as settings_router

# Reasoning ensemble import
try:
    from .reasoning.rag_ensemble import RAGReasoningEnsemble
    REASONING_ENSEMBLE_AVAILABLE = True
except ImportError:
    REASONING_ENSEMBLE_AVAILABLE = False
    print("⚠️ Reasoning ensemble not available")

# Event Logger import
try:
    from .OraDBEventLogger import OraDBEventLogger
    event_logger = OraDBEventLogger()
    EVENT_LOGGING_ENABLED = True
    print("✅ Event logging enabled with Oracle DB")
except Exception as e:
    print(f"⚠️ Event logging disabled: {str(e)}")
    event_logger = None
    EVENT_LOGGING_ENABLED = False

# File handler import
try:
    from .file_handler import FileHandler
    from .file_routes import router as file_router, init_file_routes
    FILE_HANDLER_AVAILABLE = True
except ImportError as e:
    print(f"⚠️ File handler not available: {str(e)}")
    FILE_HANDLER_AVAILABLE = False

try:
    from .agent_memory import agent_memory_enabled
except Exception:

    def agent_memory_enabled() -> bool:
        return False

from .cot_graph import close_graph_persistence, langgraph_enabled

# Load environment variables
load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        yield
    finally:
        try:
            if agent_memory is not None:
                agent_memory.close()
        finally:
            close_graph_persistence()


app = FastAPI(
    lifespan=lifespan,
    title="Agentic RAG API with A2A Protocol",
    description="API for processing PDFs and answering queries using an agentic RAG system with Agent2Agent (A2A) protocol support",
    version="1.0.0"
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize components
try:
    pdf_processor = PDFProcessor()
except Exception as e:
    print(f"⚠️ PDFProcessor init failed (Oracle DB unavailable): {e}")
    pdf_processor = None

# Initialize vector store (prefer Oracle DB if available)
if ORACLE_DB_AVAILABLE:
    try:
        vector_store = OraDBVectorStore()
        print("Using Oracle AI Database 26ai for vector storage")
    except Exception as e:
        print(f"Error initializing Oracle DB: {str(e)}")
        print("Falling back to ChromaDB")
        vector_store = VectorStore()
else:
    vector_store = VectorStore()
    print("Using ChromaDB for vector storage (Oracle DB not available)")

# Check for Ollama availability
try:
    import ollama  # noqa: F401
    ollama_available = True
    print("\nOllama is available. You can use Ollama models for RAG.")
except ImportError:
    ollama_available = False
    print("\nOllama not installed. You can install it with: pip install ollama")

# Oracle AI Agent Memory: one thread per A2A task, augmenting the event
# logger. Optional -- build_agent_memory() returns None when disabled
# (AGENTIC_RAG_AGENT_MEMORY=0), uninstalled, or the DB is unreachable.
try:
    from .agent_memory import build_agent_memory

    agent_memory = build_agent_memory()
except Exception as e:
    print(f"⚠️ Agent Memory disabled: {e}")
    agent_memory = None

# Initialize RAG agent with the model shown in Settings
try:
    print(f"\nInitializing Local RAG Agent with {get_current_model()}...")
    rag_agent = LocalRAGAgent(vector_store=vector_store, model_name=get_current_model(),
                              agent_memory=agent_memory if agent_memory is not None else False)
    print("Successfully initialized Local RAG Agent.")
except Exception as e:
    print(f"\nFailed to initialize Local RAG Agent: {str(e)}")
    if not ollama_available:
        print("Ollama is not installed or running. Please check your configuration.")
    raise e

# Initialize A2A handler
print("\nInitializing A2A Protocol handler...")
a2a_handler = A2AHandler(rag_agent, vector_store, event_logger=event_logger if EVENT_LOGGING_ENABLED else None, agent_memory=agent_memory)
print("A2A Protocol handler initialized successfully.")

# Initialize Reasoning Ensemble for OpenAI-compatible API
reasoning_ensemble = None
if REASONING_ENSEMBLE_AVAILABLE:
    try:
        print("\nInitializing Reasoning Ensemble for OpenAI-compatible API...")
        reasoning_ensemble = RAGReasoningEnsemble(
            model_name=get_current_model(),
            vector_store=vector_store,
            event_logger=event_logger if EVENT_LOGGING_ENABLED else None
        )
        print("Reasoning Ensemble initialized successfully.")
    except Exception as e:
        print(f"⚠️ Failed to initialize Reasoning Ensemble: {str(e)}")

# Initialize File Handler for @file references
file_handler = None
if FILE_HANDLER_AVAILABLE:
    try:
        print("\nInitializing File Handler for @file references...")
        file_handler = FileHandler(documents_dir="./documents", vector_store=vector_store)
        init_file_routes(file_handler)
        print("File Handler initialized. Documents directory: ./documents")
    except Exception as e:
        print(f"⚠️ Failed to initialize File Handler: {str(e)}")

# Initialize OpenAI-compatible API
print("\nInitializing OpenAI-compatible API (for Open WebUI)...")
init_openai_compat(
    vector_store=vector_store,
    reasoning_ensemble=reasoning_ensemble,
    local_agent=rag_agent,
    config={"model_name": get_current_model()},
    event_logger=event_logger if EVENT_LOGGING_ENABLED else None,
    file_handler=file_handler,
    a2a_handler=a2a_handler
)
print("OpenAI-compatible API initialized successfully.")

# Include OpenAI-compatible router
app.include_router(openai_router)

# Include Settings router
app.include_router(settings_router)

# Include File routes
if FILE_HANDLER_AVAILABLE:
    app.include_router(file_router)


# Register callback to update reasoning ensemble when model changes
def on_model_change(new_model_name: str):
    """Callback to reinitialize components when model changes."""
    global reasoning_ensemble, rag_agent

    print(f"\n🔄 Switching LLM model to: {new_model_name}")

    # Reinitialize reasoning ensemble
    if REASONING_ENSEMBLE_AVAILABLE:
        try:
            reasoning_ensemble = RAGReasoningEnsemble(
                model_name=new_model_name,
                vector_store=vector_store,
                event_logger=event_logger if EVENT_LOGGING_ENABLED else None
            )
            print(f"✅ Reasoning Ensemble updated to {new_model_name}")
        except Exception as e:
            print(f"⚠️ Failed to update Reasoning Ensemble: {str(e)}")

    # Reinitialize local agent
    try:
        rag_agent = LocalRAGAgent(vector_store=vector_store, model_name=new_model_name, agent_memory=agent_memory if agent_memory is not None else False)
        a2a_handler.rag_agent = rag_agent
        print(f"✅ Local RAG Agent updated to {new_model_name}")
    except Exception as e:
        print(f"⚠️ Failed to update Local RAG Agent: {str(e)}")

    # Update OpenAI-compatible API
    init_openai_compat(
        vector_store=vector_store,
        reasoning_ensemble=reasoning_ensemble,
        local_agent=rag_agent,
        config={"model_name": new_model_name},
        event_logger=event_logger if EVENT_LOGGING_ENABLED else None,
        file_handler=file_handler,
        a2a_handler=a2a_handler
    )
    print("✅ OpenAI-compatible API updated")


register_model_change_callback(on_model_change)

class QueryRequest(BaseModel):
    query: str
    use_cot: bool = False
    model: Optional[str] = None  # Allow specifying model in the request
    task_id: Optional[str] = None  # A2A task id -> Agent Memory thread / checkpoint
    user_id: Optional[str] = None  # Agent Memory recall scope
    use_langgraph: Optional[bool] = None  # LangGraph CoT variant (OracleSaver)

class QueryResponse(BaseModel):
    answer: str
    reasoning: Optional[str] = None
    context: List[dict]
    reasoning_steps: Optional[List[str]] = None
    plan: Optional[str] = None
    steps: Optional[List[str]] = None  # the plan, one entry per step that ran
    task_id: Optional[str] = None
    memory_thread_id: Optional[str] = None
    recalled_memories: Optional[List[str]] = None
    orchestration: Optional[str] = None  # "classic" | "langgraph"
    checkpoint_backend: Optional[str] = None  # "oracle" | "memory" (LangGraph only)

@app.post("/upload/pdf")
async def upload_pdf(file: UploadFile = File(...)):
    """Upload and process a PDF file"""
    start_time = time.time()
    
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="File must be a PDF")
    
    temp_path = None
    try:
        # Save the uploaded file temporarily
        temp_path = f"temp_{uuid.uuid4()}.pdf"
        with open(temp_path, "wb") as buffer:
            content = await file.read()
            buffer.write(content)
        
        # Process the PDF
        if not pdf_processor:
            raise HTTPException(status_code=503, detail="PDF processor not available (Oracle DB may be unreachable)")
        chunks, document_id = await asyncio.to_thread(pdf_processor.process_pdf, temp_path)
        
        # Show the user's file name in the sources, not the temporary path
        for chunk in chunks:
            chunk["metadata"]["source"] = file.filename

        # Add chunks to vector store
        await asyncio.to_thread(vector_store.add_pdf_chunks, chunks, document_id=document_id)
        
        # Clean up
        os.remove(temp_path)
        
        processing_time = (time.time() - start_time) * 1000  # Convert to ms
        
        # Log the event
        if EVENT_LOGGING_ENABLED:
            event_logger.log_document_event(
                document_type="pdf",
                document_id=document_id,
                source=file.filename,
                chunks_processed=len(chunks),
                processing_time_ms=processing_time,
                status="success"
            )
            
            event_logger.log_api_event(
                endpoint="/upload/pdf",
                method="POST",
                request_data={"filename": file.filename},
                response_data={"document_id": document_id, "chunks_processed": len(chunks)},
                status_code=200,
                duration_ms=processing_time
            )
        
        return {
            "message": "PDF processed successfully",
            "document_id": document_id,
            "chunks_processed": len(chunks)
        }
        
    except Exception as e:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)
        
        processing_time = (time.time() - start_time) * 1000
        
        # Log the error
        if EVENT_LOGGING_ENABLED:
            event_logger.log_document_event(
                document_type="pdf",
                document_id="error",
                source=file.filename if file else "unknown",
                chunks_processed=0,
                processing_time_ms=processing_time,
                status="error",
                error_message=str(e)
            )
        
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/query", response_model=QueryResponse)
def query(request: QueryRequest):
    """Process a query using the RAG agent (runs in the threadpool, as it blocks on the LLM)"""
    start_time = time.time()
    model_name = request.model if request.model else "default"
    
    try:
        # Determine which model to use
        if request.model:
            # Check if model name starts with ollama: prefix, if not add it for logging/handling purposes if needed
            # but LocalRAGAgent handles it.
            # Just instantiate LocalRAGAgent
            rag_agent = LocalRAGAgent(vector_store=vector_store, model_name=request.model, use_cot=request.use_cot, agent_memory=agent_memory if agent_memory is not None else False)
            model_type = "ollama"
        else:
            # Use default local model initialized globally
            # But we need to handle use_cot per request, so re-init might be needed or update prop
            # LocalRAGAgent is stateful regarding use_cot? Yes in _process_query logic.
            # But here we are re-instantiating.
            rag_agent = LocalRAGAgent(vector_store=vector_store, model_name="gemma3:270m", use_cot=request.use_cot, agent_memory=agent_memory if agent_memory is not None else False)
            model_type = "ollama"
            
        if request.use_langgraph is not None:
            rag_agent.use_langgraph = request.use_langgraph
        response = rag_agent.process_query(
            request.query, task_id=request.task_id,
            user_id=request.user_id or f"anonymous-{uuid.uuid4().hex}",
        )
        if isinstance(response, dict):
            response = dict(response)
            steps = response.get("reasoning_steps")
            if steps and not response.get("reasoning"):
                response["reasoning"] = "\n\n".join(str(step) for step in steps)
            response["task_id"] = (
                response.get("task_id") or response.get("thread_id") or request.task_id
            )
        
        processing_time = (time.time() - start_time) * 1000  # Convert to ms
        
        # Log the event
        if EVENT_LOGGING_ENABLED:
            # Extract context info
            context_count = len(response.get("context", [])) if isinstance(response, dict) else 0
            answer = response.get("answer", "") if isinstance(response, dict) else str(response)
            
            event_logger.log_model_event(
                model_name=model_name,
                model_type=model_type,
                user_prompt=request.query,
                response=answer[:1000],  # Truncate to 1000 chars
                collection_used="default",
                use_cot=request.use_cot,
                duration_ms=processing_time,
                context_chunks=context_count
            )
            
            event_logger.log_api_event(
                endpoint="/query",
                method="POST",
                request_data={"query": request.query, "use_cot": request.use_cot, "model": model_name},
                response_data={"answer_length": len(answer), "context_chunks": context_count},
                status_code=200,
                duration_ms=processing_time
            )
        
        return response
    except Exception as e:
        processing_time = (time.time() - start_time) * 1000
        
        # Log the error
        if EVENT_LOGGING_ENABLED:
            event_logger.log_api_event(
                endpoint="/query",
                method="POST",
                request_data={"query": request.query, "use_cot": request.use_cot, "model": model_name},
                response_data={"error": str(e)},
                status_code=500,
                duration_ms=processing_time
            )
        
        raise HTTPException(status_code=500, detail=str(e))

# A2A Protocol endpoints
@app.post("/a2a", response_model=A2AResponse)
async def a2a_endpoint(request: A2ARequest):
    """A2A Protocol endpoint for agent-to-agent communication"""
    start_time = time.time()
    
    try:
        response = await a2a_handler.handle_request(request)
        
        processing_time = (time.time() - start_time) * 1000
        
        # Log A2A API event
        if EVENT_LOGGING_ENABLED:
            event_logger.log_api_event(
                endpoint="/a2a",
                method="POST",
                request_data={"method": request.method, "params": request.params},
                response_data={"result": str(response.result)[:500] if hasattr(response, 'result') else ""},
                status_code=200,
                duration_ms=processing_time
            )
        
        return response
    except Exception as e:
        processing_time = (time.time() - start_time) * 1000
        
        if EVENT_LOGGING_ENABLED:
            event_logger.log_api_event(
                endpoint="/a2a",
                method="POST",
                request_data={"method": request.method, "params": request.params},
                response_data={"error": str(e)},
                status_code=500,
                duration_ms=processing_time
            )
        raise

@app.get("/agent_card")
async def get_agent_card_endpoint():
    """Get the agent card for this agent"""
    return get_agent_card()

@app.get("/a2a/health")
async def a2a_health_check():
    """A2A health check endpoint"""
    return await a2a_handler.handle_request(A2ARequest(
        method="health.check",
        params={}
    ))

# Event logging endpoints
@app.get("/events/statistics")
async def get_event_statistics():
    """Get event logging statistics"""
    if not EVENT_LOGGING_ENABLED:
        raise HTTPException(status_code=503, detail="Event logging is not enabled")
    
    try:
        stats = event_logger.get_statistics()
        return stats
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/events/{event_type}")
async def get_events(event_type: str, limit: int = 100):
    """Get events by type (all, a2a, api, model, document, query)"""
    if not EVENT_LOGGING_ENABLED:
        raise HTTPException(status_code=503, detail="Event logging is not enabled")
    
    valid_types = ["all", "a2a", "api", "model", "document", "query"]
    if event_type not in valid_types:
        raise HTTPException(status_code=400, detail=f"Invalid event type. Must be one of: {', '.join(valid_types)}")
    
    try:
        events = event_logger.get_events(event_type=event_type, limit=limit)
        
        # Convert datetime objects to strings for JSON serialization
        for event in events:
            if 'TIMESTAMP' in event and event['TIMESTAMP']:
                event['TIMESTAMP'] = str(event['TIMESTAMP'])
        
        return {
            "event_type": event_type,
            "count": len(events),
            "events": events
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/events/count/{event_type}")
async def get_event_count(event_type: str):
    """Get count of events by type"""
    if not EVENT_LOGGING_ENABLED:
        raise HTTPException(status_code=503, detail="Event logging is not enabled")
    
    valid_types = ["all", "a2a", "api", "model", "document", "query"]
    if event_type not in valid_types:
        raise HTTPException(status_code=400, detail=f"Invalid event type. Must be one of: {', '.join(valid_types)}")
    
    try:
        count = event_logger.get_event_count(event_type=event_type)
        return {
            "event_type": event_type,
            "count": count
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# Open WebUI Embedding Sync Endpoints
class EmbeddingSyncRequest(BaseModel):
    """Request body for syncing embeddings from Open WebUI to Oracle AI Database."""
    collection_name: str
    documents: List[dict]  # List of {text: str, metadata: dict}
    source: str = "openwebui"


class EmbeddingSyncResponse(BaseModel):
    """Response for embedding sync operation."""
    status: str
    collection: str
    documents_synced: int
    message: str


@app.post("/sync/embeddings", response_model=EmbeddingSyncResponse)
async def sync_openwebui_embeddings(request: EmbeddingSyncRequest):
    """
    Sync embeddings from Open WebUI to Oracle AI Database.

    This endpoint allows Open WebUI or custom pipelines to send document
    embeddings to be stored in Oracle AI Database for unified RAG access.

    Expected document format:
    {
        "text": "document content",
        "metadata": {
            "source": "filename or url",
            "title": "optional title",
            ...
        }
    }
    """
    start_time = time.time()

    try:
        if not vector_store:
            raise HTTPException(status_code=503, detail="Vector store not initialized")

        # Prepare chunks for Oracle DB
        chunks = []
        for doc in request.documents:
            text = doc.get("text", "")
            metadata = doc.get("metadata", {})

            # Add source tracking
            metadata["synced_from"] = request.source
            metadata["original_collection"] = request.collection_name
            metadata["sync_timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ")

            if text:
                chunks.append({
                    "text": text,
                    "metadata": metadata
                })

        if not chunks:
            return EmbeddingSyncResponse(
                status="warning",
                collection=request.collection_name,
                documents_synced=0,
                message="No valid documents to sync"
            )

        # Determine target collection based on source type
        collection_target = "GENERALCOLLECTION"  # Default
        if "pdf" in request.collection_name.lower() or "file" in request.collection_name.lower():
            collection_target = "PDFCOLLECTION"
        elif "web" in request.collection_name.lower() or "url" in request.collection_name.lower():
            collection_target = "WEBCOLLECTION"

        # Sync to Oracle AI Database
        vector_store._add_chunks_to_collection(chunks, collection_target)

        processing_time = (time.time() - start_time) * 1000

        # Log the sync event
        if EVENT_LOGGING_ENABLED:
            event_logger.log_document_event(
                document_type="openwebui_sync",
                document_id=request.collection_name,
                source=request.source,
                chunks_processed=len(chunks),
                status="success"
            )
            event_logger.log_api_event(
                endpoint="/sync/embeddings",
                method="POST",
                request_data={
                    "collection": request.collection_name,
                    "document_count": len(request.documents),
                    "source": request.source
                },
                response_data={
                    "synced": len(chunks),
                    "target_collection": collection_target
                },
                status_code=200,
                duration_ms=processing_time
            )

        print(f"✅ [Sync] Synced {len(chunks)} documents from Open WebUI collection '{request.collection_name}' to Oracle AI Database ({collection_target})", flush=True)

        return EmbeddingSyncResponse(
            status="success",
            collection=collection_target,
            documents_synced=len(chunks),
            message=f"Successfully synced {len(chunks)} documents to {collection_target}"
        )

    except Exception as e:
        processing_time = (time.time() - start_time) * 1000

        if EVENT_LOGGING_ENABLED:
            event_logger.log_api_event(
                endpoint="/sync/embeddings",
                method="POST",
                request_data={
                    "collection": request.collection_name,
                    "source": request.source
                },
                response_data={"error": str(e)},
                status_code=500,
                duration_ms=processing_time
            )

        raise HTTPException(status_code=500, detail=str(e))


@app.get("/sync/status")
async def get_sync_status():
    """Get the current sync status and statistics."""
    if not vector_store:
        raise HTTPException(status_code=503, detail="Vector store not initialized")

    try:
        # Get collection counts
        collections = {}
        for name in ["PDFCOLLECTION", "WEBCOLLECTION", "GENERALCOLLECTION", "REPOCOLLECTION"]:
            store = vector_store.vector_stores.get(name)
            if store:
                try:
                    # Try to get count (this is Oracle-specific)
                    collections[name] = {"status": "available"}
                except Exception:
                    collections[name] = {"status": "unknown"}
            else:
                collections[name] = {"status": "not_initialized"}

        return {
            "status": "ok",
            "vector_store": "Oracle AI Database",
            "collections": collections,
            "sync_endpoint": "/sync/embeddings"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


_COLLECTION_DEFS = (
    ("pdf", "PDF", "PDFCOLLECTION", "pdf_collection"),
    ("web", "Web", "WEBCOLLECTION", "web_collection"),
    ("repository", "Repository", "REPOCOLLECTION", "repo_collection"),
    ("general", "General", "GENERALCOLLECTION", "general_collection"),
)
_REASONING_COLLECTIONS = {
    "PDF": "PDF",
    "PDF Collection": "PDF",
    "Web": "Web",
    "Web Knowledge Base": "Web",
    "Repository": "Repository",
    "Repository Collection": "Repository",
    "General": "General",
    "General Knowledge": "General",
}


def _oracle_vector_store() -> bool:
    return hasattr(vector_store, "connection")


def _vector_store_label() -> str:
    return "Oracle AI Database 26ai" if _oracle_vector_store() else "ChromaDB"


def _collection_counts() -> dict:
    counts = {}
    for key, _label, oracle_name, chroma_attr in _COLLECTION_DEFS:
        count = 0
        try:
            if hasattr(vector_store, "get_collection_count"):
                count = int(vector_store.get_collection_count(oracle_name) or 0)
            else:
                collection = getattr(vector_store, chroma_attr, None)
                if collection is not None:
                    count = int(collection.count())
        except Exception:
            count = 0
        counts[key] = count
    return counts


def _specialized_agent_model() -> str:
    default = os.getenv("DEFAULT_MODEL", "qwen3.5:9b")
    try:
        import yaml

        for config_path in (
            Path("config.yaml"),
            Path(__file__).resolve().parent.parent / "config.yaml",
        ):
            if config_path.exists():
                config = yaml.safe_load(config_path.read_text()) or {}
                return config.get("SPECIALIZED_AGENT_MODEL") or default
    except Exception:
        return default
    return default


class UrlIngestRequest(BaseModel):
    url: str


class RepoIngestRequest(BaseModel):
    repo_path: str


class ReasoningRequest(BaseModel):
    query: str
    strategies: Optional[List[str]] = None
    use_rag: bool = True
    collection: str = "PDF"
    model: Optional[str] = None
    tot_depth: int = 3
    consistency_samples: int = 3
    reflection_turns: int = 3


@app.get("/v1/collections")
async def list_collections():
    """Collection names and chunk counts for the UI library view."""
    counts = _collection_counts()
    return {
        "vector_store": _vector_store_label(),
        "oracle_active": _oracle_vector_store(),
        "total_chunks": sum(counts.values()),
        "collections": [
            {"key": key, "name": label, "chunks": counts[key]}
            for key, label, _oracle, _chroma in _COLLECTION_DEFS
        ],
    }


@app.get("/v1/system/status")
async def system_status():
    """Runtime capabilities and storage backend for the UI."""
    try:
        memory_flag = bool(agent_memory_enabled())
    except Exception:
        memory_flag = False
    try:
        graph_flag = bool(langgraph_enabled())
    except Exception:
        graph_flag = False
    return {
        "service": "Agentic RAG",
        "version": "1.0.0",
        "vector_store": _vector_store_label(),
        "oracle_active": _oracle_vector_store(),
        "model": get_current_model(),
        "specialized_agent_model": _specialized_agent_model(),
        "ollama_available": bool(ollama_available),
        "agent_memory_enabled": memory_flag,
        "agent_memory_active": agent_memory is not None,
        "langgraph_enabled": graph_flag,
        "reasoning_ensemble_available": reasoning_ensemble is not None,
        "event_logging_enabled": EVENT_LOGGING_ENABLED,
        "file_handler_available": file_handler is not None,
    }


@app.post("/v1/documents/url")
async def ingest_url(request: UrlIngestRequest):
    """Fetch a web page, chunk it and add it to the Web collection."""
    url = request.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL is required")
    try:
        from .web_processor import WebProcessor

        chunks = await asyncio.to_thread(WebProcessor().process_url, url)
        if not chunks:
            raise HTTPException(status_code=400, detail="No content extracted from URL")
        await asyncio.to_thread(vector_store.add_web_chunks, chunks, source_id=url)
        if EVENT_LOGGING_ENABLED:
            event_logger.log_document_event(
                document_type="web",
                document_id=url,
                source=url,
                chunks_processed=len(chunks),
                status="success",
            )
        return {
            "success": True,
            "message": f"Added {len(chunks)} chunks from the URL to the Web collection",
            "source": url,
            "collection": "WEBCOLLECTION",
            "chunks_processed": len(chunks),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/v1/documents/repo")
async def ingest_repo(request: RepoIngestRequest):
    """Ingest a repository path or GitHub URL into the Repository collection."""
    repo_path = request.repo_path.strip()
    if not repo_path:
        raise HTTPException(status_code=400, detail="Repository path or URL is required")
    try:
        from .repo_processor import RepoProcessor

        chunks, document_id = await asyncio.to_thread(RepoProcessor().process_repo, repo_path)
        if not chunks:
            raise HTTPException(status_code=400, detail="No content extracted from repository")
        await asyncio.to_thread(vector_store.add_repo_chunks, chunks, document_id=document_id)
        if EVENT_LOGGING_ENABLED:
            event_logger.log_document_event(
                document_type="repository",
                document_id=document_id,
                source=repo_path,
                chunks_processed=len(chunks),
                status="success",
            )
        return {
            "success": True,
            "message": f"Added {len(chunks)} chunks from the repository to the Repository collection",
            "source": repo_path,
            "document_id": document_id,
            "collection": "REPOCOLLECTION",
            "chunks_processed": len(chunks),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/v1/reasoning/strategies")
async def list_reasoning_strategies():
    """Available reasoning ensemble strategies."""
    if reasoning_ensemble is None:
        return {"available": False, "strategies": []}
    return {
        "available": True,
        "strategies": [
            {
                "key": key,
                "name": reasoning_ensemble.get_strategy_display_name(key),
            }
            for key in reasoning_ensemble.available_strategies
        ],
    }


def _serialize_reasoning_result(result) -> dict:
    return {
        "winner": result.winner,
        "all_responses": result.all_responses,
        "rag_context": result.rag_context,
        "total_duration_ms": result.total_duration_ms,
        "voting_details": result.voting_details,
    }


@app.post("/v1/reasoning/stream")
async def stream_reasoning(request: ReasoningRequest):
    """Run the reasoning ensemble and stream execution events as SSE."""
    if not request.query.strip():
        raise HTTPException(status_code=400, detail="Query is required")
    if reasoning_ensemble is None:
        raise HTTPException(status_code=503, detail="Reasoning ensemble is not available")

    strategies = [s for s in (request.strategies or ["cot"]) if s]
    if not strategies:
        strategies = ["cot"]
    config = {}
    if "tot" in strategies:
        config["tot"] = {"depth": request.tot_depth}
    if "consistency" in strategies:
        config["consistency"] = {"samples": request.consistency_samples}
    if "self_reflection" in strategies:
        config["self_reflection"] = {"max_turns": request.reflection_turns}
    collection = _REASONING_COLLECTIONS.get(request.collection, "PDF")

    ensemble = reasoning_ensemble
    if request.model and request.model != ensemble.model_name:
        ensemble = RAGReasoningEnsemble(
            model_name=request.model,
            vector_store=vector_store,
            event_logger=event_logger if EVENT_LOGGING_ENABLED else None,
        )

    async def event_stream():
        try:
            async for event in ensemble.run_with_streaming(
                query=request.query,
                strategies=strategies,
                use_rag=request.use_rag,
                collection=collection,
                config=config or None,
            ):
                if event.event_type == "result" and event.data and "result" in event.data:
                    payload = {
                        "type": "result",
                        "result": _serialize_reasoning_result(event.data["result"]),
                    }
                else:
                    payload = {
                        "type": "event",
                        "timestamp": event.timestamp,
                        "event_type": event.event_type,
                        "message": event.message,
                    }
                yield f"data: {json.dumps(payload, default=str)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
_FRONTEND_INDEX = _FRONTEND_DIST / "index.html"


@app.get("/", include_in_schema=False)
@app.get("/library", include_in_schema=False)
@app.get("/agents", include_in_schema=False)
@app.get("/settings", include_in_schema=False)
async def frontend_index():
    """Serve the built Agentic RAG workbench."""
    if _FRONTEND_INDEX.is_file():
        return FileResponse(_FRONTEND_INDEX)
    return HTMLResponse(
        "<h1>Frontend not built</h1>"
        "<p>Run <code>cd frontend && npm install && npm run build</code> "
        "or start the Vite dev server with <code>npm run dev</code>.</p>",
        status_code=503,
    )


@app.get("/favicon.svg", include_in_schema=False)
async def frontend_favicon():
    favicon = _FRONTEND_DIST / "favicon.svg"
    if favicon.is_file():
        return FileResponse(favicon)
    raise HTTPException(status_code=404)


if _FRONTEND_DIST.is_dir() and (_FRONTEND_DIST / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(_FRONTEND_DIST / "assets")),
        name="frontend-assets",
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000) 