# Maanbegroting

Self-hosted personal finance app: bank transactions, automatic categories and subscription
detection, receipts and payslips, a monthly budget, and a Home Assistant integration.
Dutch and English.

> The app is usable. Importing your own budget file is still to come.

## Run

You only need the compose file and a `.env`, not the rest of the code. GitHub builds the image
for Intel/AMD and ARM.

```sh
mkdir -p ~/docker/maanbegroting && cd ~/docker/maanbegroting
curl -fsSLO https://raw.githubusercontent.com/karst/maanbegroting/main/docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/karst/maanbegroting/main/.env.example -o .env
sed -i "s|^APP_SECRET_KEY=$|APP_SECRET_KEY=$(openssl rand -hex 32)|" .env
docker compose up -d
curl http://127.0.0.1:8746/healthz
```

Then open the address in your browser and choose a password. Browsers only keep the login over
HTTPS or on `localhost`, so from another device you need an HTTPS reverse proxy, or a tunnel:
`ssh -L 8746:127.0.0.1:8746 you@server` and then <http://localhost:8746>.

Update with `docker compose pull && docker compose up -d`. Your data is in the `app_data`
volume and is kept.

Set `SEED_DEMO_DATA=true` before the first start to load invented example data. If you ran the
very first version, remove its empty database once with `docker compose down --volumes`.

Do the first-run setup right after starting: until then, whoever opens the app first owns it.

## Connect a bank

Uses [Enable Banking](https://enablebanking.com) in its free mode for your own accounts.

The app guides you through it under **Accounts**, one step at a time. All it needs on the server
is an `https` address in `PUBLIC_BASE_URL`. You upload the key file from Enable Banking in the
app, which stores it encrypted.

To keep the key out of the database, put it in `secrets/enable_banking.pem` (`chmod 644`) and
the application ID in `.env` as `ENABLE_BANKING_APP_ID` instead. Those come first.

The consent ends after at most 180 days and is renewed the same way as connecting. New
transactions are fetched three times a day.

## Home Assistant

Needs Home Assistant 2026.11 or newer and an `https` address in `PUBLIC_BASE_URL`.

1. In Home Assistant: **Settings**, **Marketplace**, **Add from link**, and paste
   `https://github.com/karst/maanbegroting`. Install it, and restart when it asks for that.
2. In **Settings**, **Devices & services**, Maanbegroting waits under *Discovered*. If not, use
   **Add integration**.
3. Type the code that the app shows under **Accounts**, **Home Assistant**.

You get:

- the app as a panel, only for the administrators you pick;
- totals as sensors: no names, account numbers or transactions;
- a forecast of what energy and water will cost this contract year, from the meters in your
  energy dashboard.

Home Assistant contacts the app, never the other way around. It gets its own secret, and the
panel gets sessions of 15 minutes. Disconnecting, in the app or in Home Assistant, ends all of
that at once. Changing access or the bank connection is not possible from the panel.

It is found by itself because of the `discovery` service in the compose file, which announces
`PUBLIC_BASE_URL` on your network and nothing else. This works on the same machine or the same
network, when Home Assistant runs on the network of its machine, as it normally does.

## Develop

Needs Python 3.13. The scan tests also need Tesseract with Dutch and English.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
export APP_SECRET_KEY=$(openssl rand -hex 32)
uvicorn backend.main:create_app --factory --reload
```

The website, in a second terminal (Node 22). It passes `/api` on to the server above:

```sh
cd frontend
npm ci
npm test
npm run dev
```

To run your own changes in Docker, create a `docker-compose.override.yml` with
`services: {app: {build: .}}` and use `docker compose up -d --build`.

After changing `backend/models.py`, run `python -m backend.migrations.new "what changed"` and
check the file it writes.

## Layout

| Path | Contents |
| --- | --- |
| `backend/models.py` | Full database schema, all money in integer cents |
| `backend/seed.py` | Empty budget structure |
| `backend/seed_demo.py` | Invented example data, off by default |
| `backend/services/matcher.py` | Links transfers, PayPal and credit card settlements |
| `backend/services/credit_card.py` | Reads credit card statements and asks for the missing ones |
| `backend/services/outlook.py` | Predicts how the month ends and compares it with earlier months |
| `backend/services/own_parties.py` | Own accounts that are not in the app |
| `backend/services/subscription_detector.py` | Finds monthly, quarterly and yearly charges |
| `backend/services/doc_parser.py` | Reads receipts and payslips locally |
| `backend/services/ingest.py` | One way in for all transactions, without doubles |
| `backend/services/insights.py` | Briefing, safe-to-spend, inbox |
| `backend/services/plan.py` | Budget plan: fixed costs, jars, yearly bills, savings goals |
| `backend/services/energy.py` | Yearly forecast for energy and water |
| `backend/announce.py` | Lets Home Assistant find the app on the network |
| `backend/api/` | Endpoints; everything but the login needs a session |
| `backend/providers/` | Bank connection behind one `BankProvider` interface |
| `backend/migrations/` | Database versions, applied at startup |
| `frontend/` | React app; texts are in `src/locales` |
| `custom_components/budget_sync/` | Home Assistant integration |
| `tests_home_assistant/` | Its tests, inside a real Home Assistant (Python 3.14) |

## Privacy

The repository holds no personal data. Databases, uploads, imports, exports and `.env` are
ignored by git. Documents are read on your own machine.
