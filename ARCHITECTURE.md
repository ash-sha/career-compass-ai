# Architecture

Career Compass AI is a local recruitment MVP. The active application uses a universal reviewed SQLite database, a separate private profile store and a bounded page-aware Chroma index. The original notebooks and the archived FastAPI prototype retain the earlier implementation.

## Runtime boundaries

```mermaid
flowchart LR
    S[SSC API and TNPSC HTML] --> C[Source registry and pipeline]
    C --> R[(Reviewed recruitment SQLite)]
    C --> P[Verified page artifacts]
    P --> V[(Active Chroma index)]
    R --> E[Deterministic eligibility and ranking]
    R --> A[Structured answers and read-only tools]
    V --> A
    E --> A
    L[Local Ollama] <--> A
    U[(Private profiles and workspace)] --> E
    A --> H[Loopback FastAPI]
    E --> H
    U <--> H
    H <--> B[Existing browser dashboard]
```

## Data engineering

```mermaid
flowchart LR
    A[Discovery and common adapter rows] --> B[Bounded PDF download]
    B --> C[SHA-256 and storage reuse]
    C --> D[Poppler page processing]
    D --> E[Optional bounded OCR]
    E --> F[Classification]
    F --> G[Deterministic and optional local extraction]
    G --> H[Shape and evidence validation]
    H --> I[(SQLite drafts)]
    I --> J[Explicit manual review]
    J --> K[(SQLite selections and revision history)]
```

`pipeline/run_pipeline.py` records step outcomes, applies per-source locks and reuses cached processing and extraction artifacts. Downloaded bytes are reused by hash. Conditional remote requests reuse previous unchanged content. Scheduling exists, and both configured publishers are manual-only. The approved review import, separate from extraction, can select reviewed facts and link verified amendments.

## Recruitment data

```mermaid
erDiagram
    recruitment_sources ||--o{ collection_runs : records
    recruitment_sources ||--o{ source_listings : publishes
    source_listings ||--o{ listing_observations : observed_as
    collection_runs ||--o{ listing_observations : captures
    listing_observations ||--o{ source_attachments : observes
    document_contents ||--o{ source_attachments : identifies
    source_attachments ||--o{ recruitment_documents : associates
    recruitment_notifications ||--o{ recruitment_documents : uses
    recruitment_notifications ||--o{ advertised_posts : contains
    recruitment_documents ||--o{ recruitment_facts : supports
    advertised_posts ||--o{ recruitment_facts : scopes
    recruitment_facts ||--o{ fact_evidence : cites
    recruitment_facts ||--o{ fact_selections : reviews
    recruitment_documents o|--o{ recruitment_documents : amends
```

Physical pages live in checked page-artifact files. `fact_evidence.pdf_page` records their one-based page locator. Facts can have notice-wide scope or post scope. Review selections preserve the known-at clock, any established effective timestamp, and the historical value. A change to application status requires reviewed effective evidence. See the [data dictionary](DATA_DICTIONARY.md).

## Personalisation

```mermaid
flowchart LR
    P[Private local profile] --> D[Deterministic evidence-backed predicates]
    R[Reviewed source facts] --> D
    D --> E[Eligibility group and missing requirements]
    T[Current reviewed application status] --> G[Open grouping]
    E --> G
    F[Soft preferences] --> S[Ranking]
    G --> S
    S --> O[Reviewed opportunity cards]
```

Business logic lives in `personalisation/`. The browser capability is bound to a private profile on the server. Profile data lives outside model context. A ranking score changes presentation within a group. It cannot promote an uncertain eligibility result.

## RAG and agent

```mermaid
flowchart LR
    Q[Question and selected context] --> R[Deterministic router]
    R --> S[Reviewed SQL and personal tools]
    R --> K[Keyword or semantic page search]
    K --> C[Bounded public context]
    C --> M[Local Qwen extractive generation]
    M --> V[Validate source IDs and quotes]
    S --> A[Structured answer]
    V --> A
```

```mermaid
flowchart LR
    Q[Objective] --> M[Native Ollama selection]
    M --> V[Validate registry and arguments]
    V --> T[Execute read-only tool]
    T --> U[Bounded result and trace]
    U -->|Budget remains| M
    U -->|Stop or limit| A[Render trusted facts and citations]
    V -->|No useful result| F[Deterministic fallback]
```

`assistant_rag/` holds both approaches. Qwen supplies document quotations or tool choices. Python owns eligibility, source citations, status, deadlines and final agent claims.

## Frontend

```mermaid
sequenceDiagram
    participant Browser
    participant API as Local FastAPI
    participant Service as Existing service
    participant Store as SQLite or Chroma
    Browser->>API: Same-origin JSON request
    API->>Service: Validated arguments and bound session
    Service->>Store: Read reviewed data or write private workspace
    Store-->>Service: Result and source evidence
    Service-->>API: Structured response
    API-->>Browser: JSON or explicit error
    Browser->>Browser: Render text, evidence links and loading state
```

The API starts on loopback. Recruitment reads remain read-only. Profile, tracker and notification writes use the separate private database. Reminders refresh on explicit app activity, with no continuous delivery process started.
