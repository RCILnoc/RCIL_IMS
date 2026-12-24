# Project Review — Form Logic and Findings

**Project:** RCIL_IMS_T2 / MPLS NOC IMS  
**Reviewed:** 14 December 2026 (Asia/Kolkata)  
**Review type:** Django source, form/service/view/template flow, configuration, existing automated tests, and isolated behavior reproductions  
**Code changes made:** None. The review produced documentation only.

## Executive summary

The Django configuration check passes, and the existing 46-test suite passes against an isolated in-memory SQLite test database. Core transaction services use atomic database operations and locking in several stock movement paths. The major risks are in workflow controls and records: inward receipts can be approved at creation, transfers can be dispatched before approval, multi-unit serials do not follow unit-level transactions, and Admins can delete ledger/audit rows. Deployment configuration also defaults to DEBUG enabled with a public fallback secret, and the example environment file disagrees with the README.

The configured PostgreSQL test run could not create its test database because the configured database account lacks database-creation permission. The suite was therefore run on SQLite; PostgreSQL-specific runtime behavior is not covered by that run.

## Findings

### F-01 — Production configuration can run with DEBUG enabled and a known fallback secret

**Severity: High — deployment/security risk**

`config/settings.py` defaults `DEBUG` to true and uses a hard-coded fallback `SECRET_KEY` when the environment variable is absent (`config/settings.py:34-39`). The example environment file sets `DEBUG=True` and configures PostgreSQL (`.env.example:2-10`). README section “Database Setup” says `.env` uses SQLite by default (`README.md:72`), which conflicts with `.env.example`. The current local `.env` inspected for this review also has DEBUG enabled. The production launcher starts Waitress but does not fail closed when DEBUG is true (`scripts/run_production_server.ps1`).

**Impact:** If an operator copies the example configuration or runs the production launcher without overriding the debug and secret settings, Django may expose debug diagnostics and the known fallback key can undermine session/signing protections.

**Recommended correction:** Default DEBUG to false; require a non-placeholder SECRET_KEY when DEBUG is false; make `.env.example`, README, and launch scripts agree on safe production values; add a launcher preflight that refuses DEBUG=true and missing/placeholder secrets in production mode. Add a deployment check to the runbook.

### F-02 — Inward inspection can be completed by the receipt creator

**Severity: High — inspection and maker-checker control gap**

`InwardReceiptForm` includes `inspection_status` and `accepted_quantity` on the create form (`inward/forms.py:8-16`). Its validation accepts final decisions such as Approved, Partially Accepted, or Rejected (`inward/forms.py:64-74`). `record_inward_receipt` posts accepted stock immediately when the creation status is Approved or Partially Accepted, sets the creator as both receiver and inspector, and stamps inspection time (`inventory/services.py:594-650`). The separate inspect action exists, but the form does not require the Pending/Received path first.

**Impact:** A receipt can bypass an independent inspection step. The system's record can show the same user receiving and approving stock, and approved stock is available immediately.

**Recommended correction:** On create, restrict status to Pending Inspection/Received and do not accept an accepted quantity. Require a separate inspection action for a final decision. If policy requires maker-checker, block the creator from inspecting their own receipt and retain the inspector identity.

### F-03 — Transfer dispatch is permitted before approval

**Severity: High — authorization workflow bypass**

The transfer detail template shows both Approve and Dispatch while status is Pending Approval (`templates/transfers/transfer_detail.html`, lifecycle actions). The service explicitly allows dispatch from either Pending Approval or Approved (`inventory/services.py:1093-1101`). When dispatched from Pending Approval, it assigns the dispatching user to `authorized_by` if no approver exists.

**Impact:** A transfer can move source stock into In Transit without an approval action. The resulting record may represent the dispatcher as the authorizer, defeating the intended approval stage and maker-checker separation.

**Recommended correction:** Permit dispatch only from Approved, hide the Dispatch button while Pending Approval, and require a distinct authorized user when maker-checker is required. Keep the state transition guarded in the service, not only the template.

### F-04 — Multi-unit serial records are not tied to issue, receipt, return, or transfer quantities

**Severity: High — asset traceability and reconciliation gap**

Inventory supports a separate `InventoryDeviceSerial` list for multi-unit masters (`inventory/services.py:144-298`). Outgoing, inward, and transfer forms only enforce quantity one for a single-unit serialized item; they do not select specific serial rows for multi-unit assets (`outgoing/forms.py:78`, `inward/forms.py:74`, `transfers/forms.py:72`). The outgoing serial field is optional free text. Returns also store an optional serial string and move quantity by bucket without validating it against the unit serial table (`returns/forms.py`). During receipt of a multi-unit transfer, the destination master is created with `has_device_serials` set but the receive path does not copy or move the source serial rows (`inventory/services.py:1153-1224`).

An isolated SQLite reproduction confirmed the behavior: after transferring one unit of a two-serial master and receiving it, the source still had both serial rows, while the destination had zero serial rows. An inward receipt also increased available quantity without adding a corresponding unit serial row.

**Impact:** Aggregate quantity can be correct while the recorded unit-level location and custody are wrong or absent. Duplicate/incorrect serial allocation across issue, return, receipt, and transfer cannot be reliably prevented or audited.

**Recommended correction:** Make stock movements select and lock specific serial records, record per-unit state/location and transaction links, validate serial count against quantity, move serial rows on receipt/transfer, and reconcile the serialized unit count with stock buckets. If unit-level tracking is not required for a specific item, model that explicitly instead of setting `has_device_serials` without maintaining the rows.

### F-05 — Admins can delete stock-ledger and activity-log evidence

**Severity: High — audit integrity and reconciliation risk**

`inventory.views.ledger_delete` deletes a `StockLedger` row and logs the deletion but does not reverse or recalculate stock (`inventory/views.py:894-911`). `audit.views.log_delete` allows an Admin to delete an `ActivityLog` row, then creates a new activity entry describing that deletion (`audit/views.py:60-79`). Since the new log is itself deletable, this is not an immutable chain.

**Impact:** Stock can remain unchanged after ledger evidence is removed, breaking reconciliation. Activity history can be selectively erased. This conflicts with any expectation of immutable or tamper-evident audit history.

**Recommended correction:** Remove ordinary delete actions for posted ledger and audit rows. Correct stock through compensating entries with reasons and linked references. If retention or correction is needed, use append-only events, signed exports, or external write-once storage and restrict retention administration separately.

### F-06 — Territory assignments do not scope users' read access

**Severity: Medium — possible data-scope/privacy mismatch**

Inventory list queries begin with all inventory and only apply territory filters when a request filter is supplied (`inventory/views.py:47-112`). User accounts store territory and department, but list views do not automatically constrain results by those account fields. Other read-only registers follow the same general pattern. The UI allows Viewers to read records across territories.

**Impact:** If a Viewer account is expected to see only its assigned territory, the present behavior exposes cross-territory data. This may be intentional for a central NOC, so confirm the access policy before treating it as a defect.

**Recommended correction:** If territory scoping is required, centralize an authorized queryset helper and apply it to every list, detail, search, export, report, and related-document endpoint. Add tests proving that a Viewer cannot query another territory by URL or filter parameter.

### F-07 — Saved reports are live query definitions, not frozen snapshots

**Severity: Medium — reporting expectation mismatch**

Saving a report stores its filter definition and row count (`reports/views.py:97-107`). Opening it reruns the current dataset from those filters (`reports/views.py:161-171`). As inventory changes, saved output changes while the saved row count can become stale.

**Impact:** Users may interpret a saved report as evidence of the result as it existed at generation time, although it is a reusable current-data query.

**Recommended correction:** Label saved reports as saved filters/live reports in the UI and manual. If historical evidence is required, save the generated rows or create a dated export/snapshot with retention controls.

### F-08 — Login throttling uses per-process memory

**Severity: Low to Medium — multi-process deployment limitation**

Django cache is configured as `LocMemCache` (`config/settings.py:183-186`). The login attempt/rate-limit counters are therefore local to each application process. With multiple Waitress workers or multiple app instances, counters are not shared.

**Impact:** A throttling limit can be bypassed across workers, and counters may reset when a process restarts. This is not a problem for a single-process deployment but should be revisited before horizontal scaling.

**Recommended correction:** Use a shared cache such as Redis or Memcached for deployments with multiple worker processes/instances, and verify that the authentication throttle uses that shared backend.

## Positive controls observed

- Django `manage.py check` reported no configuration issues under the active environment.
- Core stock-changing services use `transaction.atomic()` and `select_for_update()` in issue, inward, return, and transfer paths to reduce concurrent over-allocation.
- Forms validate positive quantities, current available/issued balances, same-territory department/line/store relationships, and single-unit serialized quantity constraints.
- Inward and return workflows have explicit status transitions; updates lock key fields after stock is posted or moved.
- User forms validate territory/department membership and protect the last active Admin from removal or demotion.
- File-upload validators restrict document extensions and apply a configurable size limit.

These controls do not resolve the findings above. In particular, passing the current tests does not establish independent inspection, approval enforcement, immutable logs, or per-unit serial movement.

## Verification performed

| Check | Result |
| --- | --- |
| `manage.py check` | Passed: no issues detected. |
| Existing test suite with configured PostgreSQL settings | Could not start the test database: the configured PostgreSQL account lacks permission to create a database. |
| Existing test suite with isolated in-memory SQLite | Passed: 46 tests, `OK`. This provides regression coverage for the SQLite execution path, not PostgreSQL-specific behavior. |
| Isolated serialized transfer/inward reproduction | Confirmed that quantities moved/posted while multi-unit serial rows did not move or get created; temporary SQLite database removed afterward. |
| Source edits | None. |

## Recommended fix order

1. Close the production configuration defaults and launcher preflight (F-01).
2. Enforce the inward inspection and transfer approval transitions in both form/UI and service layer (F-02, F-03).
3. Define and implement unit-level serial movement or explicitly constrain serialized multi-unit workflows (F-04).
4. Make ledger and audit history append-only for routine users (F-05).
5. Confirm whether territory-based Viewer scoping is a requirement, then enforce it consistently if needed (F-06).
6. Clarify saved-report semantics and select a shared cache if the app runs across processes (F-07, F-08).
7. Configure the PostgreSQL test account or test database so the suite can be run against the production database engine.
