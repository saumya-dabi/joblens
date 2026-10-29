# JobLens Product Requirements Document (PRD v1)

## 1. Overview & Vision
JobLens is a public job platform that syncs listings from global job boards, ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters) and user feeds, ranking them against an uploaded resume with explainable, evidence-backed fit scores.

## 2. Core Features & Scope
1. **Global Job Index (P2)**: Aggregated feeds from Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas, The Muse, and direct ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters), deduplicated and fresh.
2. **Resume & Profile Engine (P3)**: Upload resume (PDF/TXT), parse structured profile (skills, experience, seniority, domain), and set target preferences (roles, comp, location).
3. **Evidence-Backed Fit Scoring (P4)**: Multi-factor retrieval (BM25 + vector/embeddings) + deterministic scoring + LLM explainable rerank.
4. **Interactive Web App (P5)**: Clean responsive UI (FastAPI + Jinja + Tailwind/HTMX), upload, search/feed, job detail, save and track.
5. **Accounts & Sync (P6)**: OAuth sign-in (Google, GitHub), paste any job URL, and email alert ingestion.
6. **Deployment (P7)**: Production-ready on Vercel (`https://getjoblens.vercel.app`) backed by VM storage/API.

## 3. Technology Stack (DR-007)
- **Backend**: Python 3.11+, FastAPI, SQLite (with WAL mode and FTS5 full-text search).
- **Frontend**: Server-rendered Jinja2 templates, Tailwind CSS (via CDN), HTMX for dynamic interactions.
- **Storage**: SQLite database (`data/joblens.db`), lightweight and zero-config for $0 infrastructure.
- **Hosting**: Vercel (`https://getjoblens.vercel.app`) frontend/proxy, API backend hosted on Oracle Cloud A1 free-tier VM.
