# Phase 1 Setup Guide: Document Ingestion Pipeline

## Overview

Phase 1 establishes the **foundation** of IskolarChat - the complete document ingestion pipeline that converts PDFs into searchable vector embeddings.

```
PDF Input → Text Extraction → Chunking → Embeddings → Qdrant Storage
```

## Prerequisites

### 1. API Keys & Accounts

**Cohere API** (Free Tier: 1,000 calls/month)

- Sign up: https://cohere.com
- Get API key from dashboard
- Enough for testing with ~50-100 documents

**Qdrant Cloud** (Free Tier: 1GB storage)

- Sign up: https://cloud.qdrant.io
- Create a free cluster
- Copy URL and API key

**Groq API** (For Phase 3 LLM)

- Sign up: https://console.groq.com
- Get API key for DeepSeek R1 access

### 2. System Requirements

- Python 3.10 or higher
- 2GB RAM minimum
- 500MB disk space

## Installation Steps

### Step 1: Set Up Python Environment

```bash
# Navigate to project
cd IskolarChat

# Create virtual environment
python -m venv venv

# Activate it
# On Windows:
venv\Scripts\activate
# On macOS/Linux:
source venv/bin/activate

# Verify activation
python --version  # Should show Python 3.10+
```

### Step 2: Install Dependencies

```bash
cd backend

# Install all Phase 1 dependencies
pip install -r requirements.txt

# Verify installation
python -c "import pymupdf, cohere, qdrant_client; print('✅ All dependencies installed')"
```

### Step 3: Configure Environment

```bash
# Copy the example env file
cp .env.example .env

# Edit .env file with your credentials
# On Windows (in PowerShell):
notepad .env
# On macOS/Linux:
nano .env
```

Add your API keys:

```
COHERE_API_KEY=your-cohere-api-key
QDRANT_URL=https://your-cluster.qdrant.io
QDRANT_API_KEY=your-qdrant-api-key
GROQ_API_KEY=your-groq-api-key
```

### Step 4: Test the Setup

```bash
# Navigate to backend directory
cd backend

# Run unit tests
pytest ../tests/unit/test_document_ingestion.py -v

# Expected output:
# test_chunk_empty_text PASSED
# test_chunk_single_short_text PASSED
# etc.
```

## Components Overview

### 1. PDF Extractor (`document_ingestion/pdf_extractor.py`)

Extracts text and images from PDF files.

```python
from backend.document_ingestion.pdf_extractor import PDFExtractor

extractor = PDFExtractor()

# Extract text
pages = extractor.extract_text("document.pdf")
# Returns: [{"page_num": 1, "text": "...", "file_path": "..."}]

# Extract images
images = extractor.extract_images("document.pdf", output_dir="./images")
```

**Key Features:**

- Preserves page numbers
- Handles multi-page documents
- Extracts embedded images
- Robust error handling

### 2. Text Chunker (`document_ingestion/chunker.py`)

Splits text into semantic chunks with overlap.

```python
from backend.document_ingestion.chunker import TextChunker

chunker = TextChunker(chunk_size=512, overlap=50)

# Chunk single text
chunks = chunker.chunk_text("Long document text...",
                            metadata={"page_num": 1})
# Returns: [{"content": "...", "chunk_index": 0, ...}]

# Chunk multiple pages
pages = [{"page_num": 1, "text": "..."}, ...]
all_chunks = chunker.chunk_pages(pages)
```

**Chunking Strategy:**

- Fixed-size chunks (512 tokens ≈ 2,048 chars)
- 50-token overlap for context continuity
- Smart sentence/paragraph boundaries
- Minimum chunk size filtering

### 3. Cohere Embedder (`document_ingestion/embedder.py`)

Generates semantic embeddings using Cohere Embed v3.

```python
from backend.document_ingestion.embedder import CohereEmbedder

embedder = CohereEmbedder()

# Embed single text
embedding = embedder.embed_text("Sample text")
# Returns: [1024-dimensional float vector]

# Embed multiple chunks
chunks_with_embeddings = embedder.embed_chunks(chunks)
# Adds "embedding" key to each chunk

# Embed query (uses different input type)
query_embedding = embedder.embed_query("What is...?")
```

**Key Features:**

- Uses Cohere Embed v3 (1024-dimensional)
- Different input types for documents vs queries
- Batch processing for efficiency
- Automatic error handling

### 4. Qdrant Vector Store (`document_ingestion/qdrant_store.py`)

Stores and retrieves embeddings from Qdrant Cloud.

```python
from backend.document_ingestion.qdrant_store import QdrantStore

store = QdrantStore()

# Create collection (automatic on first use)
store.create_collection()

# Insert embedded chunks
store.insert_chunks(embedded_chunks)

# Search
results = store.search(query_embedding, top_k=5)
# Returns: [{"id": 1, "score": 0.95, "content": "...", ...}]

# Get collection info
info = store.get_collection_info()
# Returns: {"name": "...", "points_count": 1000, ...}
```

**Features:**

- Automatic collection creation
- Cosine distance similarity
- Metadata preservation
- Efficient batch operations

### 5. Complete Pipeline (`main.py`)

End-to-end orchestration of all components.

```python
from backend.main import IngestionPipeline

# Initialize pipeline
pipeline = IngestionPipeline()

# Ingest a PDF
result = pipeline.ingest_pdf("sample.pdf")
# Output:
# {
#   "success": True,
#   "pages": 10,
#   "chunks": 47,
#   "collection_info": {"points_count": 47, ...}
# }

# Search ingested documents
results = pipeline.search("What is the main topic?", top_k=5)
```

## Workflow Example

### Complete Ingestion Process

```python
from backend.main import IngestionPipeline

# 1. Create pipeline
pipeline = IngestionPipeline()

# 2. Ingest a document
result = pipeline.ingest_pdf("./data/documents/course_materials.pdf")
print(f"Ingested {result['chunks']} chunks")

# 3. Search the document
query = "What are the key concepts?"
search_results = pipeline.search(query, top_k=3)

# 4. Display results
for i, result in enumerate(search_results, 1):
    print(f"\n{i}. Relevance: {result['score']:.2%}")
    print(f"   From Page: {result['page_num']}")
    print(f"   Content: {result['content'][:200]}...")
```

### Output Example

```
Ingested 47 chunks
Collection: iskolar_documents
Points stored: 47

1. Relevance: 95.32%
   From Page: 3
   Content: "The key concepts covered in this module include..."

2. Relevance: 89.14%
   From Page: 5
   Content: "Building on these concepts, we explore..."

3. Relevance: 82.67%
   From Page: 7
   Content: "Advanced applications of these concepts..."
```

## Configuration Reference

### Chunking Settings (`config/settings.py`)

```python
CHUNK_SIZE = 512           # Tokens (≈ 2,048 characters)
CHUNK_OVERLAP = 50         # Tokens for context continuity
MIN_CHUNK_SIZE = 100       # Filter tiny chunks
```

### Embedding Settings

```python
EMBEDDING_MODEL = "embed-english-v3.0"
EMBEDDING_DIMENSION = 1024
```

### Qdrant Settings

```python
QDRANT_COLLECTION_NAME = "iskolar_documents"
# Uses cosine similarity for retrieval
```

## File Size & Cost Estimates

### Processing Capacity

| Document Size | Chunks | Cohere Calls | Time | Cost |
| ------------- | ------ | ------------ | ---- | ---- |
| 10 pages      | 20     | 20           | 10s  | $0   |
| 50 pages      | 100    | 100          | 1m   | $0   |
| 100 pages     | 200    | 200          | 2m   | $0   |

**Free Tier Limits:**

- Cohere: 1,000 API calls/month = ~50-100 average documents
- Qdrant: 1GB storage ≈ 20,000-50,000 vectors

## Troubleshooting

### Issue: "No such file or directory: .env"

```bash
# Copy example file
cp .env.example .env
# Edit with your keys
```

### Issue: "COHERE_API_KEY not found"

```bash
# Verify .env is in backend directory
ls -la backend/.env

# Check key is set
grep COHERE_API_KEY backend/.env
```

### Issue: "Connection refused" to Qdrant

```bash
# Verify Qdrant Cloud URL
# Check API key has correct permissions
# Ensure cluster is running on Qdrant dashboard
```

### Issue: PyMuPDF import error

```bash
# Reinstall with specific version
pip install --upgrade pymupdf==1.23.8
```

## Next Steps

✅ Phase 1 Complete: Document ingestion working
🔄 Phase 2: Build retrieval layer (BM25, semantic search, RRF fusion)
⏳ Phase 3: Implement RAG agent with LangGraph
⏳ Phase 4: FastAPI backend & React frontend
⏳ Phase 5: Evaluation with RAGAS

## Testing Your Setup

```bash
# 1. Create a test PDF (or use an existing one)
# Place in: data/documents/test.pdf

# 2. Run the pipeline
cd backend
python main.py

# 3. Check results
# Look for success message and chunk counts
# Verify collection in Qdrant dashboard
```

## Resources

- [Cohere Documentation](https://docs.cohere.com/)
- [Qdrant Documentation](https://qdrant.tech/documentation/)
- [PyMuPDF Documentation](https://pymupdf.io/)
- [LangChain Integration](https://python.langchain.com/)

---

**Status**: ✅ Phase 1 Complete | Ready for Phase 2
