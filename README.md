# RailTrack Inventory Management System (Django)

A full-featured, production-structured **Railway Inventory Management System** built with **Python 3, Django, Bootstrap 5, Chart.js, Pandas, and OpenPyXL**. Designed for multi-division, multi-department railway operations covering serialized assets, consumable stores, outgoing handovers, inward QC inspection, faulty returns & repair workflows, inter-division transfers, Excel import/export, 15 analytical reports, and an immutable stock & audit ledger.

---

## Key Capabilities

- **Backend-Enforced RBAC (Admin vs. Viewer)**:
  - **Admin**: Full operational control—inventory master, categories, divisions, departments, railway lines, storage locations, outgoing issues, inward receipts & inspections, return/repair/scrap transitions, inter-division transfers, Excel import/export, report generation & sharing, user provisioning, activity logs, and system settings. Public registration is disabled.
  - **Viewer**: Strictly read-only access to Dashboard, Inventory Master, Outgoing, Inward, Returns, Transfers, Divisions, Departments, Railway Lines, Global Search, and reports explicitly shared by an Admin. All mutating or admin endpoints return `HTTP 403 Forbidden`.
- **Atomic Stock Accounting & Immutable Stock Ledger**:
  - Separate tracked quantities for **Available**, **Issued**, **Returned/Inspection**, **Faulty**, **Under Repair**, **In Transit**, and **Scrapped** stock.
  - Database transactions (`transaction.atomic()`) with `select_for_update()` row locking prevent concurrent over-issuance, negative stock, duplicate serial numbers, and double counting during inter-division transfers.
  - Every stock change writes a permanent `StockLedger` and `ActivityLog` record.
- **Dashboard & Analytics**:
  - 11 live KPI cards, 7 Chart.js visualizations, low-stock alerts, overdue return alerts, recent activity feeds, and Global Search.
- **Excel Integration & 15 Reports**:
  - Downloadable `.xlsx` templates (`sample_templates/` and live endpoint), `.xlsx`/`.xls` upload with row-wise validation & preview before commit, 12 filtered Excel exports, and 15 interactive reports.

---

## Project Structure

```text
railway_inventory/
├── config/                  # Django settings, URLs, WSGI/ASGI
├── accounts/                # CustomUser (Admin/Viewer), permissions, user management, settings
├── dashboard/               # Main dashboard KPIs, 7 Chart.js charts, Global Search
├── inventory/               # ItemCategory, InventoryItem, StockLedger, atomic services, seed command
├── outgoing/                # OutgoingIssue & Employee-Wise issue records
├── inward/                  # InwardReceipt & inspection approval gate
├── returns/                 # ReturnedFaultyItem & repair/scrap transition workflow
├── transfers/               # InterDivisionTransfer (approval, dispatch/in-transit, receipt)
├── divisions/               # Division management & division-wise inventory
├── departments/             # Department management under divisions
├── railway_lines/           # RailwayLine/Section comparison & StorageLocation management
├── reports/                 # 15 analytical reports & Viewer sharing controls
├── imports_exports/         # Excel template download, import preview/validation, 12 Excel exports
├── audit/                   # Immutable ActivityLog viewer
├── templates/               # Bootstrap 5 responsive UI templates
├── static/                  # Offline-ready Bootstrap 5, Bootstrap Icons, Chart.js, custom CSS/JS
├── sample_templates/        # Pre-generated sample Excel import templates
├── tests/                   # Automated test suite for stock rules, workflows, Excel, and RBAC
├── .vscode/                 # VS Code Python interpreter and launch configurations
├── requirements.txt
├── .env.example
└── manage.py
```

---

## Quick Start (Visual Studio Code & Terminal)

### 1. Open in Visual Studio Code
1. Open VS Code and select **File -> Open Folder...** and choose `railway_inventory`.
2. VS Code automatically detects `.vscode/settings.json` (`.venv\Scripts\python.exe`) and `.vscode/launch.json`.
3. Press **F5** (or run from the **Run and Debug** panel using **"Django: Run Railway Inventory Server"**) once setup below is complete.

### 2. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Configure Environment Variables
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
By default, `.env` uses **SQLite (`db.sqlite3`)** for immediate local development.

### 4. Database Setup

#### Option A: SQLite (Default Local Development)
```powershell
python manage.py migrate
python manage.py collectstatic --noinput
```

#### Option B: PostgreSQL (Production Recommended)
1. Create a PostgreSQL database and user:
   ```sql
   CREATE DATABASE railway_inventory;
   CREATE USER rail_user WITH PASSWORD 'StrongPasswordHere';
   ALTER ROLE rail_user SET client_encoding TO 'utf8';
   ALTER ROLE rail_user SET default_transaction_isolation TO 'read committed';
   GRANT ALL PRIVILEGES ON DATABASE railway_inventory TO rail_user;
   ```
2. Update `.env`:
   ```env
   DB_ENGINE=postgresql
   DB_NAME=railway_inventory
   DB_USER=rail_user
   DB_PASSWORD=StrongPasswordHere
   DB_HOST=localhost
   DB_PORT=5432
   ```
3. Run migrations:
   ```powershell
   python manage.py migrate
   python manage.py collectstatic --noinput
   ```

### 5. Create First Admin User & Load Sample Data

#### Option 1: Seed Sample Railway Data (Includes Demo Admin & Viewer + Excel Templates)
```powershell
python manage.py seed_railway_data
```
Sample credentials created by `seed_railway_data`:
- **Admin**: `admin` / `RailAdmin@2026`
- **Viewer**: `viewer` / `RailViewer@2026`

#### Option 2: Create a Custom Admin User Manually
```powershell
python manage.py createsuperuser
```
Superusers created via `createsuperuser` are automatically assigned the `ADMIN` role.

### 6. Start the Development Server
```powershell
python manage.py runserver
```
Open `http://127.0.0.1:8000/` in your browser.

---

## Running Automated Tests

Run the full Django test suite covering stock math, negative stock prevention, duplicate serial number prevention, inward QC gates, faulty/repair approval lifecycle, inter-division transfer no-double-counting, Excel import/export, 15 reports, and backend Admin/Viewer permissions:

```powershell
python manage.py test tests -v 2
```

---

## Excel Import & Export Guide

- Official templates are generated in `sample_templates/` (and downloadable inside **Excel Import / Export** in the UI):
  - `inventory_master_template.xlsx`
  - `outgoing_template.xlsx`
  - `inward_template.xlsx`
  - `returns_template.xlsx`
- **Validation**: Uploads validate column headers, required fields, data types, foreign key codes (`division_code`, `department_code`, `category_code`, `line_code`, `storage_code`), duplicate `inventory_id` / `serial_number`, and available stock before preview. Invalid rows are displayed row-by-row and never imported silently.

---

## Weekly Backup and Restore Instructions

### 1. Automatic & Manual Weekly Backups
MPLS NOC IMS includes a unified backup system supporting **live SQLite online backups** (with `PRAGMA integrity_check`), **PostgreSQL (`pg_dump`)**, **media uploads (`media/`)**, and **`.env` configuration snapshots**.

- **Web Admin UI (Recommended)**:
  1. Log in as Admin and open **Administration → Backup & Restore** (`/accounts/backups/`).
  2. Configure the weekly schedule (default: **Every Sunday at 23:00**, keeping the latest **12** weekly snapshots) and click **Save Schedule**.
  3. Click **Run Weekly Backup Now** anytime for an immediate verified snapshot, or click **ZIP** next to any snapshot to download an off-site copy.
- **Automatic Scheduling**:
  - **In-App Weekly Scheduler**: Runs automatically while the server is running and catches up if a scheduled weekly slot was missed while the server was offline.
  - **Windows Task Scheduler** (runs even if the web server is closed):
    ```powershell
    .\scripts\setup_weekly_scheduler.ps1 -DayOfWeek Sunday -StartTime "23:00"
    ```
- **Command-Line / Batch Execution**:
  ```powershell
  # Via batch file or PowerShell
  .\scripts\run_weekly_backup.bat
  # Or via Django management command
  .\.venv\Scripts\python.exe manage.py run_weekly_backup
  ```

### 2. How to Restore If Your Data Is Erased

#### Case A: Records Were Deleted, But You Can Still Log In as Admin
1. Open **Administration → Backup & Restore** in the web app.
2. Check the **Contents Summary** (`Items`, `Out`, `In`, `Users`) on your snapshots to choose the right verified backup.
3. Click **Restore** and confirm (a `pre_restore_*` safety snapshot of current data is created automatically first).
   - If your backup was saved externally (USB drive / another PC), use **Restore From Uploaded Backup File** and upload the `.zip` or `.sqlite3` file.

#### Case B: `db.sqlite3` Was Deleted / Corrupted, or You Cannot Log In
1. Stop any running Django / Waitress server window.
2. Double-click **`scripts\run_restore_backup.bat`** (or run in PowerShell):
   ```powershell
   # Interactive menu (lists all snapshots and lets you pick one)
   .\.venv\Scripts\python.exe manage.py restore_backup

   # Or restore the latest verified backup directly
   .\.venv\Scripts\python.exe manage.py restore_backup latest

   # Or restore from a specific snapshot ID / .zip / .sqlite3 file
   .\.venv\Scripts\python.exe manage.py restore_backup weekly_2026-12-09_161045
   ```
3. Type `RESTORE` when prompted to confirm, then restart the server.

### 3. JSON Logical Export (Cross-Database Portable)
```powershell
python manage.py dumpdata --natural-foreign --natural-primary -e contenttypes -e auth.Permission --indent 2 > backup_data.json
python manage.py migrate
python manage.py loaddata backup_data.json
```
