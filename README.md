# AgriDiag 🌿

> **AI-Powered Plant Disease Diagnosis & Agricultural Knowledge Platform**

AgriDiag helps farmers, agriculturists, and agricultural scientists rapidly identify plant diseases from leaf images using a local Hugging Face CNN model, manage diagnosis history, browse a plant/disease knowledge base, and get agriculture-only guidance from a Gemini-powered AI assistant.

---

## 🏗️ Architecture

```
React Frontend (Vite + Firebase Auth)
        │
        ▼ REST / HTTPS
FastAPI Backend (Python 3.11)  ←  JWT + Firebase Auth + Diagnosis + Gemini AI Chat
        │
   ┌────┼───────────────┐
   ▼    ▼               ▼
PostgreSQL   Hugging Face CNN   Google Gemini API
```

---

## 🛠️ Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React 18 + Vite, React Router v6, `react-markdown`, Axios |
| Styling | Vanilla CSS with custom design system |
| Auth | Dual Auth: JWT (`python-jose` + `passlib[bcrypt]`) + Firebase Authentication (Google Sign-In) |
| Backend | Python 3.11 + FastAPI |
| Database | PostgreSQL + SQLAlchemy (async / `asyncpg`) |
| ML Inference | Hugging Face Transformers + PyTorch (local CNN model) |
| AI Assistant | Google Gemini API (`google-genai`, `gemini-2.5-flash`) with domain guardrails & RAG |
| Image Processing | Pillow |

---

## 📁 Project Structure

```
AgriDiag/
├── src/                        # React + Vite frontend
│   ├── components/             # Navbar, Footer, ProtectedRoute, PublicOnlyRoute, GoogleSignInButton
│   ├── context/                # AuthContext (3-state: loading, authenticated, unauthenticated)
│   ├── pages/                  # Home, Login, Register, SelectRole, Dashboard, Diagnose, Results, History, PlantDatabase, LiveChat, FAQ, Blog, Feedback, DirectModel
│   └── services/               # Axios API client, Firebase client SDK, role routing, error/form helpers
├── server/                     # FastAPI backend
│   ├── app/
│   │   ├── main.py             # FastAPI entry point & lifespan
│   │   ├── config.py           # Pydantic settings (.env)
│   │   ├── database.py         # Async SQLAlchemy init, schema updates, auto-seed
│   │   ├── errors.py           # Structured error codes & handlers
│   │   ├── models/             # User, Diagnosis, Plant, Disease, Feedback, ChatMessage
│   │   ├── routers/            # auth, chat, diagnosis, history, plants, feedback
│   │   ├── services/           # auth_service, firebase_service, chat_service, chat_knowledge, diagnosis_service
│   │   └── ml/                 # Local Hugging Face inference, preprocessing & model weights
│   ├── tests/                  # Backend unit tests (unittest)
│   ├── seed.py                 # Idempotent Plant & Disease database seeder
│   ├── Dockerfile              # Production container (Python 3.11 + CPU PyTorch)
│   ├── railway.toml            # Optional Railway config
│   └── requirements.txt
├── compose.yaml                # Local PostgreSQL Docker Compose setup
├── render.yaml                 # Render Blueprint (FastAPI Docker service + PostgreSQL)
├── vercel.json                 # Vercel SPA rewrites + /api & /uploads proxy
├── .env.example                # Environment variable template
├── package.json
├── vite.config.js
└── README.md
```

---

## 🚀 Getting Started

### Prerequisites
- Node.js 18+
- Python 3.11+
- PostgreSQL 14+ (or Docker Desktop)
- Firebase project (with Google Sign-In enabled)
- Google Gemini API key (free tier via Google AI Studio)

### 1. Environment Configuration
Copy `.env.example` to `.env` in the repository root and configure:
- `DATABASE_URL` (defaults to the local Docker Compose PostgreSQL URL)
- `SECRET_KEY` (JWT signing secret)
- `HF_MODEL_NAME=app/ml/models/plant-disease-model`
- `FIREBASE_PROJECT_ID` and `VITE_FIREBASE_*` (from your Firebase Web App config)
- `GEMINI_API_KEY` and `GEMINI_MODEL=gemini-2.5-flash`

### 2. Database & Backend Setup

Start local PostgreSQL from the repository root:

```bash
docker compose up -d db
```

Install Python dependencies and run the FastAPI server from `server/`:

```bash
cd server
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt

# Optional: seed manually (startup also seeds automatically if tables are empty)
python seed.py

# Run the development server
uvicorn app.main:app --reload --port 8000
```

API docs available at: http://localhost:8000/docs

### 3. Frontend Setup

From the repository root:

```bash
npm install
npm run dev
```

Frontend available at: http://localhost:5173

### 4. Running Tests

```bash
# Backend unit tests (from server/)
python -m unittest discover -s tests -v

# Frontend production build (from repo root)
npm run build
```

---

## 🔐 Authentication & User Roles

AgriDiag supports **both** traditional Email/Password accounts and **Google Sign-In (Firebase)** without duplicating accounts:
- **Public-only route guard**: Authenticated users visiting `/login` or `/register` are automatically redirected to their role-specific dashboard.
- **New Google users**: Redirected to `/select-role` to choose `FARMER`, `AGRICULTURIST`, or `SCIENTIST` once (never defaulted to `FARMER`, and immutable once assigned).
- **Account linking**: If a Google user's email matches an existing local account, AgriDiag requires verifying the existing password (`/api/auth/firebase/link-account`) rather than silently merging accounts.

| Role | Dashboard Route | Capabilities |
|------|----------------|-------------|
| **FARMER** | `/dashboard/farmer` | Diagnosis, History, Plant Library, Gemini AI Chat (simple step-by-step guidance), FAQ, Feedback, Field Journal, Direct Model |
| **AGRICULTURIST** | `/dashboard/agriculturist` | All core features + technical crop, soil, and nutrient management guidance |
| **SCIENTIST** | `/dashboard/scientist` | All core features + scientific, research-oriented AI guidance |

---

## 🤖 Gemini AI Agricultural Assistant

Live Chat (`/chat`) uses Google Gemini (`gemini-2.5-flash`) exclusively through the FastAPI backend (`/api/chat/*`):
- **Strict domain guardrails**: Multi-layer input validation (blocks prompt injection, system-prompt extraction, role-override attempts, and off-topic queries), strict system instructions, and output leak checks.
- **Role-aware responses**: Adapts tone and depth based on the authenticated user's database role.
- **Application & DB RAG**: Retrieves relevant AgriDiag feature docs and matching `Plant`/`Disease` records from PostgreSQL as untrusted reference context.
- **Free-tier optimization & security**: Per-user sliding-window rate limiting, 1,000-character message limit, concise 10-message context window, graceful HTTP `429` quota handling, and PostgreSQL chat history persistence.

---

## 🤗 Hugging Face Model

AgriDiag loads the Transformers CNN model exclusively from a local directory (`HF_MODEL_NAME`, e.g. `app/ml/models/plant-disease-model` relative to `server/`). The directory must contain `config.json`, `preprocessor_config.json`, and `model.safetensors`.

---

## 📊 API Reference

### Authentication
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/auth/register` | Register new email/password user and get JWT |
| POST | `/api/auth/login` | Login with email/password and get JWT |
| POST | `/api/auth/firebase` | Verify Firebase ID token and login/register |
| POST | `/api/auth/firebase/link-account` | Link Google account after verifying local password |
| POST | `/api/auth/firebase/link` | Link Google account for an authenticated user |
| POST | `/api/auth/select-role` | One-time role selection (`FARMER`, `AGRICULTURIST`, `SCIENTIST`) |
| POST | `/api/auth/logout` | Logout |
| GET | `/api/auth/me` | Get current user info |

### Live Chat (Gemini AI)
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/chat/history` | Get user's saved chat history |
| POST | `/api/chat/message` | Send a message to the agricultural AI assistant |
| DELETE | `/api/chat/history` | Clear user's chat history |

### Diagnosis
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/diagnosis/predict` | Upload leaf image and get CNN diagnosis |
| GET | `/api/diagnosis/{id}` | Get diagnosis by ID |
| DELETE | `/api/diagnosis/{id}` | Delete a diagnosis |

### History
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/history` | Get user's diagnosis history |
| GET | `/api/history/search` | Search history |
| DELETE | `/api/history/{id}` | Delete history record |

### Plants & Diseases
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/plants/` | List all plants |
| GET | `/api/plants/{id}` | Get plant details |
| GET | `/api/plants/search?q=` | Search plants |
| GET | `/api/plants/diseases/all` | List all diseases |
| GET | `/api/plants/diseases/{id}` | Get disease details |

### Feedback
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/feedback/` | Submit feedback |
| GET | `/api/feedback/my` | Get user's feedback |

---

## 🌐 Deployment

| Service | Provider | Live URL / Config |
|---------|----------|-------------------|
| Frontend | Vercel | https://agridiag-ruby.vercel.app ([vercel.json](vercel.json)) |
| Backend (FastAPI) | Render | https://agridiag-api.onrender.com ([render.yaml](render.yaml), [server/Dockerfile](server/Dockerfile)) |
| Database | Render PostgreSQL | Managed `agridiag-db` in [render.yaml](render.yaml) |

---

## ⚠️ Disclaimer

AI-assisted diagnosis and chat guidance are intended for informational and early-detection purposes only. For uncertain or severe crop issues, or before applying chemical treatments, consult a qualified agricultural professional.

---

## 📄 License

MIT License — see LICENSE file for details.
