# IskolarChat - Project Structure

```
IskolarChat/
├── backend/
│   ├── config/
│   │   ├── __init__.py
│   │   ├── settings.py          # API keys, model configs
│   │   └── constants.py         # Chunk size, overlap, etc.
│   ├── document_ingestion/
│   │   ├── __init__.py
│   │   ├── pdf_extractor.py     # PyMuPDF text & image extraction
│   │   ├── chunker.py           # Semantic chunking logic
│   │   ├── embedder.py          # Cohere Embed v3 integration
│   │   └── qdrant_store.py      # Qdrant vector DB operations
│   ├── retrieval/
│   │   ├── __init__.py
│   │   ├── bm25_retriever.py    # BM25 keyword search
│   │   ├── semantic_retriever.py# Qdrant semantic search
│   │   └── fusion.py            # RRF merging logic
│   ├── agents/
│   │   ├── __init__.py
│   │   └── rag_agent.py         # LangGraph agentic workflow
│   ├── llm/
│   │   ├── __init__.py
│   │   └── deepseek_client.py   # DeepSeek R1 via Groq
│   ├── multimodal/
│   │   ├── __init__.py
│   │   └── image_processor.py   # Moondream image extraction
│   ├── api/
│   │   ├── __init__.py
│   │   ├── main.py              # FastAPI app
│   │   └── routes/
│   │       ├── __init__.py
│   │       ├── chat.py          # Chat endpoints
│   │       └── documents.py     # Document ingestion endpoints
│   ├── utils/
│   │   ├── __init__.py
│   │   └── logger.py            # Logging setup
│   ├── requirements.txt
│   ├── .env.example
│   └── main.py                  # Entry point for testing
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── ChatInterface.jsx
│   │   │   └── DocumentUpload.jsx
│   │   ├── pages/
│   │   │   ├── StudentChat.jsx
│   │   │   └── AdminDashboard.jsx
│   │   ├── services/
│   │   │   └── api.js
│   │   └── App.jsx
│   ├── package.json
│   └── .env.example
├── docs/
│   ├── ARCHITECTURE.md          # System design
│   ├── PHASE1_SETUP.md          # Phase 1 detailed guide
│   └── API_REFERENCE.md         # API endpoints
├── tests/
│   ├── unit/
│   ├── integration/
│   └── conftest.py
├── data/
│   ├── documents/               # PDF storage
│   ├── embeddings/              # Local embedding cache (optional)
│   └── logs/
├── .gitignore
├── README.md
└── docker-compose.yml           # For local dev (Qdrant container)
```
