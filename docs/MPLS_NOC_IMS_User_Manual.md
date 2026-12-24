# MPLS NOC IMS — User-Friendly Operations & Admin Manual

**System:** MPLS NOC Inventory Management System (`RCIL_IMS_T2`)  
**Updated:** 15 December 2026  
**Time Zone:** Asia/Kolkata (IST)  
**Who This Guide Is For:** NOC Storekeepers, Field Engineers, Inspectors, Administrators, and Read-Only Viewers  

Welcome to **MPLS NOC IMS**! This guide walks you step by step through everyday store and network inventory tasks in plain, practical language—from setting up Territories and Storage Locations to issuing serialized hardware, repairing faulty equipment, exporting Excel reports, and keeping automated backups safe.

---

## Quick Navigation

1. [First 5 Minutes: Quick Start & Roles](#1-first-5-minutes-quick-start--roles)
2. [Navigation, Search & Day/Night Mode](#2-navigation-search--daynight-mode)
3. [Setting Up Network & Store Master Data](#3-setting-up-network--store-master-data)
4. [Adding & Managing Inventory Items](#4-adding--managing-inventory-items)
5. [Smart Low-Stock Alert System (50% Default & Custom)](#5-smart-low-stock-alert-system-50-default--custom)
6. [Issuing Stock to Engineers & Employee Records](#6-issuing-stock-to-engineers--employee-records)
7. [Receiving Stock & Store Inspection Gate](#7-receiving-stock--store-inspection-gate)
8. [Returns, Faults, Repair & Scrap Lifecycle](#8-returns-faults-repair--scrap-lifecycle)
9. [Inter-Territory Transfers (Zero Double-Counting)](#9-inter-territory-transfers-zero-double-counting)
10. [Dashboard & Reports Hub (15 Built-In Reports)](#10-dashboard--reports-hub-15-built-in-reports)
11. [Excel Bulk Import & Export](#11-excel-bulk-import--export)
12. [Administration: Users, Settings & Activity Logs](#12-administration-users-settings--activity-logs)
13. [Backups, Media Attachments & Recovery](#13-backups-media-attachments--recovery)
14. [Stock Buckets & Status Reference](#14-stock-buckets--status-reference)
15. [Common Questions & Troubleshooting](#15-common-questions--troubleshooting)
16. [Daily Shift Checklist](#16-daily-shift-checklist)

---

## 1. First 5 Minutes: Quick Start & Roles

### Recommended Order for a Fresh Setup

Before adding equipment or issuing stock, set up your organizational structure in this order:

1. **Cities** *(optional reference city names)*
2. **Territories** *(e.g., Lucknow Division, Mumbai NOC)*
3. **Departments** *(belongs to a Territory)*
4. **Railway Lines / Sections** *(belongs to a Territory, optional Department)*
5. **Storage Locations** *(rooms, depots, racks/bins inside a Territory)*
6. **Item Categories** *(e.g., MPLS Core Routers, SFP Optics, OFC Patch Cords)*
7. **Inventory Items** *(Consumables or Serialized Assets with PO/Warranty PDFs)*

> **Tip:** Once master data exists, day-to-day users only work inside **Operations** (Inventory, Outgoing, Inward, Returns, Transfers) and **Reports**.

### Logging In & Account Security

- Open the portal URL provided by your administrator (for local setups, typically `http://127.0.0.1:8000` or your server IP).
- Enter your **Username** and **Password**. Public self-signup is disabled—only an **Admin** can create accounts or reset passwords.
- Sessions stay signed in for up to **8 hours**.
- Multiple wrong password attempts trigger a brief temporary **rate limit** for security; wait a moment before trying again or ask an Admin to reset your password.

### User Roles: Admin vs. Viewer

| Capability | Admin | Viewer (Read-Only) |
| --- | :---: | :---: |
| View Dashboard, Inventory, Ledger, Registers & Master Lists | Yes | Yes |
| Use Global Search (`/`) & Download Item/PO Documents *(except Warranty Invoice)* | Yes | Yes |
| Upload/View Admin-Only **Warranty Invoice** | Yes | No |
| Add/Edit/Delete Master Data (Territories, Depts, Lines, Storage, Categories) | Yes | No |
| Create Inventory, Issue Stock, Receive Inward, Log Returns, Transfers | Yes | No |
| Approve Inspections, Mark Repair Completed, Adjust Stock | Yes | No |
| Run & Save Reports / Share with Viewers | Yes | Shared reports only *(if enabled in Settings)* |
| Excel Bulk Import & Export | Yes | No *(Import hub is Admin-only)* |
| Manage Users, System Settings, Activity Logs & Backup/Restore | Yes | No |

> **Note on Viewer Scope:** Role checks are strictly enforced on the server. Territory/Department fields on a user profile identify where the user sits; Viewers can browse read-only stock visibility across territories unless your organization manages separate policies, while only Admins can modify records.

### Updating Your Profile & Password

1. Click your name in the **top-right corner** → choose **My Profile & Password**.
2. Update your **First Name**, **Last Name**, **Email**, or **Phone**.
3. To change your password, enter your **Current Password** and your **New Password** twice (minimum **8 characters**).

---

## 2. Navigation, Search & Day/Night Mode

### Left Sidebar Map

| Section | Menu Link | What It Does |
| --- | --- | --- |
| **Operations** | **Dashboard** | Live KPI totals, low-stock alerts, overdue issues, charts, recent transactions |
| **Operations** | **Inventory & Categories** | Master item list, stock buckets, serial vault, attachments, categories, stock ledger |
| **Operations** | **Outgoing Inventory** | Issue hardware/stock to engineers, delivery challans, employee-wise records |
| **Operations** | **Received / Inward** | Log incoming stock receipts & run the Store Inspection Gate |
| **Operations** | **Returned / Faulty** | Track returned hardware, vendor repair, store restoration, or scrap |
| **Operations** | **Inventory Transfers** | Move stock safely between Territories (Create → Approve → Dispatch → Receive) |
| **Network & Locations** | **Territories & Cities** | Manage Cities, Territories/Divisions, zones, and territory contacts |
| **Network & Locations** | **Department Management** | Manage NOC / Telecom / S&T departments per Territory |
| **Network & Locations** | **Line / Section Mgmt** | Manage Railway Lines/Sections, compare lines, and open **Storage Locations** |
| **Analytics & Tools** | **Reports** | Generate, filter, save, share, and export 15 built-in reports |
| **Analytics & Tools** | **Excel Import / Export** *(Admin)* | Download templates, preview/validate spreadsheets, bulk import, or export 12 datasets |
| **Administration** *(Admin)* | **User Management** | Create/edit accounts, assign roles, reset passwords, activate/deactivate users |
| **Administration** *(Admin)* | **Activity Logs** | Audit trail of logins, edits, stock moves, and user IP addresses |
| **Administration** *(Admin)* | **Backup & Restore** | Weekly schedules, manual snapshots, AES-256 encrypted ZIPs, 1-click restore |
| **Administration** *(Admin)* | **Settings** | Organization name, default 50% low-stock alert, page size, system banner |

### Top Bar Time-Savers

- **Global Search (`/`):** Press the `/` key anywhere (outside a text box) to jump straight to the top search bar. Search by **Inventory ID (`INV-00014`)**, **Item Name**, **Serial Number**, **Category**, **City**, or **Territory**.
- **Quick Action Dropdown *(Admin)*:** Click the amber **+ Quick Action** button at the top right for 1-click jumps to Add Inventory, Issue Outgoing Stock, Receive Inward Stock, Log Faulty / Return, or Inter-Territory Transfer.
- **Day / Night Mode Toggle:** Click **Night** / **Day** (moon/sun button) in the top bar (or on the Login screen) to switch between bright Day Mode and dark Night Mode. Your choice is saved automatically in your browser (`mpls_ims_theme`), and Dashboard charts update colors immediately.
- **Quick View Chip Bars & Filters:** Transaction lists offer quick-filter chips (such as *All*, *Low Stock*, *Overdue*, *Pending Inspection*) plus territory, department, category, status, and date filters.

---

## 3. Setting Up Network & Store Master Data

> **Golden Rule:** Always pick the **Territory** first. Departments, Railway Lines, and Storage Locations belong to a Territory, so picking the wrong Territory will prevent incompatible items from being saved.

### 3.1 Cities & Territories (`Territories & Cities`)

1. Open **Network & Locations → Territories & Cities**.
2. **Add a City (optional):** Switch to the Cities tab or click **Add City**, enter **City Name** (and optional code, state, remarks), and save. You can also create a City directly from the Territory form using the **Quick-Create City** option.
3. **Add a Territory:** Click **Add Territory** and fill in:
   - **Territory Name** *(required)* & **Territory Code** *(required, unique)*
   - **Section / Railway Zone** *(optional — leave blank if not needed)*
   - **Location / HQ** & **In-Charge** *(helpful for tracking)*
   - **City**, contact phone/email, and **Is Active** toggle.

> **Tip:** Never delete a Territory or City that already holds inventory; mark **Is Active = Off** instead so historical reports stay intact.

### 3.2 Departments (`Department Management`)

1. Open **Network & Locations → Department Management** → **Add Department**.
2. Select the parent **Territory**, enter **Department Name**, a **Department Code** *(unique within that Territory)*, and **In-Charge**.
3. Contact details and remarks are optional. *(A department with existing inventory or transactions cannot be reassigned to a different Territory.)*

### 3.3 Railway Lines / Sections (`Line / Section Mgmt`)

1. Open **Network & Locations → Line / Section Mgmt** → **Add Line / Section**.
2. Fill in the clean, streamlined form:
   - **Territory** *(required)* & **Department** *(optional, must belong to chosen Territory)*
   - **Railway Line / Section Name** *(required)*
   - **Line / Section Code** *(required, globally unique across the system, e.g., `LKO-MB-MAIN`)*
   - **Station / Location** *(required, e.g., `Charbagh NOC / Bareilly Junction`)*
   - **Inventory Purpose** *(optional, e.g., `Core MPLS Aggregation & Trackside OFC`)*
   - **Remarks** & **Is Active**.
3. Use **Compare Lines** at the top right to view stock performance side by side across sections.

### 3.4 Storage Locations (`Line / Section Mgmt → Storage Locations`)

Looking for **how to add a store / depot / rack location**? Follow these exact steps:

1. In the left sidebar under **Network & Locations**, click **Line / Section Mgmt**.
2. At the top right of the page, click the **Storage Locations** button (`/railway-lines/storage-locations/`).
3. Click **+ Add Storage Location** (`/railway-lines/storage-locations/create/`).
4. Fill in the form and click **Save**:
   - **Required:** **Territory**, **Name** (e.g., `Lucknow Central NOC Store`), and **Code** (e.g., `LKO-STORE-01` — unique per Territory).
   - **Optional:** **Department** *(must match Territory)*, **Railway Line** *(must match Territory)*, **Station Name**, **Rack / Bin / Bay** (e.g., `Rack A1 - Bin 04`), **In-Charge**, **Remarks**, and **Is Active**.

### 3.5 Item Categories (`Inventory & Categories → Categories`)

1. Open **Operations → Inventory & Categories** and switch to the **Categories** tab (or use the inline `+` quick-create control on the Add Inventory page).
2. Enter a unique **Name** and **Code** (case-insensitive) plus an optional description.

---

## 4. Adding & Managing Inventory Items

### 4.1 Step-by-Step: Add an Inventory Item

Open **Operations → Inventory & Categories → Add Inventory** (or use **Quick Action → Add Inventory Item**).

1. **Identity & Classification**
   - **Inventory ID:** Leave blank to auto-generate (`INV-00001`, `INV-00002`, …) or enter a unique custom ID.
   - **Item Name**, **Category**, **Item Type** (`Serialized Asset` or `Consumable Stock`), **Part Number**, **Manufacturer**, **Model**, and **Unit of Measurement** (`Nos`, `Meters`, `Boxes`, etc.).
2. **Quantity & Serial Numbers**
   - **Serialized Asset (Qty = 1):** Enter the single **Serial Number** directly on the form.
   - **Serialized Asset (Qty > 1):** Save the item first—the system automatically opens the **Multi-Unit Serial Number Entry** screen so you can enter a unique serial number for every single unit (and optional Master/Lot Serial or Device Serial). Duplicate serials (even with different uppercase/lowercase letters) are blocked automatically.
   - **Consumable Stock:** Enter any opening **Initial Stock Quantity** (`0` or higher). Serial numbers are optional for consumables, though you can still record a Master/Batch Serial if useful.
3. **Location**
   - Choose **Territory** and **Department** *(must belong to Territory)*.
   - Optionally select **Railway Line**, **Storage Location**, and free-text **Station / Location**.
4. **Low-Stock Alert Settings** *(see [Section 5](#5-smart-low-stock-alert-system-50-default--custom) for full details)*.
5. **Purchase & Warranty + Documents**
   - Enter **Vendor Name**, **Purchase Order (PO) Number**, **Purchase Date**, **Warranty Expiry Date**, and **Warranty Details**.
   - Upload **PO Document** (`PDF`, `JPG`, `JPEG`).
   - Upload **Warranty Invoice** *(Admin-only document, `PDF`, `JPG`, `JPEG`)*.
   - Upload **Attachments** (multiple files allowed: `PDF`, `JPG`, `JPEG`, `PNG`, `DOC`, `DOCX`, `XLS`, `XLSX`, `CSV`, `TXT`; default **20 MB** max per file with strict file-content validation).

### 4.2 Editing Items, Adjusting Stock & Using the Detail Page

- **Edit Item:** Updating **Total Quantity** adjusts **Available** safely while preserving units that are currently Issued, Under Repair, Faulty, Returned/Inspection, or In Transit. You cannot lower Total Quantity below the units already out in other buckets. After transactions exist, Territory and Item Type are locked (use Transfers to move stock to another Territory).
- **Manage Serials:** Click **Manage Serial Numbers** on any item detail page to add, inspect, or update unit serial numbers.
- **Adjust Stock *(Admin, Consumables only)*:** Click **Adjust Stock** on the item detail page to **Add** or **Deduct** available quantity with a mandatory reason. Every adjustment writes an entry to the **Stock Ledger**.
- **Stock Ledger:** Tracks every opening balance, issue, receipt, return, repair restoration, transfer, and adjustment with before/after quantities, user, date/time, and remarks.

---

## 5. Smart Low-Stock Alert System (50% Default & Custom)

MPLS NOC IMS monitors your store so consumable items don't silently run dry.

### Global Default Setting (Admin → Settings)

Open **Administration → Settings** to control the system-wide default:
- **Enable Default Percentage Low-Stock Alert:** Check to enable (default **On**) or uncheck to disable percentage alerts globally.
- **Default Low-Stock Trigger (%):** Set any value from **1% to 99%** (default is **50%**).
- When you save Settings, **all inventory items using `Default Auto %` are automatically recalculated** right away.

> **Example:** If an item started with **20** units and the default trigger is **50%**, it switches to **Low Stock** as soon as Available drops to **10 or fewer** (`50% of 20 = 10`). If Available reaches **0**, the item is marked **Out of Stock** (not Low Stock).

### Per-Item Low-Stock Trigger Modes (On Add/Edit Inventory)

Each item lets you override the global behavior with four clear choices:

| Mode | How It Works | Best Used For |
| --- | --- | --- |
| **Default Auto % (System Setting)** *(default)* | Uses the global % in Settings (e.g., 50% of baseline stock). | Standard consumables across all stores |
| **Custom Percentage (%)** | Enter your own percentage (`1–99%`) in **Custom Low-Stock Trigger (%)** on that item. | High-criticality spares (e.g., alert at 75%) |
| **Custom Quantity (Min Units)** | Triggers **Low Stock** when Available drops to or below **Minimum Stock Level**. | Items where you want an exact unit buffer (e.g., min 5 patch cords) |
| **Disabled (No Low-Stock Alert)** | Never marks this item as Low Stock. | Obsolete, one-off, or non-replenished items |

---

## 6. Issuing Stock to Engineers & Employee Records

### 6.1 Issuing Inventory (`Outgoing Inventory → Issue Inventory`)

1. Click **Issue Inventory** (or **Quick Action → Issue Outgoing Stock**). Only items with **Available > 0** appear.
2. Select the **Inventory Item**. The live banner displays current location and available balance.
3. Enter **Issued Quantity**:
   - For **Serialized Assets**, choose the specific available serial number(s) matching your issue quantity—**OR** add new serial number(s) right on the issue form if they weren't entered earlier (they are saved onto the item automatically).
   - Once issued, the serial assignment is locked on later edits to protect the audit trail.
4. Fill in **Recipient** (**Full Name** & **Employee ID** required; designation, email, mobile optional).
5. Verify **Territory** & **Department** *(must match)* and optional **Railway Line** / **Station**.
6. Set **Issue Date** (defaults to today), **Purpose** *(required)*, optional **Expected Return Date**, and **Status** (`Issued` or `In Use`).
7. Optionally upload the signed **Delivery Challan** (`PDF`, `JPG`, `JPEG`).

**What happens on save?** An **`OUT-xxxxx`** transaction is created, **Available** decreases, and **Issued** increases.

### 6.2 Managing Issued Items & Overdue Tracking

- Open any outgoing record to **Mark In Use**, **Edit** permitted metadata, or **Cancel** *(with reason, returning stock to Available)*.
- Use the **Overdue** quick chip/filter to find unreturned items whose **Expected Return Date** has passed. *(Issues without an Expected Return Date are never flagged overdue.)*
- Open **Outgoing Inventory → Employee-Wise Records** to search by Engineer Name, Employee ID, Email, or Designation and click straight into returning an item.

---

## 7. Receiving Stock & Store Inspection Gate

Open **Operations → Received / Inward → Record Inward Receipt**. *(Create the Inventory Item master first if this is a brand-new item.)*

### Two-Step Inspection Workflow (Recommended)

1. **Step 1 — Record Arrival:** Fill in the Inventory Item *(must belong to the receiving Territory)*, **Inward Type** (*New Purchase, Transfer, Returned by Employee, Returned from Line, Received After Repair, Replacement, etc.*), **Quantity Received**, Receiving Location, PO/Invoice details, and optional **PO Document**. Leave status as **`Pending Inspection`** *(default)* so stock is not released before quality check.
2. **Step 2 — Inspect & Release:** Open the **`INW-xxxxx`** detail page and click **Inspect**:
   - **Approve Full Quantity:** Adds the entire received quantity to **Available** (and registers any new device serial numbers entered).
   - **Partially Accept:** Enter the accepted count (`1` to `received - 1`); only accepted units enter **Available**, while rejected units stay recorded separately.
   - **Reject:** Adds `0` units to Available and closes inspection with remarks.

> **Important:** After stock has been posted by inspection, the item, territory, decision, received quantity, and accepted quantity are locked to preserve ledger accuracy.

---

## 8. Returns, Faults, Repair & Scrap Lifecycle

```
Returned / Faulty Recorded
         │
         ▼
 [Pending Inspection]  (Held in Returned / Inspection bucket)
    ├──► [Ready for Reuse]  ──────────────────────────► Immediately restores to AVAILABLE!
    ├──► [Faulty (Confirmed)] ─► [Under Repair / Vendor] ─► [Repair Completed] ─► Immediately restores to AVAILABLE!
    └──► [Beyond Repair] ─────────────────────────────► [Scrapped] (Excluded from active Total)
```

### 8.1 Recording a Return (`Returned / Faulty → Record Return`)

- **Shortcut:** From any **Inventory Item** or **Outgoing Issue** detail page, click **Log Return / Faulty**—the item (and/or issue) is automatically prefilled!
- Choose **Return Source**:
  - **Returned from Issued Stock:** Link the Employee/Outgoing Issue *(recommended)*; quantity cannot exceed remaining issued balance.
  - **Faulty / Expired from Store Stock:** Moves defective shelf stock out of **Available** for quarantine/repair.
- Select or enter **Serial Number(s)** if tracked, choose **Reason** (*Faulty Equipment, Physically Damaged, Not Working, Expired, Excess Inventory, etc.*), **Physical Condition**, and upload the **Material Return Note (MRN)** (`PDF`, `JPG`, `JPEG`).
- Saving creates a **`RET-xxxxx`** record and places the units in **Returned / Inspection** (not Available).

### 8.2 Inspection, Repair Completion & Automatic Stock Restoration

Open the **`RET-xxxxx`** detail page and click **Update Status / Transition** (Admin-only, remarks required):

- **Faulty (Confirmed) / Beyond Repair:** Moves units into the **Faulty** bucket.
- **Under Repair / Sent to Vendor:** Moves units into **Under Repair**.
- **Repair Completed or Ready for Reuse:** **Automatically adds the repaired units directly back into `Available` stock** in inventory, sets serial status back to `AVAILABLE`, and writes a Stock Ledger entry!
- **Scrapped:** Permanently moves units to **Scrapped** (removed from active Total Quantity).

---

## 9. Inter-Territory Transfers (Zero Double-Counting)

Moving stock from one Territory to another follows a 4-stage pipeline so units are never counted twice or lost in transit:

1. **Create (`Pending Approval`):** Open **Operations → Inventory Transfers → Create Transfer**. Select source item (`Available > 0`), quantity, Source & Destination Territories/Departments/Storage Locations, optional serial numbers, and **Stock Transfer Request (STR)** document (`PDF`, `JPG`, `JPEG`). *No stock moves yet.*
2. **Approve:** Open the **`TRF-xxxxx`** detail page and click **Approve** to authorize the transfer.
3. **Dispatch (`In Transit`):** Click **Dispatch** and enter dispatch/waybill notes. Source **Available** decreases and **In Transit** increases.
4. **Receive at Destination (`Completed`):** When equipment physically arrives, click **Receive**. **In Transit** clears, and the stock (along with selected serial numbers!) is automatically added to the Destination Territory's matching inventory record.

- **Cancel / Reject:** Possible before receipt; if already dispatched, cancelling safely returns **In Transit** units back to Source **Available**.

---

## 10. Dashboard & Reports Hub (15 Built-In Reports)

### Dashboard Highlights

- **KPI Summary Cards:** Total Items, Available Units, Issued Units, Under Repair / Faulty, In Transit, Low Stock Alerts, and Overdue Issues.
- **Interactive Charts:** Territory Stock Buckets, Available vs. Issued, 6-Month Inward & Outward Trend, Faulty Reasons, Department/Line Breakdown *(automatically adapt to Day/Night mode)*.

### Using Reports (`Analytics & Tools → Reports`)

Choose any of **15 Built-In Reports**, filter by Territory, Department, Line, Category, Status, Employee, or Date Range, view up to 5,000 rows on screen, **Export to Excel**, or **Save** the report configuration:

| Inventory & Stock Reports | Movement & Operational Reports | Breakdown & Summary Reports |
| --- | --- | --- |
| 1. Complete Inventory Report | 6. Outgoing Inventory Report | 11. Territory-Wise Inventory |
| 2. Available Stock Report | 7. Inward Inventory Report | 12. Department-Wise Inventory |
| 3. Low Stock Report | 8. Returned Inventory Report | 13. Railway Line-Wise Inventory |
| 4. Faulty Inventory Report | 9. Inter-Territory Transfer Report | 14. Employee-Wise Inventory |
| 5. Repair & Maintenance Report | 10. Inventory Movement Report | 15. Monthly Inventory Summary |

- **Sharing with Viewers:** Saved reports store your filters and re-run against live data when opened. Admins can toggle **Share with Viewers** *(also requires `Allow Viewer Shared Reports` enabled in Settings)*.

---

## 11. Excel Bulk Import & Export

Open **Analytics & Tools → Excel Import / Export** *(Admin-only)*.

### Importing Data (Safe 2-Step Preview → Confirm)

1. Choose one of the **4 Import Types**: **Inventory Master**, **Outgoing**, **Inward**, or **Returns**.
2. Click **Download Template** to get the exact `.xlsx` header structure *(supports `.xlsx`, `.xls`, and `.csv`)*.
   - For multi-unit **Inventory Master** rows, put serials in **`device_serial_numbers`** separated by semicolons (`;`), commas (`,`), or new lines—the count must match the quantity.
3. Choose **Duplicate Policy**:
   - **Skip:** Ignore rows matching existing records *(safest for appends)*.
   - **Update:** Update matching existing records *(use only for intentional bulk edits)*.
   - **Fail:** Stop batch on duplicates.
4. Optionally check **Auto-create missing masters** *(creates missing Categories, Territories, Departments, Lines, Storage Locations during import)*.
5. Upload and click **Preview Import**. Review Valid Rows, Duplicates, Errors, and Auto-Created Masters *(up to 100 valid / 200 error preview rows)*.
6. Click **Confirm & Commit Import** to apply valid rows. Download the **Batch Report** workbook afterward for a full row-by-row log.

> **Important:** Uploading for Preview changes nothing—stock updates only when you click **Confirm & Commit Import**.

### Exporting Data (12 Live Excel Datasets)

Apply any Territory, Department, Category, Status, or Date filter and export:
- *Complete Inventory Master* *(includes individual Device Serial Numbers)*, *Available Inventory*, *Outgoing Inventory*, *Received Inventory*, *Returned Inventory*, *Faulty Inventory*, *Territory-Wise*, *Department-Wise*, *Line-Wise*, *Transfer History*, *Low Stock*, and *Employee-Wise Issued Inventory*.

---

## 12. Administration: Users, Settings & Activity Logs

- **User Management:** Add/Edit users, assign **Admin** or **Viewer** role, link Territory & matching Department, **Reset Password**, or **Deactivate** accounts *(keeps historical audit links intact; deleting the last active Admin is blocked automatically)*.
- **Settings:** Configure Organization Name, Default Section/Zone, Default Minimum Stock Level, **Default Percentage Low-Stock Alert (On/Off & 1–99%, default 50%)**, Overdue Alerts, Allow Viewer Shared Reports, Items Per Page, Support Contact Email, and the top System Notice banner.
- **Activity Logs:** Filter user actions by module, user, date, Inventory/Transaction ID, and view recorded client **IP addresses** and remarks.

---

## 13. Backups, Media Attachments & Recovery

Open **Administration → Backup & Restore** *(Admin-only)*.

### What Every Backup Includes

Every **Weekly**, **Daily**, **Manual** snapshot and every downloaded **`.zip`** bundle contains:
1. **Complete Database Backup:** PostgreSQL `.dump` *(verified with `pg_restore --list`)* or SQLite `.sqlite3` *(verified with `PRAGMA integrity_check`)*.
2. **All Media Files & PDF Attachments:** PO Documents, Admin Warranty Invoices, Delivery Challans, MRNs, STRs, and Item Attachments *(stored in `media/` or encrypted `media_<id>.zip.enc`; transient `import_staging/` upload temp files are automatically excluded)*.
3. **Configuration & Manifest:** `manifest.json`, `.env` backup, and `RESTORE_NOTES.txt`.

> **AES-256 Encryption Notice:** When `BACKUP_ENCRYPTION_KEY` is configured in `.env`, snapshots encrypt the database, media archive, and `.env` as `.enc` files automatically. Store a copy of your `.env` / encryption key in a separate secure password vault—encrypted backups cannot be decrypted without the key.

### Creating, Scheduling & Downloading

- Click **Run Weekly Backup Now** (or manual backup) anytime to generate an instant verified snapshot.
- Configure **Weekly Schedule** (Enabled, Day of Week, 24h Time, Retention Count `1–104`), and on Windows click **Sync Windows Task Scheduler** so backups still run even if no browser is open.
- Click **Download ZIP** on any snapshot to save an offline portable archive to an external drive or network share.

### Restoring Safely

- **From Snapshot History:** Verify the snapshot date, record counts, and media file count, then click **Restore**. The system automatically saves a **pre-restore safety snapshot** first, then restores both the database and all media files.
- **From Uploaded File:** Use **Restore From Uploaded Backup File** with any trusted `.zip`, `.dump`, `.enc`, or `.sqlite3` backup file. After restore, confirm the success message displays the restored media file count and verify logins/documents.

---

## 14. Stock Buckets & Status Reference

Active **Total Quantity** equals: `Available + Issued + Returned/Inspection + Faulty + Under Repair + In Transit`. *(**Scrapped** is tracked separately and excluded from active Total.)*

| Bucket / Status | Plain-Language Meaning |
| --- | --- |
| **Available** | Sitting in store and ready to issue or transfer |
| **Issued / In Use** | Handed over to an engineer/employee (`OUT-xxxxx`) |
| **Returned (Inspection)** | Returned or flagged faulty, waiting for store inspection (`RET-xxxxx`) |
| **Faulty** | Confirmed defective or beyond repair |
| **Under Repair** | Being repaired internally or at vendor depot |
| **In Transit** | Dispatched from source Territory, waiting for destination receipt (`TRF-xxxxx`) |
| **Scrapped** | Permanently condemned/disposed; excluded from active inventory |
| **Low Stock** | Available stock dropped to or below its configured `%` (default 50%) or min-unit threshold *(while > 0)* |
| **Out of Stock** | Available = 0 (with no overriding status) |
| **Overdue** | Outgoing issue past its Expected Return Date with units still out |

---

## 15. Common Questions & Troubleshooting

| Question / Error Message | Quick Answer / Fix |
| --- | --- |
| *How do I add a Storage Location?* | Go to **Line / Section Mgmt → Storage Locations → + Add Storage Location**. Choose Territory, Name, and unique Code. |
| *"Department / Line / Storage does not belong to territory"* | Select a Territory first, then only choose a Department, Line, or Storage Location created under that same Territory. |
| *Can I add a serial number while issuing stock?* | Yes! On **Issue Inventory**, either select existing serial(s) OR type/add new serial number(s) inline for Serialized Assets. |
| *My repaired item isn't back in Available stock yet.* | Open the Return (`RET-xxxxx`) detail page and transition its status to **Repair Completed** or **Ready for Reuse**—stock restores to Available automatically. |
| *Why didn't an Inward Receipt add stock?* | Check its status: `Pending Inspection` holds stock until an Admin opens the receipt and clicks **Inspect → Approve Full / Partially Accept**. |
| *Why does Low Stock alert show at 50%?* | That is the default global rule (**Administration → Settings → Default Low-Stock Trigger (%)**). You can change the `%`, disable it globally, or set a per-item custom rule on the item form. |
| *Upload rejected ("Unsupported file type / invalid content")* | PO, Warranty Invoice, Challan, MRN, and STR fields allow `PDF/JPG/JPEG`. General attachments allow `PDF/JPG/JPEG/PNG/DOC/DOCX/XLS/XLSX/CSV/TXT` up to 20 MB, and files must match their extension. |
| *Form says "Duplicate submission detected"* | Refresh the register list first—double-click protection prevented creating the transaction twice. |
| *Viewer cannot open a Saved Report* | Ensure **Share with Viewers** is turned on for that report **and** **Allow Viewer Shared Reports** is enabled in **Settings**. |

---

## 16. Daily Shift Checklist

### Start of Shift
- Sign in with your personal account (never share logins) and verify Day/Night readability.
- Review the top **System Notice**, **Low Stock** alerts, and **Overdue** issues on the Dashboard.
- Open **Pending Inspection** Inward receipts and **Returned / Faulty** items waiting for action.

### During Operations
- Match physical part numbers and serial numbers to the Inventory Master before clicking Save.
- Upload signed PDF/image documents (PO, Challan, MRN, STR) immediately with each transaction.
- Use **Approve → Dispatch → Receive** in order for all Inter-Territory Transfers.

### End of Shift
- Confirm no In-Transit transfers or Repaired items were left un-updated after physical arrival/repair.
- Spot-check recent **Activity Logs** and **Stock Ledger** entries if any manual correction occurred.
- Verify on **Backup & Restore** that automated backups show **Verified** and keep periodic **Download ZIP** copies off-site.
- Click **Logout** before leaving shared NOC workstations.

---

*MPLS NOC IMS User Manual — Updated 15 December 2026 | Developer : Nitesh Mhatre*
