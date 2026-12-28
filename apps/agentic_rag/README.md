# Agentic RAG System

> Background article: [Build a Scalable Multi Agent RAG system with A2A Protocol and LangChain](https://blogs.oracle.com/developers/build-a-scalable-multi-agent-rag-system-with-a2a-protocol-and-langchain) — this app (`apps/agentic_rag`) is the code behind it.

[Run the Agentic RAG walkthrough](../../notebooks/agentic_rag_walkthrough.ipynb) to see what the agent recalls from an earlier task, what it invents when it recalls nothing, and what the checkpoint keeps.

## Introduction

An intelligent RAG (Retrieval Augmented Generation) system that uses an LLM agent to make decisions about information retrieval and response generation. The system processes PDF documents, web pages and code repositories, and answers questions from the knowledge base you select.

<img src="img/architecture.png" alt="CoT output" width="80%">

The system has the following features:

- Collection selection: the caller picks the collection (PDF, Web, Repository or General); when none is given, all three retrieval collections are searched
- PDF processing using Docling for accurate text extraction and chunking
- Persistent vector storage with Oracle AI Database (PDF and Websites)
- Smart context retrieval and response generation
- FastAPI-based REST API for document upload and querying
- Custom React + TypeScript web UI (`frontend/`) served by FastAPI: Ask (A2A chain, local CoT, standard RAG and reasoning ensemble), Library ingestion, Agents protocol console and Settings
- Support for local, agentic workflows via Ollama (the REST backend and CLI fall back to `gemma3:270m`; web UI settings and the A2A specialised agents default to `qwen3.5:9b`)
- Ollama integration for local inference
- Optional Chain of Thought (CoT) reasoning for more detailed and structured responses
- Oracle AI Agent Memory (`oracleagentmemory`): one memory thread per A2A task, planner recall of prior tasks
- Optional LangGraph CoT variant (`langgraph-oracledb`): Planner/Researcher/Reasoner/Synthesizer as a `StateGraph` checkpointed in Oracle AI Database

<img src="img/ui_ask.png" alt="Agentic RAG web UI: Ask view with a cited answer, the four-agent trace and the cited source highlighted with its vector similarity" width="80%">

<img src="img/ui_agents.png" alt="Agentic RAG web UI: Agents view with registered A2A agents and protocol console" width="80%">

Here you can find a result of using Chain of Thought (CoT) reasoning:

<img src="img/cot_final_answer.png" alt="CoT output" width="80%">

## 0. Prerequisites and setup

### Prerequisites

1. Install and run **Ollama** (required for local LLM inference):
   - [Download Ollama](https://ollama.com/download)
   - Pull the default models:
     ```bash
     ollama pull qwen3.5:9b    # web UI, Open WebUI and A2A agents
     ollama pull gemma3:270m   # REST /query and CLI fallback
     ```
     To use another model, set `DEFAULT_MODEL` in the environment. `SPECIALIZED_AGENT_MODEL` in `config.yaml` sets the A2A agents apart from it.

2. (Optional) For specialized agents, you may pull other Ollama models:
   ```bash
   # for coding
   ollama pull qwen2.5-coder:7b
   ollama pull deepseek-r1:1.5b
   ```

#### Setup

1. Clone the repository and install dependencies with Python 3.12 (the Docker image uses the same version):

    ```bash
    git clone https://github.com/oracle-devrel/oracle-ai-developer-hub.git
    cd oracle-ai-developer-hub/apps/agentic_rag
    python3.12 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    ```

2. Start the Ollama service

3. Pull the models you want to use beforehand:

    ```bash
    ollama pull <model> # see ollama.com/models
    ```

4. Connect an Oracle AI Database. Copy `config_example.yaml` to `config.yaml` and set `ORACLE_DB_USERNAME`,
   `ORACLE_DB_PASSWORD` and `ORACLE_DB_DSN`. On a local Oracle AI Database Free container, connect as a regular
   user and not as `SYSTEM`: the `SYSTEM` tablespace cannot hold the `JSON` columns the vector store creates
   (`ORA-43853`). As `SYSDBA`, connected to the `FREEPDB1` pluggable database:

    ```sql
    create user raguser identified by "<password>" default tablespace users quota unlimited on users;
    grant connect, resource, db_developer_role, create mining model to raguser;
    grant execute on dbms_vector to raguser;
    grant execute on utl_file to raguser;
    grant read, write on directory data_pump_dir to raguser;
    ```

    The `latest-lite` image has no `USERS` tablespace (`ORA-00959`). Create it first:

    ```sql
    create tablespace users datafile '/opt/oracle/oradata/FREE/FREEPDB1/users01.dbf' size 200M autoextend on;
    ```

5. Load the in-database embedding model `ALL_MINILM_L12_V2`:

    ```bash
    python -m src.load_model
    ```

    When the app starts with a working Oracle connection, its log shows `Using Oracle AI Database 26ai for vector storage`.
    `Falling back to ChromaDB` means the Oracle connection or the embedding model is not usable.

## 1. Getting Started

You can launch this solution in multiple ways:

### Build the Web UI

The custom web UI lives in `frontend/` and is served by the FastAPI backend at `/`. Build it once before starting the backend (Node 22+):

```bash
cd frontend
npm install
npm run build
cd ..
```

For frontend development, run `npm run dev` in `frontend/` (Vite serves the UI on port 5173 and proxies API calls to `http://localhost:8000`).

### Quick Start: Unified Launcher (Recommended)

The simplest way to start the entire system is using the unified launcher:

```bash
# Start Web UI + Open WebUI (default)
python run_app.py

# Start Web UI and API only
python run_app.py --api-only

# Start Web UI + Open WebUI explicitly
python run_app.py --openwebui
```

**Default Ports:**
| Service | Port | URL |
|---------|------|-----|
| FastAPI Backend + Web UI | 8000 | http://localhost:8000 |
| Open WebUI | 3000 | http://localhost:3000 |

### 1. Using the Complete REST API

Start the API server:

```bash
# Option 1: Start the CLI (Command Line Interface)
python agent_cli.py

# Option 2: Start the backend + Web UI
python -m src.main
```

The API and Web UI will be available at `http://localhost:8000`. You can then use the API endpoints as described in the API Endpoints section below.

### 2. Using the Web UI (Recommended)

The custom web UI is served by the FastAPI backend at `http://localhost:8000` once `frontend/dist` is built. It has four sections:

1. **Ask**:
   - Choose a mode: **A2A chain** (Planner → Researcher → Reasoner → Synthesizer over A2A), **Local CoT** (with an optional LangGraph checkpoint toggle), **Standard** RAG or **Reasoning ensemble**
   - Pick the PDF, Web, Repository or General collection
   - Read the answer with inline citations: hover `[n]` to jump to the chunk it cites, with its vector similarity and distance
   - Open any trace stage's A2A payload to see the exact JSON-RPC request and result for each agent call
   - Inspect task ID, memory thread, recalled memories, orchestration and checkpoint backend
   - In Ensemble mode, select strategies and adjust ToT depth, consistency samples and reflection turns

2. **Library**:
   - Upload and process PDFs with Docling
   - Process web pages from URLs with Trafilatura
   - Process repositories from a path or GitHub URL with gitingest
   - Inspect collection chunk counts and the active storage backend

3. **Agents**:
   - Discover registered A2A agents, including the specialized CoT agents
   - Inspect health, the main agent card and agent capabilities
   - Exercise `document.query` and task `create`/`status` directly over A2A

4. **Settings**:
   - Select the active Ollama model, test it or pull a new model
   - Inspect runtime capabilities: vector store, Ollama, Agent Memory, LangGraph checkpoints, reasoning ensemble, event logging and file handler

The active model comes from `/v1/settings` (default `qwen3.5:9b`); the REST `/query` endpoint and CLI fall back to `gemma3:270m` when no model is supplied, and A2A specialised agents read `SPECIALIZED_AGENT_MODEL` from `config.yaml` (default `qwen3.5:9b`).

<img src="img/ui_library.png" alt="Agentic RAG web UI: Library view with ingestion and collection counts" width="80%">

<img src="img/ui_settings.png" alt="Agentic RAG web UI: Settings view with model selection and runtime status" width="80%">

### 3. Using Open WebUI Interface

Open WebUI provides a modern, feature-rich chat interface that connects to the same backend as the Web UI. It's ideal for users who prefer a ChatGPT-like experience.

#### Installation

```bash
python openwebui_app.py --install
```

This installs and starts Open WebUI in a separate environment under
`~/.local/share/agentic-rag/open-webui` unless `open-webui` is already on `PATH`.
Do not install it in the API environment: its `cryptography` pin conflicts with
Oracle AI Agent Memory. The unified launcher uses the same isolated installer.
Use `python run_app.py --api-only` if you only need the bundled workbench.

#### Starting Open WebUI

```bash
# Option 1: Using the unified launcher (starts Web UI + Open WebUI)
python run_app.py

# Option 2: Start Web UI + Open WebUI explicitly
python run_app.py --openwebui

# Option 3: Start Open WebUI standalone
python openwebui_app.py
```

Open WebUI will be available at `http://localhost:3000`.

#### Available Reasoning Models

Open WebUI sees 20 reasoning "models" that correspond to different reasoning strategies:

| Model | Description |
|-------|-------------|
| `standard` | Standard response without specialized reasoning |
| `standard-rag` | Standard response with RAG context from all collections |
| `cot` | Chain of Thought - step-by-step reasoning |
| `cot-rag` | Chain of Thought with RAG context |
| `tot` | Tree of Thoughts - parallel path exploration |
| `tot-rag` | Tree of Thoughts with RAG context |
| `react` | ReAct - reasoning and acting interleaved |
| `react-rag` | ReAct with RAG context |
| `self-reflection` | Self-Reflection - iterative critique and refinement |
| `self-reflection-rag` | Self-Reflection with RAG context |
| `consistency` | Self-Consistency - multiple samples with voting |
| `consistency-rag` | Self-Consistency with RAG context |
| `decomposed` | Decomposed - breaks problems into sub-problems |
| `decomposed-rag` | Decomposed with RAG context |
| `least-to-most` | Least-to-Most - simplest to most complex |
| `least-to-most-rag` | Least-to-Most with RAG context |
| `recursive` | Recursive - recursive problem decomposition |
| `recursive-rag` | Recursive with RAG context |
| `auto` | Auto - answers directly, checks with step-by-step reasoning, votes only if they disagree |
| `auto-rag` | Auto with RAG context |

**Note:** Models with `-rag` suffix perform unified similarity search across **all collections** (PDF, Web, Repository) before reasoning.

The final answer arrives as the message content and the reasoning trace as `reasoning_content`, which Open WebUI shows as collapsible thinking. Every model runs on the LLM selected in **Settings**.

#### OpenAI-Compatible API

The backend exposes OpenAI-compatible endpoints that Open WebUI (and other clients) can consume:

```bash
# List available models
curl http://localhost:8000/v1/models

# Chat completion (streaming)
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "cot-rag",
    "messages": [{"role": "user", "content": "What is machine learning?"}],
    "stream": true
  }'

# Health check
curl http://localhost:8000/v1/health
```

### 4. Using the CLI

The easiest way to use the system is through the interactive CLI:

```bash
python agent_cli.py
```

**Interactive Experience:**
```text
╭──────────────────────────────────────────────╮
│ AGENTIC RAG SYSTEM CLI                       │
│ Oracle AI Vector Search + Ollama (Gemma 3)   │
╰──────────────────────────────────────────────╯

? Select a Task:
  Process PDFs
  Process Websites
  Manage Vector Store
  Test Oracle DB
  Chat with Agent (RAG)
  Exit
```

**Features:**
1. **Process PDFs**: Ingest documents from files, directories, or URLs.
2. **Process Websites**: Crawl and ingest web content.
3. **Manage Vector Store**: Add processed chunks to the database.
4. **Test Oracle DB**: Verify connectivity and view table statistics.
5. **Chat with Agent**: Interactive RAG chat using Ollama (`qwen3.5:9b` by default).

### 5. Component-level Usage (Advanced)

If you prefer to run individual components manually:

#### Process PDFs

To process a PDF file and save the chunks to a JSON file, run:

```bash
# Process a single PDF
python -m src.pdf_processor --input path/to/document.pdf --output chunks.json

# Process multiple PDFs in a directory
python -m src.pdf_processor --input path/to/pdf/directory --output chunks.json

# Process a single PDF from a URL 
python -m src.pdf_processor --input https://example.com/document.pdf --output chunks.json
# sample pdf: https://arxiv.org/pdf/2203.06605
```

#### Process Websites with Trafilatura

Process a single website and save the content to a JSON file:

```bash
python -m src.web_processor --input https://example.com --output docs/web_content.json
```

Or, process multiple URLs from a file and save them into a single JSON file:

```bash
python -m src.web_processor --input urls.txt --output docs/web_content.json
```

#### Manage Vector Store

To add documents to the vector store and query them, run:

```bash
# Add documents from a chunks file, by default to the pdf_collection
python -m src.store --add chunks.json
# for websites, use the --add-web flag
python -m src.store --add-web docs/web_content.json

# Query the vector store directly (searches the pdf and web collections)
python -m src.store --query "your search query"
# Query through the agent (without --collection it searches the PDF, Web and Repository collections)
python -m src.local_rag_agent --query "your search query"
```

#### Test Oracle DB Vector Store

The system includes a test script to verify Oracle DB connectivity and examine the contents of your collections. This is useful for:
- Checking if Oracle DB is properly configured
- Viewing statistics about your collections
- Inspecting the content stored in each collection
- Testing basic vector search functionality

To run the test:

```bash
# Basic test - checks connection and runs a test query
python tests/test_oradb.py

# Show only collection statistics without inserting test data
python tests/test_oradb.py --stats-only

# Specify a custom query for testing
python tests/test_oradb.py --query "artificial intelligence"
```

The script will:
1. Verify Oracle DB credentials in your `config.yaml` file
2. Test connection to the Oracle DB
3. Display the total number of chunks in each collection (PDF, Web, Repository, General Knowledge)
4. Show content and metadata from the most recently inserted chunk in each collection
5. Unless running with `--stats-only`, insert test data and run a sample vector search

Requirements:
- Oracle DB credentials properly configured in `config.yaml`:
  ```yaml
  ORACLE_DB_USERNAME: ADMIN
  ORACLE_DB_PASSWORD: your_password_here
  ORACLE_DB_DSN: your_connection_string_here
  ```
- The `oracledb` Python package installed

#### Use RAG Agent

To query documents using the local Ollama model, run:

```bash
# Using local ollama model (gemma3:270m by default)
python -m src.local_rag_agent --query "Can you explain the DaGAN Approach proposed in the Depth-Aware Generative Adversarial Network for Talking Head Video Generation article?"
```

### 6. Complete Pipeline Example

First, we process a document and query it using the local model. Then, we add the document to the vector store and query from the knowledge base to get the RAG system in action.

```bash
# 1. Process the PDF
python -m src.pdf_processor --input example.pdf --output chunks.json

#python -m src.pdf_processor --input https://arxiv.org/pdf/2203.06605 --output chunks.json

# 2. Add to vector store
python -m src.store --add chunks.json

# 3. Query using local model
python -m src.local_rag_agent --query "Can you explain the DaGAN Approach proposed in the Depth-Aware Generative Adversarial Network for Talking Head Video Generation article?"
```

## 2. Deployment

### Docker Deployment

You can deploy the application using Docker. This ensures a consistent environment with all dependencies pre-installed.

1. **Build the Docker image**:
   ```bash
   docker build --network=host -t agentic-rag .
   ```

2. **Run the container**:
   ```bash
   # Recommended for Linux (bypasses Docker network/DNS issues)
   docker run -d \
     --network=host \
     --gpus all \
     -v "$PWD/config.yaml:/app/config.yaml:ro" \
     --name agentic-rag \
     agentic-rag

   # Alternative (Port mapping)
   # Note: May require DNS configuration if container cannot access host/internet
   # docker run -d \
   #   --gpus all \
   #   -v "$PWD/config.yaml:/app/config.yaml:ro" \
   #   -p 8000:8000 \
   #   -p 11434:11434 \
   #   --name agentic-rag \
   #   agentic-rag
   ```

   *Note: The `--gpus all` flag requires the NVIDIA Container Toolkit. If you don't have a GPU, the application will run in CPU-only mode (slower), and you can omit this flag. The Dockerfile builds the React frontend in a Node stage and serves it from the FastAPI backend.*

3. **Access the application**:
   - Web UI: `http://localhost:8000`
   - Ollama API: `http://localhost:11434`

### Kubernetes Deployment

For Kubernetes deployment, we provide a comprehensive set of manifests and scripts in the `k8s/` directory.

1. **Prerequisites**:
   - A Kubernetes cluster (local or cloud)
   - `kubectl` configured
   - NVIDIA GPU nodes (recommended for best performance)

2. **Deploy using the helper script**:
   ```bash
   cd k8s
   
   # Deploy to default namespace
   ./deploy.sh
   
   # Or deploy with a specific Hugging Face token (if needed)
   ./deploy.sh --hf-token "your-token"
   ```

3. **Manual Deployment**:
   ```bash
   kubectl apply -f k8s/local-deployment/
   ```

For detailed Kubernetes instructions, including OKE (Oracle Kubernetes Engine) and Minikube, please refer to the [Kubernetes README](k8s/README.md).

## 3. Chain of Thought (CoT) Support

The system implements an advanced multi-agent Chain of Thought system, allowing complex queries to be broken down and processed through multiple specialized agents. This feature enhances the reasoning capabilities of both local and cloud-based models.

### Multi-Agent System

The CoT system consists of four specialized agents:

1. **Planner Agent**: Breaks down complex queries into clear, manageable steps
2. **Research Agent**: Gathers and analyzes relevant information from knowledge bases
3. **Reasoning Agent**: Applies logical analysis to information and draws conclusions
4. **Synthesis Agent**: Combines multiple pieces of information into a coherent response

### Using CoT

You can activate the multi-agent CoT system in several ways:

1. **Command Line**:
```bash
# Using local gemma3:270m model (default)
python local_rag_agent.py --query "your query" --use-cot
```

2. **Testing the System**:
```bash
# Test with local model (default)
python tests/test_new_cot.py
```

3. **API Endpoint**:
```http
POST /query
Content-Type: application/json

{
    "query": "your query",
    "use_cot": true
}
```

### Example Output

When CoT is enabled, the system will show:
- The initial plan for answering the query
- Research findings for each step
- Reasoning process and conclusions
- Final synthesized answer
- Sources used from the knowledge base

Example:
```
Step 1: Planning
- Break down the technical components
- Identify key features
- Analyze implementation details

Step 2: Research
[Research findings for each step...]

Step 3: Reasoning
[Logical analysis and conclusions...]

Final Answer:
[Comprehensive response synthesized from all steps...]

Sources used:
- document.pdf (pages: 1, 2, 3)
- implementation.py
```

### Benefits

The multi-agent CoT approach offers several advantages:
- More structured and thorough analysis of complex queries
- Better integration with knowledge bases
- Transparent reasoning process
- Improved answer quality through specialized agents
- Works with both local and cloud-based models

## Annex: API Endpoints

### Upload PDF

```http
POST /upload/pdf
Content-Type: multipart/form-data

file: <pdf-file>
```

This endpoint uploads and processes a PDF file, storing its contents in the vector database.

### Query

```http
POST /query
Content-Type: application/json

{
    "query": "your question here"
}
```

This endpoint processes a query through the agentic RAG pipeline and returns a response with context.

### Web UI and ingestion endpoints

```http
POST /v1/documents/url
Content-Type: application/json

{"url": "https://example.com/article"}
```

```http
POST /v1/documents/repo
Content-Type: application/json

{"repo_path": "https://github.com/owner/repo"}
```

- `GET /v1/collections` — collection names and chunk counts
- `GET /v1/system/status` — vector store, model, memory, LangGraph and service capabilities
- `GET /v1/settings`, `PUT /v1/settings/model`, `GET /v1/settings/models`, `POST /v1/settings/test-model`, `POST /v1/settings/pull`
- `GET /v1/reasoning/strategies`, `POST /v1/reasoning/stream` — reasoning ensemble strategies and SSE stream

## Annex: Architecture

<img src="img/architecture.png" alt="Architecture" width="80%">

The system consists of several key components:

1. **PDF Processor**: we use `docling` to extract and chunk text from PDF documents
2. **Web Processor**: we use `trafilatura` to extract and chunk text from websites
3. **GitHub Repository Processor**: we use `gitingest` to extract and chunk text from repositories
4. **Vector Store**: Manages document embeddings and similarity search using `Oracle AI Database` (default) or `ChromaDB` (fallback)
5. **RAG Agent**: Retrieves context from the collection the caller selects and generates the response
   - Uses `gemma3:270m` via Ollama as the fallback local model for `/query` and the CLI; web UI settings default to `qwen3.5:9b` and A2A specialised agents read `SPECIALIZED_AGENT_MODEL` from `config.yaml` (default `qwen3.5:9b`)
6. **FastAPI Server**: Provides REST API endpoints for document upload and querying
7. **Web UI**: React + TypeScript workbench served by FastAPI with Ask, Library, Agents and Settings views

The RAG Agent flow is the following:

1. The caller selects the collection (PDF, Web, Repository or General Knowledge); with no collection, PDF, Web and Repository are all searched
2. Try to find relevant context in the selected collection(s); General Knowledge does not retrieve
3. If context is found, use it to generate a response.
4. If no context is found OR if it's a General Knowledge query, use the pre-trained LLM directly
5. Fall back to a "no information" response only in edge cases.

## Annex: Command Line Usage

You can run the system from the command line using:

```bash
python -m src.local_rag_agent --query "Your question here" [options]
```

### Command Line Arguments

| Argument | Description | Default |
| --- | --- | --- |
| `--query` | The query to process | *Required* |
| `--embeddings` | Select embeddings backend (`oracle` or `chromadb`) | `oracle` |
| `--model` | Model to use for inference | `gemma3:270m` |
| `--collection` | Collection to query (PDF, Repository, Web, General) | None (searches PDF, Web and Repository) |
| `--use-cot` | Enable Chain of Thought reasoning | `False` |
| `--store-path` | Path to ChromaDB store (if using ChromaDB) | `embeddings` |
| `--skip-analysis` | Skip query analysis step | `False` |
| `--verbose` | Show full content of sources | `False` |
| `--quiet` | Disable verbose logging | `False` |

### Examples

Query using Oracle DB (default):
```bash
python -m src.local_rag_agent --query "How does vector search work?"
```

Force using ChromaDB:
```bash
python -m src.local_rag_agent --query "How does vector search work?" --embeddings chromadb
```

Query with Chain of Thought reasoning:
```bash
python -m src.local_rag_agent --query "Explain the difference between RAG and fine-tuning" --use-cot
```

Query a specific collection:
```bash
python -m src.local_rag_agent --query "How to implement a queue?" --collection "Repository Collection"
```

## Annex: User Interface Instructions

### Unified Launcher Options

```bash
python run_app.py              # Start Web UI + Open WebUI (default)
python run_app.py --openwebui  # Start Web UI + Open WebUI
python run_app.py --api-only   # Start Web UI and API only, no Open WebUI
```

The Web UI is served by the FastAPI backend at `http://localhost:8000`; build `frontend/` first with `npm install && npm run build`.

### Open WebUI Features

Open WebUI provides a modern chat interface with:
- **20 Reasoning Models**: Each reasoning strategy appears as a selectable "model"
- **RAG Integration**: Models ending in `-rag` search all collections automatically
- **Streaming Responses**: Real-time streaming for better UX
- **Chat History**: Built-in conversation management
- **Export/Import**: Save and load conversations
- **Themes**: Dark/light mode support

### Web UI Instructions

#### 1. Ask
- **Modes**: choose A2A chain, Local CoT, Standard or Ensemble from the mode control.
- **Collection**: pick PDF, Web, Repository or General; General uses the model's knowledge without retrieval.
- **A2A chain**: runs Planner, Researcher, Reasoner and Synthesizer over A2A using `agent.discover` and `agent.query`, shows each agent ID, and passes the same `task_id`/`user_id` on every call so Oracle AI Agent Memory records one thread per task.
- **Local CoT**: calls `document.query` with `use_cot: true`; enable **LangGraph checkpoint** to use the `langgraph-oracledb` StateGraph variant.
- **Standard**: calls `document.query` with `use_cot: false` and returns the answer with retrieved chunks.
- **Ensemble**: selects one or more reasoning strategies with RAG context; shows each strategy as it finishes, then the winner, strategy responses and sources.
- The **Trace** panel lists each stage with its status, agent ID, outputs, time spent, task and memory thread; **A2A payload** expands the request params and result of every `agent.query` or `document.query` call the stage made.
- The **Sources** panel lists retrieved chunks in the order they were sent to the Synthesizer, with similarity (`1 / (1 + distance)`) and Oracle vector distance. In A2A chain mode the Synthesizer cites chunks as `[n]`; hovering a citation highlights its chunk, and chunks the answer never cites are marked **Not cited**.

#### 2. Library
- **PDF**: upload a PDF; Docling extracts and chunks it into the PDF collection.
- **Web**: enter a URL; Trafilatura adds the page to the Web collection.
- **Repository**: enter a local path or GitHub URL; gitingest adds it to the Repository collection.
- Processed content is chunked and embedded into its collection; the panel shows chunk counts and the active vector store.

#### 3. Agents
- **Registered agents** lists `agent.discover` results and supports a capability filter.
- **Health** shows `/a2a/health` status, version and method count.
- **Main agent card** shows `/agent_card`.
- **Document query** and **Tasks** exercise `document.query`, `task.create` and `task.status` over A2A.

#### 4. Settings
- **Model**: shows the active model, lists available Ollama models, sets the active model, tests a model and pulls a new one.
- **Runtime**: reports vector store (Oracle AI Database 26ai or ChromaDB), Ollama availability, Agent Memory, LangGraph checkpoints, reasoning ensemble, event logging and file handler state.

#### 5. Performance Expectations
- **Default Model**: `qwen3.5:9b` in web UI settings; the REST `/query` endpoint and CLI fall back to `gemma3:270m` when no model is supplied; A2A specialised agents read `SPECIALIZED_AGENT_MODEL` from `config.yaml`.
- **Other Ollama models**: Supported if installed via `ollama pull`.
- **A2A requests**: Depends on A2A server performance and network latency.
- **Frontend build**: run `npm install && npm run build` in `frontend/` before starting the backend, or use `npm run dev` with the backend running on port 8000.

## 5. Agent2Agent (A2A) Protocol Integration

The agentic_rag system now includes full support for the Agent2Agent (A2A) protocol, enabling seamless communication and collaboration with other AI agents. This integration transforms the system into an interoperable agent that can participate in multi-agent workflows and ecosystems.

### 5.0 Distributed Chain of Thought Architecture

The system implements a **multi-agent Chain of Thought (CoT)** architecture where each specialized agent is addressed over the A2A protocol by agent ID. Distribution across servers is the deployment design, not the current behaviour: in this release the agent URLs are card metadata and endpoint configuration, and `agent.query` runs the model through the local Ollama host (`OLLAMA_HOST`) of the server that receives the request. The design enables:

- **Distributed Processing**: Each agent (Planner, Researcher, Reasoner, Synthesizer) is addressed by its own agent ID and endpoint, so it can be moved to its own server
- **Scalable Agent Deployment**: Deploy agents independently based on resource requirements
- **Agent-to-Agent Communication**: Communication happens via the A2A protocol using agent IDs and endpoint URLs
- **Load Balancing**: Workload can be spread across servers once agents are deployed separately

#### Distributed Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────────┐
│                       User Query via Web UI                        │
└────────────────────────────┬────────────────────────────────────────┘
                             │
                             ▼
                  ┌──────────────────────┐
                  │   A2A Orchestrator   │
                  │  (localhost:8000)    │
                  └──────────────────────┘
                             │
            ┌────────────────┼────────────────┐
            │                │                │
            ▼                ▼                ▼
┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐
│ Planner Agent   │  │Researcher Agent │  │ Reasoner Agent  │
│ Agent ID:       │  │ Agent ID:       │  │ Agent ID:       │
│planner_agent_v1 │  │researcher_a_v1  │  │reasoner_a_v1    │
│                 │  │                 │  │                 │
│ URL: http://    │  │ URL: http://    │  │ URL: http://    │
│ localhost:8000  │  │ localhost:8000  │  │ localhost:8000  │
│ OR              │  │ OR              │  │ OR              │
│ server1:8001 ◄──┼──► server2:8002 ◄──┼──► server3:8003   │
└─────────────────┘  └─────────────────┘  └─────────────────┘
                             │
                             ▼
                  ┌─────────────────┐
                  │Synthesizer Agent│
                  │ Agent ID:       │
                  │synthesizer_a_v1 │
                  │                 │
                  │ URL: http://    │
                  │ localhost:8000  │
                  │ OR              │
                  │ server4:8004    │
                  └─────────────────┘
                             │
                             ▼
                  ┌──────────────────┐
                  │  Final Answer    │
                  │  to User         │
                  └──────────────────┘
```

#### How Distributed Communication Works

1. **Agent Discovery**: Agents register their capabilities and endpoints with the A2A registry; the Web UI Ask view calls `agent.discover` to pick them
2. **Agent Addressing**: Each agent is addressable via `{base_url}/a2a` + `agent_id`
3. **Remote Communication** (deployment design; today the receiving server runs the model locally): 
   - Orchestrator sends A2A request to: `http://server1:8001/a2a`
   - Request body includes: `{"method": "agent.query", "params": {"agent_id": "planner_agent_v1", ...}}`
   - Agent processes and returns result via A2A response
4. **Sequential Flow**: Planner → Researcher → Reasoner → Synthesizer (each via A2A protocol)

#### Configuration for Distributed Deployment

To point agents at different servers, update `config.yaml`. The handler reads the `AGENT_ENDPOINTS` block first, then the legacy flat keys (`PLANNER_URL`, `RESEARCHER_URL`, `REASONER_URL`, `SYNTHESIZER_URL`), then `A2A_BASE_URL` (default `http://localhost:8000`). The URLs are advertised in the agent cards; they do not by themselves move model execution to those servers:

```yaml
AGENT_ENDPOINTS:
  planner_url: http://server1.example.com:8001
  researcher_url: http://server2.example.com:8002
  reasoner_url: http://server3.example.com:8003
  synthesizer_url: http://server4.example.com:8004
```

**Local Development** (default):
```yaml
AGENT_ENDPOINTS:
  planner_url: http://localhost:8000
  researcher_url: http://localhost:8000
  reasoner_url: http://localhost:8000
  synthesizer_url: http://localhost:8000
```

#### Specialized Agent Cards

Each specialized agent has its own agent card describing its capabilities:

| Agent ID | Name | Role | Capability |
|----------|------|------|------------|
| `planner_agent_v1` | Strategic Planner | Problem decomposition | Breaks queries into 3-4 actionable steps |
| `researcher_agent_v1` | Information Researcher | Knowledge gathering | Searches the selected collection (`collection` param: PDF, Web, Repository or General; default PDF) and extracts findings |
| `reasoner_agent_v1` | Logic & Reasoning | Logical analysis | Applies reasoning to draw conclusions |
| `synthesizer_agent_v1` | Information Synthesizer | Response generation | Combines steps into coherent final answer |

#### Benefits of Distributed Architecture (once agents are deployed separately)

1. **Resource Optimization**: Deploy resource-intensive agents (Researcher) on GPU servers, lighter agents on CPU servers
2. **Fault Tolerance**: If one agent fails, others continue functioning
3. **Independent Scaling**: Scale specific agents based on load (e.g., multiple Researcher instances)
4. **Technology Flexibility**: Each agent can use different LLM backends (GPT-4, Claude, Ollama, etc.)
5. **Security Isolation**: Sensitive operations can run in isolated environments
6. **Geographic Distribution**: Deploy agents closer to data sources for lower latency

### 3.1 Why A2A Protocol Implementation?

**Enhanced Interoperability**: The A2A protocol enables the agentic_rag system to communicate with other AI agents using a standardized protocol, breaking down silos between different AI systems and frameworks.

**Scalable Multi-Agent Workflows**: By implementing A2A, the system can participate in complex multi-agent workflows where different agents handle specialized tasks (document processing, analysis, synthesis) and collaborate to solve complex problems.

**Industry Standard Compliance**: A2A is an open standard developed by Google, ensuring compatibility with other A2A-compliant agents and future-proofing the system.

**Security Model**: The A2A protocol supports authentication and authorization schemes. The agent cards declare an optional bearer scheme, but this application does not enforce authentication or authorization; put it behind your own gateway if you need access control.

**Agent Discovery**: The protocol enables automatic discovery of other agents and their capabilities, allowing for dynamic agent composition and task delegation.

### 3.2 A2A Implementation Architecture

The A2A implementation consists of several key components:

#### 3.2.1 Core A2A Infrastructure

- **A2A Models** (`a2a_models.py`): Pydantic models for JSON-RPC 2.0 communication
- **A2A Handler** (`a2a_handler.py`): Main request handler and method router
- **Task Manager** (`task_manager.py`): Long-running task execution and status tracking
- **Agent Registry** (`agent_registry.py`): Agent discovery and capability management
- **Agent Card** (`agent_card.py`): Capability advertisement and metadata

#### 3.2.2 Supported A2A Methods

The system supports the following 13 A2A protocol methods:

- `document.query`: Query documents using RAG over the collection named in `collection` (PDF, Web, Repository or General; General does not retrieve)
- `document.upload`: Store the supplied text in the vector database as a single chunk (no Docling or Trafilatura processing)
- `agent.query`: **NEW** - Query specialized CoT agents (Planner, Researcher, Reasoner, Synthesizer) for distributed reasoning
- `task.create`: Create long-running tasks for complex operations
- `task.status`: Check status of running tasks
- `task.cancel`: Cancel running tasks
- `agent.discover`: Discover other agents and their capabilities
- `agent.register`: Register new agents with the A2A registry
- `agent.card`: Get agent capability information
- `health.check`: System health and status check
- `reasoning.execute`: Run the reasoning ensemble with voting
- `reasoning.strategy`: Get information about a reasoning strategy
- `reasoning.list`: List the available reasoning strategies

### 3.3 A2A Endpoints

The system exposes the following A2A endpoints:

- `POST /a2a`: Main A2A protocol endpoint for agent communication
- `GET /agent_card`: Get the agent's capability card
- `GET /a2a/health`: A2A health check endpoint

### 3.4 Usage Examples

#### 3.4.1 Basic A2A Communication

```bash
# Query documents via A2A protocol
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "document.query",
    "params": {
      "query": "What is machine learning?",
      "collection": "PDF",
      "use_cot": true
    },
    "id": "1"
  }'
```

#### 3.4.2 Task Management

```bash
# Create a long-running task
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "task.create",
    "params": {
      "task_type": "document_processing",
      "params": {
        "document": "large_document.pdf",
        "chunk_count": 100
      }
    },
    "id": "2"
  }'

# Check task status
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "task.status",
    "params": {
      "task_id": "task-id-from-previous-response"
    },
    "id": "3"
  }'
```

#### 3.4.3 Agent Discovery

```bash
# Discover agents with specific capabilities
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "agent.discover",
    "params": {
      "capability": "document.query"
    },
    "id": "4"
  }'

# Discover specialized CoT agents
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "agent.discover",
    "params": {
      "capability": "agent.query"
    },
    "id": "5"
  }'

# Get agent card
curl -X GET http://localhost:8000/agent_card
```

#### 3.4.4 Specialized Agent Query (Distributed CoT)

`agent.query` params: `agent_id`, `query`, `step`, `context`, `reasoning_steps`, `task_id`, `user_id`, and an optional `collection` (`"PDF"` | `"Web"` | `"Repository"` | `"General"`, default `"PDF"`) that the Researcher uses to choose what to search (`"General"` means no retrieval). Pass the same `task_id` (and `user_id`) on every call of a task so Oracle AI Agent Memory records one thread per task.

```bash
# Query the Planner Agent
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "agent.query",
    "params": {
      "agent_id": "planner_agent_v1",
      "query": "How does machine learning work?"
    },
    "id": "6"
  }'

# Query the Researcher Agent
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "agent.query",
    "params": {
      "agent_id": "researcher_agent_v1",
      "query": "How does machine learning work?",
      "step": "Understand the basic concept of ML",
      "collection": "PDF"
    },
    "id": "7"
  }'

# Query the Reasoner Agent
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "agent.query",
    "params": {
      "agent_id": "reasoner_agent_v1",
      "query": "How does machine learning work?",
      "step": "Analyze the key components",
      "context": [{"content": "Research findings about ML algorithms..."}]
    },
    "id": "8"
  }'

# Query the Synthesizer Agent
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "agent.query",
    "params": {
      "agent_id": "synthesizer_agent_v1",
      "query": "How does machine learning work?",
      "reasoning_steps": [
        "ML is a subset of AI...",
        "It uses algorithms to learn from data...",
        "Key components include training and inference..."
      ]
    },
    "id": "9"
  }'
```

### 3.5 Testing A2A Implementation

The A2A implementation includes comprehensive tests covering all functionality:

#### 3.5.1 Running Tests

```bash
# Run all A2A tests
python tests/run_a2a_tests.py

# Run specific test categories
python -m pytest tests/test_a2a.py::TestA2AModels -v
python -m pytest tests/test_a2a.py::TestA2AHandler -v
python -m pytest tests/test_a2a.py::TestTaskManager -v
python -m pytest tests/test_a2a.py::TestAgentRegistry -v
```

#### 3.5.2 Test Coverage

The test suite includes:

- **Unit Tests**: Individual component testing
- **Integration Tests**: End-to-end workflow testing
- **Async Tests**: Asynchronous operation testing
- **Error Handling**: Error condition testing
- **Model Validation**: Data model testing

### 3.6 A2A Agent Cards

The system publishes its capabilities through agent cards. There is a main agent card for the RAG system and individual cards for each specialized CoT agent:

#### Main RAG Agent Card

```json
{
  "agent_id": "agentic_rag_v1",
  "name": "Agentic RAG System",
  "version": "1.0.0",
  "description": "Intelligent RAG system with multi-agent reasoning",
  "capabilities": [
    {
      "name": "document.query",
      "description": "Query documents using RAG with context retrieval",
      "input_schema": { ... },
      "output_schema": { ... }
    },
    {
      "name": "agent.query",
      "description": "Query specialized CoT agents for distributed reasoning",
      "input_schema": {
        "agent_id": "planner_agent_v1 | researcher_agent_v1 | reasoner_agent_v1 | synthesizer_agent_v1",
        ...
      },
      "output_schema": { ... }
    }
  ],
  "endpoints": {
    "base_url": "http://localhost:8000",
    "authentication": { ... }
  }
}
```

#### Specialized Agent Cards

Each CoT agent has its own card accessible via agent discovery:

```bash
# Discover all specialized agents
curl -X POST http://localhost:8000/a2a \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc": "2.0", "method": "agent.discover", "params": {"capability": "agent.query"}, "id": "1"}'
```

This returns agent cards for:
- **Planner Agent** (`planner_agent_v1`): Problem decomposition and strategic planning
- **Researcher Agent** (`researcher_agent_v1`): Information gathering from the selected vector collection
- **Reasoner Agent** (`reasoner_agent_v1`): Logical reasoning and analysis
- **Synthesizer Agent** (`synthesizer_agent_v1`): Final answer synthesis

### 3.7 Using the A2A Chain in the Web UI

The Web UI Ask view provides an **A2A chain** mode that interacts with the CoT agents over A2A:

1. Open **Ask** and select **A2A chain**
2. Choose the collection and ask a question
3. Watch the trace orchestrate through all specialized agents over A2A:
   - Planner breaks down the query
   - Researcher gathers information for each step
   - Reasoner applies logical analysis
   - Synthesizer combines into the final answer
4. Inspect each step's output, source chunks and memory thread in the Trace and Sources panels


- Specialized agents are automatically registered on server startup
- All communication happens via A2A protocol (HTTP + JSON-RPC 2.0)

**Example Query Flow**:
```
User: "What is machine learning?"
  ↓ (A2A: agent.query → planner_agent_v1)
Planner: Creates 4 steps
  ↓ (A2A: agent.query → researcher_agent_v1) × 4
Researcher: Gathers info for each step
  ↓ (A2A: agent.query → reasoner_agent_v1) × 4
Reasoner: Analyzes each step
  ↓ (A2A: agent.query → synthesizer_agent_v1)
Synthesizer: Combines into final answer
  ↓
User: Receives comprehensive answer with sources
```

### 3.8 Benefits of A2A Integration

1. **Interoperability**: Seamless communication with other A2A-compliant agents
2. **Scalability**: Support for complex multi-agent workflows
3. **Standardization**: Industry-standard communication protocol
4. **Discovery**: Automatic agent and capability discovery
5. **Security**: Protocol support for authentication schemes (declared on the agent cards, not enforced by this application)
6. **Future-Proofing**: Compatibility with evolving agent ecosystems
7. **Distributed Processing**: Deployment design: each agent is addressed by its own ID and endpoint
8. **Load Balancing**: Deployment design: workload can be spread across servers once agents run separately

### 3.9 Configuration

**A2A Endpoint Configuration** (for a distributed deployment):

Edit `config.yaml` to specify agent endpoints (`AGENT_ENDPOINTS` is the documented form; the legacy flat keys `PLANNER_URL` etc. and `A2A_BASE_URL` are also honoured):

```yaml
AGENT_ENDPOINTS:
  planner_url: http://localhost:8000      # or remote server
  researcher_url: http://localhost:8000   # or remote server
  reasoner_url: http://localhost:8000     # or remote server
  synthesizer_url: http://localhost:8000  # or remote server
```

**Basic A2A functionality** requires no additional configuration. The system automatically:

- Initializes A2A handlers on startup
- Registers main RAG agent and specialized CoT agents
- Starts task management services
- Enables agent discovery
- Loads agent endpoint URLs from config

### 3.10 Troubleshooting

#### Common Issues

1. **Async Test Failures**: Ensure `pytest-asyncio` is installed
2. **Import Errors**: Verify all A2A modules are in the Python path
3. **Task Timeouts**: Check task manager configuration for long-running tasks

#### Debug Commands

```bash
# Check A2A health
curl -X GET http://localhost:8000/a2a/health

# View agent capabilities
curl -X GET http://localhost:8000/agent_card

# Test basic functionality
python -c "from a2a_models import A2ARequest; print('A2A models working')"
```

## 4. Agent Memory and the LangGraph CoT variant

Two optional layers sit on top of the classic flow. Both degrade gracefully:
if a package is missing or Oracle AI Database is unreachable, the app keeps
working exactly as before. A2A remains the external protocol either way.

### Oracle AI Agent Memory (`oracleagentmemory`)

`src/agent_memory.py` records **one memory thread per A2A task**
(`task_id` from `document.query` / `agent.query`, or generated): the user
query, the planner/reasoner turns and the final answer are stored with
`thread.add_messages(...)`, plus a short fact via `thread.add_memory(...)`.

The workbench generates a random `user_id` per browser tab session. Reloading
the tab preserves recall. API clients must supply a stable `user_id` for
cross-request recall; omitted IDs get a fresh scope per request. Use a unique
`task_id` per task, shared only across that task's agent calls. The Trace panel
shows **Thread** only after a successful Agent Memory write.

These IDs separate demo sessions, **not** authenticated users. Keep the demo
local. Before sharing it, enforce authentication and bind user and task IDs
to the authenticated principal on the server, or disable Agent Memory with
`AGENTIC_RAG_AGENT_MEMORY=0`.

Before planning, the app recalls finished tasks for the same `user_id`:

```python
from oracleagentmemory.apis.searchscope import SearchScope
results = memory.search(
    query, scope=SearchScope(user_id=user_id), record_types=["fact"]
)
```

Only a question and its final answer are recalled. Plans and reasoning stay in
the thread, because they are guesses. The Planner, Reasoner and Synthesizer all
receive the recalled tasks, with what the user said kept apart from what was
suggested to them.

This augments the raw-SQL `OraDBEventLogger` (which stays as the audit
trail) with semantic recall. Enabled by default when `oracleagentmemory`
is installed and the Oracle DB config in `config.yaml` works; set
`AGENTIC_RAG_AGENT_MEMORY=0` to disable. Embeddings use the in-database
`ALL_MINILM_L12_V2` model via `langchain-oracledb` when loaded, otherwise a
deterministic local hashing fallback (load the model with
`python -m src.load_model` for production recall). No LLM extraction is
used, so no extra model or API key is required. Responses gain additive
`task_id` / `memory_thread_id` / `recalled_memories` fields, on A2A
`document.query` results and on `POST /query` (together with
`reasoning_steps`, `plan`, `orchestration` and `checkpoint_backend`).

### LangGraph variant (`langgraph` + `langgraph-oracledb`)

`src/cot_graph.py` expresses the same four CoT agents as a LangGraph
`StateGraph` (`planner -> researcher -> reasoner -> synthesizer`), compiled
with an `OracleSaver` checkpointer and an `OracleStore` for cross-thread
task records, both in Oracle AI Database. A run is checkpointed under its
A2A `task_id`. Use `get_state` to inspect saved state. Sending another query
starts a new run; these endpoints do not automatically resume interrupted work:

```python
from langgraph_oracledb.checkpoint.oracle import OracleSaver
from langgraph_oracledb.store.oracle import OracleStore
graph = build_cot_graph(agents, checkpointer=OracleSaver(conn), store=OracleStore(conn))
config = {"configurable": {"thread_id": task_id}}
graph.invoke(state, config=config)
saved = graph.get_state(config)
```

Enable with `AGENTIC_RAG_LANGGRAPH=1`, `LocalRAGAgent(use_langgraph=True)`,
or per request (`use_langgraph` in `POST /query` and A2A `document.query`
params). The classic imperative CoT flow remains the default and is the
automatic fallback if LangGraph or the database is unavailable; responses
report which path ran in the `orchestration` field (`"classic"` or
`"langgraph"`). LangGraph results also carry `checkpoint_backend`: `"oracle"`
when `OracleSaver` is used, `"memory"` when it fell back to an in-memory
saver (nothing is persisted in that case). In both the classic and the
LangGraph flow the Researcher searches the PDF, Web and Repository
collections and its findings reach the Reasoner through one shared normaliser.


## Contributing

This project is open source. Please submit your contributions by forking this repository and submitting a pull request! Oracle appreciates any contributions that are made by the open source community.

## License

Copyright (c) 2024 Oracle and/or its affiliates.

Licensed under the Universal Permissive License (UPL), Version 1.0.

See [LICENSE](../LICENSE) for more details.

ORACLE AND ITS AFFILIATES DO NOT PROVIDE ANY WARRANTY WHATSOEVER, EXPRESS OR IMPLIED, FOR ANY SOFTWARE, MATERIAL OR CONTENT OF ANY KIND CONTAINED OR PRODUCED WITHIN THIS REPOSITORY, AND IN PARTICULAR SPECIFICALLY DISCLAIM ANY AND ALL IMPLIED WARRANTIES OF TITLE, NON-INFRINGEMENT, MERCHANTABILITY, AND FITNESS FOR A PARTICULAR PURPOSE. FURTHERMORE, ORACLE AND ITS AFFILIATES DO NOT REPRESENT THAT ANY CUSTOMARY SECURITY REVIEW HAS BEEN PERFORMED WITH RESPECT TO ANY SOFTWARE, MATERIAL OR CONTENT CONTAINED OR PRODUCED WITHIN THIS REPOSITORY. IN ADDITION, AND WITHOUT LIMITING THE FOREGOING, THIRD PARTIES MAY HAVE POSTED SOFTWARE, MATERIAL OR CONTENT TO THIS REPOSITORY WITHOUT ANY REVIEW. USE AT YOUR OWN RISK.