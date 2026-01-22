Here is the updated App Specification with the new project name **"Cortex"**.

---

# App Specification: Cortex (Second Brain)

## Project Overview

**Project Name:** Cortex
**Description:**
A serverless, intelligent "Second Brain" system that uses AI to capture, classify, and retrieve information. It unifies a friction-free chat interface for capturing thoughts with a hybrid memory architecture—using spreadsheets for visual management and vector databases for deep semantic search.
**Target Users:**
Knowledge workers, researchers, and developers who need a reliable system to offload mental storage without friction.
**Key Value Proposition:**
Solves the "Write-Only Memory" problem. It ensures every captured thought is automatically organized, tagged, and retrievable via natural language, bridging the gap between fleeting notes and permanent knowledge.

## Technology Stack

### Frontend (Interfaces)

| Component | Technology | Description |
| --- | --- | --- |
| **Primary UI** | **Google Chat** | The ingress and retrieval interface (Mobile/Desktop). |
| **Admin UI** | **Google Sheets** | The visual database for editing metadata and viewing logs. |
| **Styling** | **Card Builder** | JSON-based UI layout for Chat widgets. |

### Backend (Infrastructure)

| Component | Technology | Description |
| --- | --- | --- |
| **Runtime** | **Cloud Run** | Serverless container hosting the Python Agent. |
| **Orchestrator** | **Vertex AI (ADK)** | Logic engine for routing, reasoning, and tool use. |
| **LLM** | **Gemini 2.0 Flash** | Fast reasoning model for classification and summary. |
| **Embeddings** | **Vertex AI (Gecko)** | `text-embedding-004` for vector generation. |
| **Multimodal** | **Gemini 1.5 Flash** | Processing images and PDF attachments. |

### Database

| Component | Technology | Description |
| --- | --- | --- |
| **Vector DB** | **Firestore** | Stores text chunks + Vector Embeddings. |
| **Visual Index** | **Google Sheets** | Stores metadata, IDs, and Audit Logs. |
| **File Store** | **Cloud Storage** | Stores raw binary files (Images, PDFs). |

### Authentication

* **Workspace Auth:** Native integration via Chat interface.
* **IAM:** Service Accounts for backend inter-service communication.

### Environment Setup

* Cloud Project created with Billing enabled.
* APIs Enabled: Vertex AI, Firestore, Sheets, Chat, Cloud Storage, Cloud Build.
* **Environment Variables:**
* `PROJECT_ID`
* `SHEET_ID`
* `GCS_BUCKET_NAME`
* `LOGGING_LEVEL`



---

## Core Features

### 1. Frictionless Capture (Ingress)

* **Text Capture:** Users type raw thoughts into the Chat interface.
* **File Capture:** Users upload images or PDFs; system auto-extracts content.
* **Audio Capture:** Users send voice notes; system uses AI to transcribe.

### 2. Intelligent Sorting (The Router)

* **Automatic Classification:** AI categorizes inputs into *Projects, Tasks, Reference,* or *Journal*.
* **Entity Extraction:** Auto-detects dates, stakeholders, and urgency.
* **The Bouncer:** Rejects low-confidence inputs (Score < 0.7) and asks for clarification.

### 3. Hybrid Memory (Storage)

* **Visual Indexing:** Writes clean metadata rows to Sheets for sorting/filtering.
* **Semantic Storage:** Writes vectors to Firestore for "fuzzy" search.
* **Audit Trail:** Logs every decision (Success/Fail) to a `_System_Logs` tab.

### 4. Semantic Retrieval (Recall)

* **Q&A:** User asks "What did I learn about X?"; System queries vectors and synthesizes an answer.
* **Multi-turn Context:** Agent remembers previous questions in the current thread.

---

## Database Schema

### 1. Firestore (Collection: `memories`)

*The "Deep Brain" - Optimized for AI Search*

| Key | Type | Description |
| --- | --- | --- |
| `id` | STRING (UUID) | Unique identifier (Matches Sheet ID). |
| `text_chunk` | STRING | The actual content (or chunk of content). |
| `embedding` | VECTOR | 768-dimensional float array. |
| `created_at` | TIMESTAMP | Creation time. |
| `metadata` | MAP | `{ type: "Task", confidence: 0.98, source: "chat" }` |
| `gcs_uri` | STRING | (Optional) Link to raw file in Cloud Storage. |

### 2. Google Sheets (Tab: `Master_Index`)

*The "Visual Brain" - Optimized for Human Admin*

| Column | Type | Description |
| --- | --- | --- |
| **A: ID** | STRING | Link to Firestore (`cortex_123`). |
| **B: Date** | DATE | Timestamp of capture. |
| **C: Type** | ENUM | [Task, Project, Idea, Journal]. |
| **D: Preview** | STRING | First 50 chars of content. |
| **E: Status** | ENUM | [Pending, Done, Archived]. |
| **F: Link** | HYPERLINK | URL to raw file (if applicable). |

### 3. Google Sheets (Tab: `_System_Logs`)

*The "Receipt" - Optimized for Trust*

| Column | Type | Description |
| --- | --- | --- |
| **Timestamp** | DATETIME | When the log occurred. |
| **Input** | STRING | User's raw text. |
| **Action** | STRING | "Saved to Projects" or "Asked for Clarity". |
| **Confidence** | FLOAT | 0.00 to 1.00 score. |
| **Latency** | INTEGER | Processing time in ms. |

---

## API Endpoints (Agent Functions)

*Note: Since this is an Agentic architecture, "Endpoints" are actually **Tool Definitions** callable by the LLM.*

### Ingress

| Method | Endpoint | Description |
| --- | --- | --- |
| **POST** | `https://[region]-[project].cloudfunctions.net/chat_ingress` | Webhook receiver for Chat events. |

### Internal Tools (Python Functions)

#### Resource 1: Memory Operations

| Function | Parameters | Description |
| --- | --- | --- |
| `save_memory` | `text`, `category`, `status` | Generates vector, saves to Firestore, appends to Sheets. |
| `search_memory` | `query_text`, `limit` | Embeds query, performs k-NN search on Firestore. |

#### Resource 2: File Operations

| Function | Parameters | Description |
| --- | --- | --- |
| `process_attachment` | `file_bytes`, `mime_type` | Uploads to GCS, calls Gemini Vision to extract text. |

#### Resource 3: User Interaction

| Function | Parameters | Description |
| --- | --- | --- |
| `ask_user` | `question_text` | Returns an interactive card to Chat requesting details. |

---

## UI Layout

**Interface 1: Chat Interface (The User View)**

```text
┌─────────────────────────────────────────────────────────┐
│  🧠 Cortex Bot                                          │
├─────────────────────────────────────────────────────────┤
│ [User]: Remind me to call Sarah about the Q1 report.    │
│                                                         │
│ [Bot]:                                                  │
│ ┌───────────────────────────────────────────────────┐   │
│ │  ✅ Saved to Tasks                                │   │
│ ├───────────────────────────────────────────────────┤   │
│ │  • Context: Q1 Report                             │   │
│ │  • Priority: Medium (Inferred)                    │   │
│ └───────────────────────────────────────────────────┘   │
│                                                         │
└─────────────────────────────────────────────────────────┘

```

**Interface 2: Sheets Database (The Admin View)**

```text
┌─────────────────────────────────────────────────────────┐
│  Master_Index  |  Projects  |  _System_Logs             │
├──────┬────────────┬──────────┬──────────────────────────┤
│ ID   │ Date       │ Type     │ Preview                  │
├──────┼────────────┼──────────┼──────────────────────────┤
│ c_01 │ 2026-01-21 │ Task     │ Call Sarah re: Q1...     │
│ c_02 │ 2026-01-21 │ Idea     │ Biology vs Software...   │
└──────┴────────────┴──────────┴──────────────────────────┘

```

---

## Key User Flows

### Flow 1: Capture & File (Success)

1. **User** sends: "Meeting with John was good. He agreed to the $5k budget."
2. **System** (Agent) thinks: *Contains entity 'John', '$5k'. Sentiment positive. Category: Project Update.*
3. **System** embeds text, saves to Firestore, adds row to 'Projects' Sheet.
4. **System** replies: "✅ Logged to **Projects**. Added tag `$5k`."

### Flow 2: Ambiguity (The Bouncer)

1. **User** sends: "Blueberries."
2. **System** (Agent) thinks: *Confidence 0.2. Could be grocery list, could be a metaphor.*
3. **System** replies: "🤷‍♂️ I'm not sure where to put this. Is it a **Task** (buy them) or a **Note**?"
4. **User** replies: "Task."
5. **System** saves to 'Tasks' Sheet.

### Flow 3: Semantic Retrieval (Deep Dive)

1. **User** sends: "What have I agreed to regarding budgets recently?"
2. **System** generates embedding for "agreed budgets".
3. **System** queries Firestore -> Finds "John agreed to $5k" note.
4. **System** synthesizes: "You agreed to a $5k budget with John on Jan 21st."

---

## Implementation Steps

### Phase 1: Foundation (Infrastructure)

**Estimated Time:** 2 Hours

* [ ] Create Cloud Project & Enable APIs.
* [ ] Create Firestore Database (Native Mode).
* [ ] Create Sheet & `_System_Logs` tab.
* [ ] Set up Cloud Run "Hello World" service.

### Phase 2: Core Intelligence

**Estimated Time:** 4 Hours

* [ ] Implement `agent.py` with Vertex AI SDK.
* [ ] Define System Prompt and Categorization logic.
* [ ] Build `save_to_sheets` and `save_to_firestore` tools.
* [ ] Connect Chat API to Cloud Run endpoint.

### Phase 3: Multimodal & Search

**Estimated Time:** 4 Hours

* [ ] Set up Storage Bucket.
* [ ] Implement `handle_attachment` using Vision models.
* [ ] Implement `search_memory` vector retrieval logic.

### Phase 4: Polish

**Estimated Time:** 2 Hours

* [ ] Design nice JSON Cards for Chat responses.
* [ ] Add Error Handling (e.g., if API is down).
* [ ] Optimize Dockerfile for faster cold starts.

---

## Success Criteria

**Functionality**

* [ ] Chat captures appear in Sheets within 5 seconds.
* [ ] "Fuzzy" questions retrieve correct documents from Firestore.
* [ ] Images are correctly described and searchable by text.

**User Experience**

* [ ] Zero friction: No "login" required (handled by Workspace).
* [ ] Trust: Every action gets a visual receipt (Checkmark or Error).

**Non-Functional Requirements**

* **Cost:** <$1.00/month for personal use.
* **Latency:** Simple capture < 3s. Retrieval < 8s.
* **Security:** Data never leaves user's Cloud Project.

## Appendix

**Glossary**

* **ADK:** Agent Development Kit.
* **Vector Embedding:** Converting text into a list of numbers to measure "meaning."
* **Ingress:** The entry point of data into the system.

**References**

* [Cloud Run Documentation](https://cloud.google.com/run/docs)
* [Vertex AI Agent Builder](https://cloud.google.com/products/agent-builder)
* [Chat API Cards](https://developers.google.com/chat/api/guides/message-formats/cards)