# Multi-Agent Research Assistant MVP

A Multi-Agent Research Assistant built with FastAPI, LangGraph, and Next.js.

## Setup Instructions

### Prerequisites
- Python 3.11+
- Node.js 18+

### 1. Environment Variables
Copy `.env.example` to `.env` in the root directory and add your Gemini API key:
```bash
cp .env.example .env
# Edit .env and add your GEMINI_API_KEY
```

### 2. Backend Setup
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
# Run the backend server
uvicorn main:app --reload
```

### 3. Frontend Setup
```bash
cd frontend
npm install
# Run the development server
npm run dev
```

### Usage
The easiest way to run the application is to use the `strt` script from the root directory:

```bash
./strt
```

This will automatically start both the FastAPI backend and the Next.js frontend concurrently.
Open [http://localhost:3000](http://localhost:3000) in your browser. Enter a research topic and watch the agents work!
