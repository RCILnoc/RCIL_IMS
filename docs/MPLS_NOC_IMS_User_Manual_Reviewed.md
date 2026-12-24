# MPLS NOC IMS
## Operator and Administrator User Manual

**Reviewed against the RCIL_IMS_T2 application on 14 December 2026**  
**Operating time zone:** Asia/Kolkata  
**Audience:** Inventory operators, store inspectors, administrators, and read-only viewers

This manual describes the screens and form behavior implemented in the current project. It covers daily work, inventory rules, imports and exports, reports, user administration, audit views, and backup recovery. The separate project review records behavior that could weaken inspection, serial traceability, or audit controls.

---

## Contents

1. Access, roles, and getting started
2. Navigation, search, lists, and common form behavior
3. Network and master data setup
4. Inventory master and stock control
5. Outgoing issues and employee records
6. Inward receipts and inspection
7. Returns, faults, repair, reuse, and scrap
8. Inter-territory transfers
9. Dashboard and reports
10. Excel import and export
11. User accounts, profile, settings, and activity logs
12. Backup and restore
13. Status and stock reference
14. Form validation and troubleshooting
15. Daily operating checklist

---

## 1. Access, roles, and getting started

### 1.1 Sign in

Open the service address provided by your administrator. For a local development instance, the address is usually the local application home page on port 8000. The sign-in page asks for a username and password. Public self-registration is disabled; an administrator must create accounts or reset passwords.

If the database was initialized with demo data, the seed command documented in the project README creates demo accounts. Use these only in a test environment. Change or disable demo credentials before loading live operational records. If there is no demo account, ask the administrator to provision an account.

A signed-in session lasts up to eight hours. Repeated failed sign-in attempts trigger a temporary rate limit. Logging out submits a POST action and returns to the sign-in page.

### 1.2 Roles

| Role | What the role can do |
| --- | --- |
| **Admin** | Create, edit, and delete operational records; post stock movements; inspect inward and returned items; manage master data, users, reports, imports, settings, audit logs, and backups. |
| **Viewer** | Read dashboard, inventory, transaction registers, master data, search results, and the stock ledger. View reports only when the report is shared and the system setting allows shared reports. Changes and administrator pages are blocked. |

Role checks are enforced on the server as well as by the visible buttons. A Viewer who submits an administrative URL receives a forbidden response.

**Territory assignment is descriptive, not an access filter.** A user may have a territory and department on their account, but the current screens do not automatically limit Viewer records to that territory. Viewers can read records across territories. Confirm that this matches your organization’s access policy before assigning Viewer accounts.

### 1.3 Profile and password

Open the account menu in the upper-right corner and choose **My Profile & Password**. Users can update first name, last name, email, and phone number. The page also displays username, role, employee ID, designation, territory, department, and join date; those account fields are managed by an Admin.

To change your password, enter the current password and the new password twice. The new password must meet the configured password checks, including a minimum length of eight characters. If you forget the password, ask an Admin to reset it.

---

## 2. Navigation, search, lists, and common form behavior

### 2.1 Main navigation

The left navigation groups screens by task:

- **Operations:** Dashboard; Inventory & Categories; Outgoing Inventory; Received / Inward; Returned / Faulty; Inventory Transfers.
- **Network & Locations:** Territories & Cities; Department Management; Line / Section Management.
- **Analytics & Tools:** Reports. Admins also see Excel Import / Export.
- **Administration:** Admins see User Management, Activity Logs, Backup & Restore, and Settings.
- **Session:** Logout.

Admins also have a **Quick Action** menu for adding inventory, issuing stock, receiving stock, recording a return, or starting a transfer. On narrower screens, use the sidebar toggle to open navigation.

### 2.2 Global search

Use the search box in the top bar to search by identifiers and names such as Inventory ID, item name, serial number, category, city, or territory. Select a result to open its detail page. Search results follow the same read-only or Admin permissions as the destination screen.

The slash key focuses the top search field when the page is not already focused on another text input.

### 2.3 Lists, filters, and paging

Register pages commonly support a text search, date range, status, category, territory, department, or line filter. Choose filters and submit the search form. Clear the values and search again to return to the full register. Use the page controls at the bottom to move through results. The Admin-configured page size applies to most registers.

Inventory, transaction, and master-data lists open a detail page for each record. Use the detail page to review status, documents, related transactions, and available Admin actions. Edits and deletes may be disabled or rejected when they would make stock or linked records inconsistent.

### 2.4 Forms and documents

- Fields marked with an asterisk are required. Some model defaults, such as today’s date or a default condition, may already be filled in.
- A rejected form shows a field-level or page-level message. Correct the message and submit again.
- Most create forms use a duplicate-submission token to prevent a double-click or browser retry from creating the same transaction twice. If the page reports a duplicate submission, check the register before trying again.
- Document fields show the permitted file types. Operational documents such as purchase orders, invoices, challans, MRNs, and STRs accept PDF, JPG, or JPEG. General inventory attachments also accept PNG, Word, Excel, CSV, and text files. The application’s default maximum upload size is 20 MB; the administrator may configure the limit.
- When replacing a document, choose a new file. Use the separate remove checkbox when the form offers one and you intend to remove the current file.
- Destructive actions require a confirmation dialog and are submitted as POST requests. Confirm the target record before continuing.

---

## 3. Network and master data setup

Set up master records before entering inventory or transactions. Department, railway line, and storage choices are validated against the selected territory.

### 3.1 Cities and territories

Open **Territories & Cities**. The workspace contains territory and city lists, filters, detail pages, and Admin actions.

**Create a city:** choose the city create action and enter the city name. City code, state or region, remarks, and active status provide additional reference information. A city can also be quick-created from a territory form; that inline option creates the city by name.

**Create a territory:** enter territory name and code, section, location, and in-charge. City and contact details are optional. The section is the railway zone/section label used by inventory. The city can be selected from the city list or created inline. A territory must exist before its departments and operational locations can be assigned.

Use **Inactive** rather than deleting a city or territory that is still referenced by data. Linked master records may be protected from deletion.

### 3.2 Departments

Open **Department Management** and create a department under a territory. Enter department name, department code, and in-charge. Email, telephone, alternate contact details, and remarks are optional. A department code must be unique within its territory. A department with inventory or transaction history cannot be moved to another territory.

### 3.3 Railway lines and sections

Open **Line / Section Management**. A railway line belongs to one territory and can optionally be linked to a department. Enter line name, globally unique line code, and station/location. Start station, end station, non-negative track length, purpose, remarks, and active status are additional fields.

Use the comparison screen to compare line records. Inactive lines are not offered as new operational selections in many forms.

### 3.4 Storage locations

From Line / Section Management, open **Storage Locations**. Select a territory; department and railway line are optional but must belong to the same territory. Enter location name and code. Station name, rack/bin/bay, in-charge, and remarks provide more precise store-room details. A storage code must be unique within its territory.

### 3.5 Item categories

Open **Inventory & Categories** and select the Categories tab. Add a name and code; a description and active status are optional. Category names and codes are treated as unique without regard to letter case. A category referenced by inventory cannot be deleted; mark it inactive instead.

## 4. Inventory master and stock control

### 4.1 Add an inventory item

Open **Inventory & Categories**, choose **Add Inventory**, or use the Admin Quick Action menu. You can also start from a category, territory, or department to prefill those values.

Complete the item record in these groups:

| Group | Fields and guidance |
| --- | --- |
| **Identity** | Inventory ID is optional; leave it blank to generate an INV number. Enter item name, description, category, item type, part number, manufacturer, model, and unit of measurement. |
| **Serials** | For a single Serialized Asset, enter its serial number; quantity must be one. A multi-unit Serialized Asset uses the per-device serial entry step after saving. Device serial and master/lot serial fields help identify hardware. A master serial may be shared by a lot. |
| **Opening quantity** | Enter Initial Stock Quantity. Zero is allowed. For quantity greater than one, the application saves the master and then opens the serial entry page for the required unit list. Every unit needs a unique serial number; the device serial is also requested per row. |
| **Threshold** | Minimum Stock Level controls low-stock warnings for Consumable Stock. It does not automatically replenish stock. |
| **Location** | Select territory and department. Railway line and storage location are optional. Department, line, and storage must belong to the selected territory. Station/location can be entered as free text. If section is blank, the territory section is used. |
| **Purchase and warranty** | Vendor, purchase order number, purchase date, PO document, warranty expiry date, warranty details, and warranty invoice are available. The warranty invoice upload is Admin-only. |
| **Condition and notes** | Choose the current condition and add remarks. You can attach one or more general supporting files. |

On a successful create, opening stock is added to Available and an opening ledger entry is recorded. Inventory IDs are normally generated as INV-00001, INV-00002, and so on. If you enter a manual ID, keep it unique.

### 4.2 Multi-unit serial entry

After saving a multi-unit item, enter the required number of serial numbers on the serial entry page. Review every row before saving. Duplicate values are rejected without regard to letter case. Device serial numbers and shared master serial values support hardware tracking. The item detail page can later reopen serial management.

The serial list belongs to the inventory master. Current outgoing, inward, return, and transfer transactions generally post quantities to item-level stock buckets; they do not consistently bind a particular serial row to the individual transaction. See the Project Review for this traceability limitation.

### 4.3 Edit an inventory item

Open the inventory detail page and choose Edit. The **Total Quantity** field safely changes available stock while keeping issued, returned/inspection, faulty, repair, and in-transit quantities. You cannot reduce total quantity below the units already allocated to those buckets.

After operational transactions exist, the item type and territory cannot be changed directly. Use an inter-territory transfer to move stock. Existing device serial history is preserved by the edit workflow. If a quantity change requires additional serials, the application redirects to serial entry.

### 4.4 Stock adjustment

Use **Adjust Stock** from the inventory detail page for an Admin-only correction to a Consumable Stock item. Choose Add or Deduct, enter a positive quantity and a reason. A deduction cannot exceed Available. The system writes a ledger and activity entry. Stock adjustment is not available for Serialized Assets; use the relevant inward or return workflow instead.

### 4.5 Inventory detail, documents, and ledger

The inventory detail page shows identity, location, quantity buckets, condition/status, purchase and warranty details, device serials, attachments, and linked activity or transactions. Use it to open uploaded documents, add or remove attachments, manage serials, or follow linked transactions.

The Stock Ledger lists stock changes with before/after quantities, delta, reference, territory, user, timestamp, and remarks. Viewers can read the ledger. Admins also have a delete control; deleting a ledger row does not change current stock, but removes historical movement evidence. Avoid deleting ledger rows unless authorized and documented.

### 4.6 Stock buckets and automatic status

The system separates stock into Available, Issued, Returned/Inspection, Faulty, Under Repair, In Transit, and Scrapped. The item’s active Total Quantity is the sum of the first six buckets; Scrapped is shown separately and is not available stock.

The application recalculates status from quantities. Consumable stock at or below its minimum level is marked Low Stock. Units with no available quantity may be marked Issued, In Transit, Under Repair, Faulty, Returned/Inspection, Out of Stock, or Scrapped according to their current bucket. Status is not a substitute for the bucket counts.

---

## 5. Outgoing issues and employee records

### 5.1 Create an outgoing issue

Open **Outgoing Inventory** and choose **Issue Inventory**. The item selector only offers items with available stock. Select the inventory item and enter the issue quantity. The live banner can show current item, location, and stock details.

| Form section | Fields |
| --- | --- |
| **Stock** | Inventory item, optional serial number text, quantity, and initial status (Issued or In Use). A single-unit Serialized Asset can only be issued as quantity one. Quantity cannot exceed Available. |
| **Recipient** | Recipient full name and employee ID are required. Designation, email, and mobile number are optional. |
| **Assignment** | Territory and department are required and must match. Railway line and station/location are optional. |
| **Dates and purpose** | Issue date defaults to today. Purpose is required. Expected return date is optional but cannot precede the issue date. |
| **Documents and notes** | Delivery challan accepts PDF, JPG, or JPEG. Handover remarks are optional. |

Submit to create an OUT transaction. Available decreases and Issued increases. The transaction detail page shows the holder, dates, documents, and related returns. An Admin can mark an Issued record as In Use, cancel it with a reason, or edit permitted metadata. A cancelled issue restores available stock. A delete may be blocked or reverse stock depending on the record’s return history.

### 5.2 Monitor returns and employee records

Use the Outgoing register filters for territory, department, category, status, dates, and text search. The Overdue filter finds outstanding quantity past its expected return date. An issue with no expected return date is not considered overdue.

Open **Employee-Wise Records** to search by employee name, ID, email, or designation and review their issue history. To return equipment, open the issue and choose the return action or start a return with that issue preselected.

---

## 6. Inward receipts and inspection

### 6.1 Record a receipt

Open **Received / Inward** and choose **Record Inward Receipt**. The web form requires an existing inventory item; create the item master first. The receipt item must belong to the receiving territory. Cross-territory movement should use the transfer workflow.

Enter inventory item and category, inward type, quantity received, source/received-from details, receiving territory, department, receiving location, and reason. Select a railway line only if it belongs to the receiving territory. Source territory, source department, source location, vendor, PO number, invoice number, date, item condition, supporting PO document, and remarks add context. The date defaults to today.

Inward types include New Purchase, Transfer from Another Division, Transfer from Another Department, Returned by Employee, Returned from Railway Line/Section, Received After Repair, Replacement Inventory, and Other.

### 6.2 Complete inspection

The intended two-step path is:

1. Create the receipt with Pending Inspection (the default) or Received.
2. Open its detail page and choose Inspect.
3. Select Approve Full Quantity, Partially Accept, or Reject. Enter inspection remarks and save.

Full approval adds the entire received quantity to Available. Partial acceptance requires an accepted quantity from one through the received quantity minus one; only that amount is posted and the remainder is recorded as rejected. Rejection posts no available stock. A completed inspection cannot be repeated.

**Important:** the create form also offers Approved, Partially Accepted, and Rejected. Choosing a final status while creating can complete inspection immediately; an approved quantity is posted during receipt creation, and the creator is recorded as receiver and inspector. To preserve a separate inspection step, leave the default Pending Inspection status and inspect from the detail page.

If the receipt status is Pending or Received, stock is not posted until inspection. When the receipt is edited after stock posting, the item, receiving territory, inspection decision, accepted quantity, and received quantity are locked to protect the posted ledger.

## 7. Returns, faults, repair, reuse, and scrap

### 7.1 Record a returned unit or store fault

Open **Returned / Faulty** and select **Record Return**. Choose the inventory item and enter the quantity, return source, person returning it, employee ID and contact if known, territory, department, railway line or station if relevant, original issue date, return date, reason, physical condition, fault description, and final remarks. Attach the Material Return Note (MRN) when available. Link an outgoing issue when the return is from an employee issue; the item must match, and the return quantity cannot exceed the issue's remaining quantity. Without a linked issue, the selected return source is checked against the item's Issued or Available stock.

The return source is either **Returned from Issued Stock** or **Faulty / Expired from Store Stock**. Reasons include Faulty Equipment, Physically Damaged, Not Working, Expired, End of Service Life, Replacement Required, Excess Inventory, No Longer Required, and Other. An item from a multi-unit serialized master may show a serial field, but the return form does not require selecting a particular device serial.

Every saved return first removes quantity from its source bucket and puts it in **Returned / Inspection**. It does not become available immediately. It receives a RET transaction number and starts as Pending Inspection. Avoid recording the same physical return twice; the submission token prevents some duplicate submissions, but it does not replace checking the register.

### 7.2 Track inspection and repair status

Open the return detail page. An Admin selects the next status and enters required Inspection / Action Remarks. Final Resolution Remarks are optional during intermediate steps and should be filled when resolving the record. Allowed status paths are shown on screen and are constrained as follows:

| Current status | Valid next status |
| --- | --- |
| Pending Inspection | Faulty (Confirmed), Under Repair, Sent to Vendor, Beyond Repair, Ready for Reuse, Scrapped |
| Faulty (Confirmed) | Under Repair, Sent to Vendor, Beyond Repair, Scrapped |
| Under Repair | Repair Completed, Sent to Vendor, Faulty (Confirmed), Beyond Repair, Scrapped |
| Sent to Vendor | Repair Completed, Under Repair, Faulty (Confirmed), Beyond Repair, Scrapped |
| Repair Completed | Ready for Reuse, Faulty (Confirmed), Under Repair |
| Beyond Repair | Scrapped |
| Ready for Reuse or Scrapped | No further transition |

The stock bucket follows the status: Pending Inspection stays in Returned / Inspection; Faulty (Confirmed) and Beyond Repair move to Faulty; Under Repair, Sent to Vendor, and Repair Completed remain Under Repair; Ready for Reuse moves to Available; Scrapped moves to Scrapped. Scrapped quantity is excluded from active stock total. Record a reasoned status and remarks before closing the transaction. Editing a return cannot change its item, source, quantity, or territory after creation.

---

## 8. Inter-territory transfers

### 8.1 Create and process a transfer

Open **Inter-Territory Transfers** and select **Create Transfer**. Choose an item with available quantity, transfer quantity, sending and receiving territories, their departments, sending and receiving locations, optional destination storage location, date, reason, Stock Transfer Request (STR) document, and dispatch remarks. The item must belong to the sending territory; the receiving territory must differ. Departments and receiving storage must belong to their selected territory. Quantity must be positive and no greater than Available stock. A single-unit serialized item can transfer only in quantity 1.

The normal controlled sequence is:

1. Create the transfer. It is Pending Approval; no stock moves.
2. Approve it from the transfer detail page. Confirm the authorization record.
3. Dispatch it with a waybill or dispatch reference in the remarks. Source Available decreases and In Transit increases.
4. At destination, confirm receipt and add receiving remarks. The destination inventory record is created and its Available stock increases; the in-transit balance is cleared.

A transfer can be cancelled or rejected while pending, approved, or in transit. A reason is required. If it has already dispatched, cancellation returns the in-transit quantity to the source. Once received or otherwise finalized, the lifecycle actions are no longer available. The UI currently offers Dispatch even while Pending Approval, so follow the approve-first sequence and use local authorization controls.

### 8.2 Check the destination record

After receipt, open the transfer and follow the Destination Inventory Record link. Verify the new territory and quantity, then review its category, storage, and any local metadata. For multi-unit serialized stock, the current workflow does not move the device-serial rows with the transfer. It also does not require unit-level serial selection during dispatch or receipt. Reconcile those serials manually against the physical units and record the traceability gap with the administrator before relying on the destination serial register.

---

## 9. Dashboard and reports

### 9.1 Dashboard

The dashboard summarizes item and stock totals, low stock and overdue issues, recent receipts, issues, returns, and transfers. It includes territory stock buckets, Available versus Issued, six-month Inward and Outward movement, faulty return reasons, Department, Line, and monthly movement charts. Use the linked registers to inspect transaction-level records; charts are summaries and may reflect all territories unless filtered in the destination register.

### 9.2 Run and save a report

Open **Reports**. Available report types are Complete Inventory, Available Stock, Outgoing Inventory, Inward Inventory, Returned Inventory, Faulty Inventory, Territory-Wise, Department-Wise, Railway Line-Wise, Employee-Wise, Inter-Territory Transfer, Low Stock, Inventory Movement, Repair and Maintenance, and Monthly Summary. Choose the report and use the filters offered on screen, such as territory, department, category, dates, item/status, employee, or line. Apply filters before exporting or saving.

The HTML result is capped at 5,000 rows and paginated. Use Excel export for a working extract. Admins can save a report title, type, filters, notes, and whether to share it with Viewers. A saved report retains its filter definition and is rerun against current data when opened; it is not a frozen historical snapshot, and the stored row count can differ from the current result. Viewer access to saved reports depends on the shared-report system setting and the report's sharing flag.

---

## 10. Excel import and export

### 10.1 Prepare an import file

Open **Excel Import / Export**. Four import types are available: Inventory Master, Outgoing, Inward, and Return. Start from the matching downloadable template or follow the displayed schema guide. Supported file formats are XLSX, XLS, and CSV. Keep the template headers; the import process normalizes known header variations and previews how fields map. Dates, quantities, territory/department relationships, required references, and duplicate identifiers must be valid.

For a multi-unit Inventory Master row, enter device serials in **device_serial_numbers**, separated with semicolons, commas, or new lines. The number of serials must match the imported quantity. An Inventory Master import can auto-create eligible missing category, territory, department, line, and storage masters when the import setting is enabled; check the preview's auto-created summary. Outgoing and Return rows need valid item and, when linked, outgoing transaction references. Inward imports can create eligible missing item masters; review the preview carefully because approved inward rows can post stock.

### 10.2 Preview, resolve, and commit

1. Choose the import type and file, then upload for preview.
2. Review field mapping, valid rows, duplicate skips, row errors, and any auto-created master summary. A preview shows up to 100 valid rows and up to 200 error or skip rows, with totals in the summary.
3. Select the duplicate policy: **Skip**, **Update**, or **Fail**. Update can change an existing matching record; use it only when the file is an intentional correction. Fail stops the batch on duplicates. Skip leaves existing matches untouched.
4. Correct the source file or mapping if required. Restart preview after changing the file; the staged preview is tied to the uploaded batch.
5. Commit the valid rows. Rows with errors or skips are not committed as valid creates. Review the resulting batch report and download its error/summary workbook when offered.

Imports are Admin-only and recorded as batches. Check the transaction registers and inventory quantities after commit, especially for updates, auto-created masters, returned units, and inward receipts. Never assume that uploading a file alone changed stock; complete the preview and commit actions.

### 10.3 Export a dataset

Select a dataset and apply available territory, department, category, status, and date filters, then export the workbook. The 12 datasets are Complete Inventory Master, Available Inventory, Outgoing Inventory, Received Inventory, Returned Inventory, Faulty Inventory, Territory-Wise, Department-Wise, Line-Wise, Transfer History, Low Stock, and Employee-Wise Issued Inventory. Store exported files securely because they can include employee, serial, warranty, location, and operational data. Exporting does not change stock.

## 11. User accounts, profile, settings, and activity logs

### 11.1 Manage user accounts (Admin)

Open **User Management** to search, filter by role, and review account status, territory/department, and last login. To add a user, choose **Add New User** and enter a unique username, name, email, role, employee ID, designation, phone, territory, department, active status, and matching initial password fields. Usernames are case-insensitive. The selected department must belong to the selected territory. The password must pass the configured password validators.

Open a user to edit details, reset their password, or activate/deactivate the account. Deactivation blocks sign-in but retains history. Deleting removes the user account and is a different action from deactivation. The last active Admin cannot be demoted, deactivated, or deleted; keep at least two working administrator accounts when operationally possible. An Admin should verify employee identity and scope before granting the Admin role.

### 11.2 Personal profile and password

Use **My Profile** to change first name, last name, email, and phone number. Employee ID, designation, territory, department, and role are displayed but are managed by an Admin. Use **Change Password** to set a new password; enter the current password and a valid matching new password. If locked out or unable to use the current password, request an Admin reset.

### 11.3 Global settings

Admins can update the organization name, default Section / railway zone, default minimum stock level, items per page, overdue alerts, whether Viewers may see shared reports, support contact email, and system notice. Save the settings and review the resulting UI. The low-stock threshold applies to stock-level reporting; serialized equipment is handled differently from consumables. Shared reports require both the report's share flag and the global viewer-shared-reports setting.

### 11.4 Activity logs

Open **Activity Logs** to filter and review recorded user actions, modules, inventory IDs, transaction IDs, timestamps, and remarks. Use these logs to investigate recent activity alongside the stock ledger and transaction details. The current Admin UI permits log deletion, so treat these records as operational history rather than a tamper-proof compliance archive. For regulated retention, export or preserve an independent controlled copy and raise the audit limitation with the system owner.

---

## 12. Backup and restore

### 12.1 Create and retain backups

Open **Administration → Backup & Restore**. The page shows the current schedule, backup location, snapshot history, record counts, integrity result, media file count, and size. Use **Run Weekly Backup Now** (or the current manual backup action) to create a snapshot immediately. A snapshot bundles database data, media uploads, and configuration. Verified snapshots are integrity checked. If the page shows AES-256 encryption, protect the encryption key separately; a backup without its required key cannot be restored.

The weekly schedule form can enable or disable automation, select day and 24-hour time, and set how many weekly snapshots to keep (1–104). On Windows, register or sync the Windows Task Scheduler task if the server must back up while the web app is closed. Confirm the task status and next run. The project also provides a separate daily PostgreSQL backup task; ask the system administrator to verify its schedule and destination. Do not assume that a saved schedule has successfully run: check that a new verified snapshot appears after its due time.

Download periodic ZIP copies and store them on a separate protected drive or approved network share. Backups may contain the database, documents, configuration, employee data, and secrets. Restrict access. The default retention values vary by backup type; check the current page and deployment configuration.

### 12.2 Restore a snapshot

Restore replaces the live database and media with the selected snapshot. Before confirming, verify the snapshot ID, date, integrity, and item/user counts. A pre-restore safety snapshot of current data is created automatically. Then:

1. In Backup & Restore, choose a verified snapshot and click **Restore**.
2. Confirm the operation and wait for the success or error message.
3. Reopen the app, verify the expected users, inventory, transactions, and uploaded documents, and confirm that users can sign in.
4. Record the recovery time and source snapshot according to local procedure.

To restore an off-site file, use **Restore From Uploaded Backup File**. The interface accepts ZIP, dump, encrypted, or SQLite backup types and enforces an upload size limit. Upload only a trusted, supported backup. A safety snapshot is created before replacement. If the web app is unavailable, the project includes an offline restore script; an administrator should stop the server first and follow the on-screen recovery guide or deployment runbook. After any restore, validate data before resuming transactions.

---

## 13. Status and stock reference

| Term | Meaning in normal operation |
| --- | --- |
| Available | In store and eligible for issue or transfer. |
| Issued | With an employee or other recipient. |
| Returned / Inspection | Received back and awaiting or undergoing inspection. |
| Faulty | Confirmed faulty or beyond repair, pending a final disposition. |
| Under Repair | Under internal repair, at a vendor, or repair completed pending reuse decision. |
| In Transit | Dispatched from the source territory and not yet received at destination. |
| Scrapped | Final scrapped quantity; excluded from active total stock. |
| Low Stock | Consumable item whose available balance is at or below its configured minimum. |
| Overdue | An outgoing issue with an expected return date in the past and outstanding quantity remaining. |

Stock movements should always be made through a transaction form or an approved stock adjustment. A manual quantity correction changes Available and records a ledger adjustment; it does not rewrite issued, returned, faulty, repair, or in-transit balances. When totals appear wrong, open the item ledger and related transactions first. Do not compensate with another issue, return, or adjustment until the original movement is understood.

---

## 14. Form validation and troubleshooting

| Message or symptom | What to check |
| --- | --- |
| Department does not belong to territory | Select a department whose parent territory matches the territory on the form. Check the department master if the correct choice is missing. |
| Railway line or storage location does not belong to territory | Choose a line/store attached to that territory, or correct the master data before retrying. |
| Quantity exceeds available or issued stock | Refresh the item detail and check concurrent transactions, outstanding issue quantity, and the selected return source. Enter only the current eligible balance. |
| Serialized item requires quantity 1 | A single-unit serialized item can be issued, returned from an issue, or transferred as one unit. Multi-unit serialized masters are not supported by every form as individual serial movements. |
| Serial number already exists | Check the Inventory Master and device serial register for duplicates, including case differences, then correct the file or item record. Do not invent a substitute serial. |
| Inward receipt did not increase stock | Check the receipt status and accepted quantity. Pending/Received is not posted; complete inspection. Rejected posts zero quantity. |
| Return did not become available | This is expected until inspection status changes to Ready for Reuse. Review the return detail and required transition remarks. |
| Transfer is not in destination stock | Check whether it was approved, dispatched, and received. Dispatch creates In Transit stock; only destination receipt creates the destination balance. |
| Import shows row errors | Download or review the batch summary, correct required values and references in the source workbook, then upload it again for a fresh preview. |
| Cannot upload a document | Verify the extension accepted by that field and the configured file-size limit. PO/MRN/STR documents accept PDF, JPG, or JPEG; general attachments allow the listed document and spreadsheet types. |
| Low-stock alert looks unexpected | Verify the item type, Available quantity, and minimum stock level. Low stock is based on Available balance and is intended for consumables. |
| Report cannot be opened by Viewer | Confirm both the report's shared flag and the global setting that allows Viewers to see shared reports. |
| Sign-in fails or account is unavailable | Check username spelling and case-insensitive uniqueness, whether the account is active, temporary sign-in throttling, and password status. Ask an Admin to reset the password if needed. |
| A button or page is unavailable | Confirm the account role. Viewer accounts are read-only; imports, stock changes, approvals, account management, settings, and restore are Admin-only. |
| A transaction ID was not shown after submit | Check the relevant register before retrying. Submission protection may have blocked a duplicate POST; do not resubmit until the first result is confirmed. |

**File handling:** the application enforces a default 20 MB upload cap for files. Inventory PO and warranty documents, MRNs, and STR documents accept PDF/JPG/JPEG. General inventory attachments additionally support PNG, DOC/DOCX, XLS/XLSX, CSV, and TXT. A deployment may override the size limit. Keep original documents in approved records storage.

**Manual data correction:** if a transaction was entered against the wrong item, quantity, territory, or employee, stop and ask an Admin to review its detail, ledger effects, and edit/delete restrictions. Do not use a second transaction to hide the first error. A stock ledger or activity-log row can currently be deleted without restoring stock, so ledger cleanup must be escalated and independently reconciled.

---

## 15. Daily operating checklist

### Start of shift

- Sign in with your own account and confirm the correct role.
- Check the system notice, low-stock items, overdue issues, and recent transactions.
- Confirm the selected item, territory, department, line, and location before creating a transaction.
- Check that receipts awaiting inspection and returns awaiting action are assigned to an authorized inspector.

### For each movement

- Match the physical unit and quantity to the item master and supporting document.
- Use the correct workflow: issue, inward, return, transfer, or controlled adjustment.
- Enter accurate employee, date, purpose/reason, source/destination, and document references.
- For inward, leave the default Pending Inspection unless approved inspection is actually being completed.
- For transfer, record approval before dispatch and confirm destination receipt only after physical receipt.
- Save the generated transaction ID and verify the resulting stock buckets in the transaction and item detail.

### End of shift or period

- Review pending inspections, open returns, in-transit transfers, and overdue issues.
- Reconcile physical stock and serials, especially for multi-unit serialized items and transfers.
- Review the day's audit/activity history and outstanding correction requests.
- Confirm that scheduled backups ran and that a recent verified snapshot exists; copy a backup off-site according to policy.
- Log out from shared devices.

---

## Document scope and project review

This manual reflects the forms, views, services, and templates present in RCIL_IMS_T2 as reviewed on 14 December 2026. Screen labels may vary slightly by role or deployment configuration. The companion **Project Review — Form Logic and Findings** document lists the issues found during review, including the approval bypass on transfer dispatch, the inward create/inspection shortcut, serialized-unit traceability gaps, and audit deletion behavior. Administrators should address high-risk findings before relying on those workflows for strict maker-checker, serial traceability, or immutable-audit controls.
