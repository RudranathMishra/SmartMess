# SmartMess

SmartMess is a local hostel dining and mess-management demo built with Python's standard-library HTTP server, browser JavaScript and SQLite. Phase 4 adds kitchen preparation, food-waste analytics, expense review, explainable demand estimates, anomaly flags and financial summaries. Phase 5 adds role-restricted CSV/PDF reports and safer account and upload handling. Existing workflows and records are kept in the same database.

## Install and run

Requires Python 3.10 or newer. In PowerShell, from this folder:

```powershell
python -m pip install -r requirements.txt
python app.py --seed
python app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Demo seeding is now explicit and only adds demo rows when the database has no users. Normal startup runs additive, idempotent migrations and preserves existing records. SQLite `user_version` is 8.

## Database commands

`--migrate` applies additive migrations without creating demo accounts. `--seed` explicitly adds demo rows only when the database has no users; it does not reset an existing database. `--create-admin` creates a uniquely named administrator interactively and does not print or store the password in the source tree.

```powershell
# Apply safe migrations to an existing database
python app.py --migrate

# Seed a brand-new local demo database
python app.py --seed

# Create an administrator interactively in a fresh or existing database
python app.py --create-admin

# Create a backup (create the backups folder first)
python app.py --backup .\backups\smartmess-backup.db
```

Create the backup folder first if it does not exist. For a restore, stop the server, make a backup of the current `smartmess.db`, then copy the chosen backup over `smartmess.db` and restart. Example:

```powershell
Copy-Item .\smartmess.db .\backups\before-restore.db
Copy-Item .\backups\smartmess-backup.db .\smartmess.db -Force
python app.py --migrate
```

## Demo accounts

These accounts exist only after running `python app.py --seed` on a database with no users. Do not use these shared demo credentials on a public deployment. All seeded accounts use password `mess123`:

| Role | Email |
|---|---|
| Student | `student@smartmess.demo` |
| Manager | `manager@smartmess.demo` |
| Food staff | `staff@smartmess.demo` |
| Admin | `admin@smartmess.demo` |

Legacy demo password hashes are upgraded to salted PBKDF2 hashes on successful sign-in. New accounts use salted PBKDF2 hashes immediately.

## Implemented features

- **Student and meal service:** role-checked sign-in, student search and management, menu publishing, booking and cancellation, booking demand, attendance history, QR/code meal tokens, food-court orders, fee records and refunds, leave requests, complaints, notices and profile updates.
- **Administration:** worker records, separate worker attendance, leave review and salary history; suppliers and purchase orders; inventory levels, stock movements, alerts and transaction history; complaint assignment, internal notes and resolution history.
- **Food preparation and waste:** staff can record expected and actual diners, food item, prepared/remaining/wasted quantities, unit cost and estimated waste loss. Every update adds preparation history. Waste percentage is `wasted quantity / prepared quantity × 100`; daily, weekly, monthly, meal/item summaries and trends come from stored records.
- **Demand estimates:** uses same-weekday meal attendance averages, historical booking-to-attendance conversion, current bookings, approved leave and last-minute absence notices. With no matching attendance history it falls back to adjusted bookings. Prediction ranges appear only with at least five comparable observations. Preparation suggestions are estimates and do not change inventory.
- **Expenses and anomaly review:** categories, receipts (PNG/JPEG/PDF, maximum 1 MB), editing before approval, approve/reject history and expense reports. Anomaly checks compare an expense with prior approved amounts in that category using mean, standard deviation/z-score and IQR. Fewer than five historical amounts produces an “insufficient data” result. Flags ask a manager to review; they do not claim fraud.
- **Financial performance:** paid student payments net of refunds, paid food-court sales, pending fee balance, approved ledger expenses, salary payments, net balance, cost per served meal and monthly trends. Failed and pending payments are excluded. Salary is counted from salary-payment records; `Salaries` expense-ledger entries are excluded from totals to avoid counting them twice.
- **Reports:** role-restricted CSV and multi-page PDF for attendance, bookings, token redemption (token secrets are shortened), fees, worker attendance, salaries, inventory, suppliers, purchases, food waste, expenses, anomaly comparisons, complaints and financial performance. Reports accept date filters, show generation time and include record counts and available numeric totals.
- **User preferences:** every role can choose light or dark appearance, comfortable or compact spacing, small/standard/large text, standard/reduced motion, and violet, ocean, coral or forest accents. Preferences are saved in the browser on that device and do not change mess records. The admin workspace navigation scrolls independently so its entries remain reachable on shorter screens.
- **Existing reliability and security:** parameterized SQL, backend role checks, foreign keys/constraints and transactions; login throttling; upgrade-compatible salted password hashing; request-size and attachment validation; same-origin-only local CORS; audit entries for administrative changes; replay/expiry checks for meal tokens.

## Development and tests

```powershell
python -m py_compile app.py test_app.py
python -m unittest -v
node --check app.js
```

Tests use temporary SQLite databases and call the real request handlers in-process. They cover earlier student, booking, fee and token workflows plus preparation/waste calculations, demand fallback, expense review/anomaly behavior, financial totals, reports, password upgrades, login throttling, permissions and persistence. They do not test camera scanning or a browser session.

For a local HTTP check, start the server in one PowerShell window, then run:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/login -ContentType 'application/json' -Body '{"email":"manager@smartmess.demo","password":"mess123"}'
$headers = @{ Authorization = "Bearer $($login.token)" }
Invoke-RestMethod http://127.0.0.1:8000/api/admin/financials -Headers $headers
```

The earlier local loopback check was blocked by Windows socket permissions (`An attempt was made to access a socket in a way forbidden by its access permissions.`), so this environment's tests are not represented as a successful network or browser check.

## Deployment

The `.env.example` file is a reference only; the app does not load `.env` files. Set the variables in your shell or hosting dashboard. The server reads `PORT` when the hosting platform provides it and binds to `0.0.0.0` in that case. Local runs continue to bind to `127.0.0.1:8000`. Set `SMARTMESS_HOST` or `SMARTMESS_PORT` only when you need to override those defaults. Set `SMARTMESS_DB` to an absolute path on persistent storage when hosting SQLite. Without `SMARTMESS_SEED_DEMO=1`, startup does not create demo accounts or sample menus. Never set demo seeding on a public deployment unless it is an isolated demo with dummy data.

For a Render classroom demo, connect the GitHub repository as a Web Service, use `pip install -r requirements.txt` as the build command and `python app.py` as the start command, attach a persistent disk on a plan that supports disks and mount it at `/var/data`, then set `SMARTMESS_DB=/var/data/smartmess.db`. Render supplies `PORT`. For an empty deployed database, run `python app.py --create-admin` in the service shell and enter a unique administrator email and password. SQLite on a persistent disk is intended for one small service instance; it is not a multi-instance database.

The included server is suitable for local and small classroom demos, not a full production rollout. Real deployment still needs a production-grade server and shared session storage, stronger account recovery, external backups and monitoring. A public launch with real student records should migrate to a managed database and establish reviewed privacy, backup and recovery procedures.

Payments are simulated or manually recorded; there is no bank gateway, reconciliation or food-court refund workflow. Offline fee records are marked paid when entered by an authorized manager. Financial procurement totals use approved expense-ledger records; purchase orders alone are not treated as paid cash expenses. Forecasts need enough real attendance to form a useful baseline and do not claim accuracy. The anomaly system only highlights statistical differences for human review. PDF reports use simple text layout, not branded layouts. No automated browser/camera test runs in this project.

## Meal menu management

Open **Today's menu** after signing in. Students can browse and reserve published meals. Staff, managers and admins can publish a meal, edit its details, remove it from the schedule, restore it or copy a previous day's menu to a new date. Meals with active bookings cannot be removed until those bookings are cancelled. Removing a meal retains its historical record.

Menus are shown from the current date onward. When the schedule runs out, use **Reuse a previous menu** to publish another day. Restart the local server with `python app.py` after updating the project. The database migration preserves existing records.
