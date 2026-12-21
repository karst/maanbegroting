# Maanbegroting

Self-hosted personal finance app: bank transactions, automatic categories and subscription
detection, receipts and payslips, a monthly budget, and a Home Assistant integration.
Dutch and English.

> **Status: step 1.** The database, seeds and core services exist. There is no login, API or
> user interface yet; every `/api` route answers `401`.

## Run

```sh
cp .env.example .env
docker compose up -d --build
curl http://127.0.0.1:8080/healthz
```

Set `SEED_DEMO_DATA=true` in `.env` before the first start to load invented example data.

## Develop

Needs Python 3.13. The scan tests also need Tesseract with Dutch and English.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
uvicorn backend.main:create_app --factory --reload
```

## Layout

| Path | Contents |
| --- | --- |
| `backend/models.py` | Full database schema, all money in integer cents |
| `backend/seed.py` | Empty budget structure |
| `backend/seed_demo.py` | Invented example data, off by default |
| `backend/services/matcher.py` | Links transfers, PayPal and credit card settlements |
| `backend/services/subscription_detector.py` | Finds monthly, quarterly and yearly charges |
| `backend/services/doc_parser.py` | Reads receipts and payslips locally |
| `backend/api/`, `backend/providers/` | Step 2: endpoints and bank connections |
| `frontend/` | React app, for now only the translations |
| `custom_components/budget_sync/` | Home Assistant integration, placeholder |

## Privacy

The repository holds no personal data. Databases, uploads, imports, exports and `.env` are
ignored by git. Documents are read on your own machine.
