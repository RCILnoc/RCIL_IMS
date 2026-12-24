from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, ProtectedError, Q
from django.utils import timezone

from audit.models import ActivityLog
from audit.services import log_activity
from inventory.models import InventoryAttachment, InventoryDeviceSerial, InventoryItem, StockLedger
from inventory.utils import invalidate_dashboard_cache


def _snapshot_buckets(item: InventoryItem) -> dict:
    return {
        'available': item.available_quantity,
        'issued': item.issued_quantity,
        'returned': item.returned_inspection_quantity,
        'faulty': item.faulty_quantity,
        'under_repair': item.under_repair_quantity,
        'in_transit': item.in_transit_quantity,
        'scrapped': item.scrapped_quantity,
        'total': item.total_quantity,
    }


def _create_ledger_entry(
    *,
    item: InventoryItem,
    before: dict,
    transaction_type: str,
    reference_id: str,
    quantity_changed: int,
    division,
    user,
    remarks: str = '',
) -> StockLedger:
    return StockLedger.objects.create(
        inventory_item=item,
        transaction_type=transaction_type,
        reference_id=reference_id,
        quantity_changed=quantity_changed,
        available_before=before['available'],
        available_after=item.available_quantity,
        issued_before=before['issued'],
        issued_after=item.issued_quantity,
        returned_before=before['returned'],
        returned_after=item.returned_inspection_quantity,
        faulty_before=before['faulty'],
        faulty_after=item.faulty_quantity,
        under_repair_before=before['under_repair'],
        under_repair_after=item.under_repair_quantity,
        in_transit_before=before['in_transit'],
        in_transit_after=item.in_transit_quantity,
        scrapped_before=before['scrapped'],
        scrapped_after=item.scrapped_quantity,
        total_before=before['total'],
        total_after=item.total_quantity,
        division=division,
        performed_by=user,
        remarks=remarks,
    )


@transaction.atomic
def create_inventory_item_with_stock(
    item: InventoryItem,
    *,
    initial_quantity: int,
    user,
    request=None,
    ledger_type=StockLedger.TransactionType.OPENING,
    remarks: str = '',
    attachment_files: list | None = None,
) -> InventoryItem:
    """Creates a new InventoryItem and posts its opening balance to StockLedger."""
    if initial_quantity < 0:
        raise ValidationError('Initial quantity cannot be negative.')
    item.initial_stock_quantity = initial_quantity
    if item.item_type == InventoryItem.ItemType.SERIALIZED and initial_quantity > 1:
        item.has_device_serials = True
        item.serial_number = None
        item.device_serial_number = ''
    if item.warranty_invoice_document and not item.warranty_invoice_uploaded_at:
        item.warranty_invoice_uploaded_by = user
        item.warranty_invoice_uploaded_at = timezone.now()

    item.available_quantity = initial_quantity
    item.issued_quantity = 0
    item.returned_inspection_quantity = 0
    item.faulty_quantity = 0
    item.under_repair_quantity = 0
    item.in_transit_quantity = 0
    item.scrapped_quantity = 0
    item.created_by = user
    item.sync_totals_and_status()
    item.full_clean()

    before = {
        'available': 0,
        'issued': 0,
        'returned': 0,
        'faulty': 0,
        'under_repair': 0,
        'in_transit': 0,
        'scrapped': 0,
        'total': 0,
    }
    item.save()

    for f in attachment_files or []:
        InventoryAttachment.objects.create(
            inventory_item=item,
            file=f,
            title=getattr(f, 'name', '')[:255],
            uploaded_by=user,
        )

    if initial_quantity > 0:
        _create_ledger_entry(
            item=item,
            before=before,
            transaction_type=ledger_type,
            reference_id=item.inventory_id,
            quantity_changed=initial_quantity,
            division=item.division,
            user=user,
            remarks=remarks or 'Initial inventory master stock registration',
        )

    log_activity(
        user=user,
        action=ActivityLog.Action.CREATE,
        module='Inventory Master',
        inventory_id=item.inventory_id,
        transaction_id=item.inventory_id,
        updated_value={'item_name': item.item_name, 'available_quantity': item.available_quantity},
        remarks=remarks or f'Created inventory item {item.item_name}',
        request=request,
    )
    invalidate_dashboard_cache()
    return item


@transaction.atomic
def save_device_serial_numbers(
    item_id: int,
    serial_numbers: list[str],
    *,
    device_serial_numbers: list[str] | None = None,
    master_serial_number: str | None = None,
    user,
    request=None,
):
    """Validates and saves/updates N unique (device_serial_number, serial_number) rows matching current active+scrapped units."""
    item = InventoryItem.objects.select_for_update().get(pk=item_id)
    existing_rows = list(item.device_serials.select_for_update().order_by('unit_index', 'id'))
    expected = max(item.total_quantity + item.scrapped_quantity, len(existing_rows))
    if expected < 1 or (not item.has_device_serials and expected <= 1):
        raise ValidationError('Serial number bulk entry only applies to items with quantity greater than 1.')

    cleaned = [(s or '').strip() for s in serial_numbers]
    if len(cleaned) != expected:
        raise ValidationError(f'Expected {expected} serial number(s), but received {len(cleaned)}.')
    if any(not s for s in cleaned):
        raise ValidationError('All required serial numbers must be entered.')

    cleaned_dsn: list[str] | None = None
    if device_serial_numbers is not None:
        cleaned_dsn = [(d or '').strip() for d in device_serial_numbers]
        if len(cleaned_dsn) != expected:
            raise ValidationError(f'Expected {expected} device serial number(s), but received {len(cleaned_dsn)}.')

    seen = set()
    for sn in cleaned:
        key = sn.lower()
        if key in seen:
            raise ValidationError(f'Duplicate serial number "{sn}" is not allowed.')
        seen.add(key)

    if cleaned_dsn is not None:
        seen_dsn = set()
        for dsn in cleaned_dsn:
            if not dsn:
                continue
            dkey = dsn.lower()
            if dkey in seen_dsn:
                raise ValidationError(f'Duplicate device serial number "{dsn}" is not allowed.')
            seen_dsn.add(dkey)

    q_check = Q()
    for sn in cleaned:
        q_check |= Q(serial_number__iexact=sn)

    if InventoryItem.objects.filter(q_check).exclude(pk=item.pk).exists():
        raise ValidationError('One or more serial numbers already exist in Inventory Master.')
    if InventoryDeviceSerial.objects.filter(q_check).exclude(inventory_item_id=item.pk).exists():
        raise ValidationError('One or more serial numbers are already assigned to another inventory record.')

    if cleaned_dsn is not None:
        non_empty_dsn = [d for d in cleaned_dsn if d]
        if non_empty_dsn:
            q_dsn_check = Q()
            for dsn in non_empty_dsn:
                q_dsn_check |= Q(device_serial_number__iexact=dsn)
            if InventoryItem.objects.filter(q_dsn_check).exclude(pk=item.pk).exists():
                raise ValidationError('One or more device serial numbers already exist in Inventory Master.')
            if InventoryDeviceSerial.objects.filter(q_dsn_check).exclude(inventory_item_id=item.pk).exists():
                raise ValidationError('One or more device serial numbers are already assigned to another inventory record.')

    # Two-phase safe in-place update to avoid uniq_device_serial_ci / uniq_device_devserial_ci collisions on swap
    changed_rows = []
    for idx, sn in enumerate(cleaned, start=1):
        row = existing_rows[idx - 1] if idx - 1 < len(existing_rows) else None
        target_dsn = cleaned_dsn[idx - 1] if cleaned_dsn is not None else (row.device_serial_number if row else '')
        if row is not None and (row.serial_number != sn or (cleaned_dsn is not None and row.device_serial_number != target_dsn)):
            changed_rows.append((row, sn, target_dsn))

    for row, sn, target_dsn in changed_rows:
        tmp_fields = []
        if row.serial_number != sn:
            row.serial_number = f'__TMP_SN_{item.pk}_{row.pk}__'
            tmp_fields.append('serial_number')
        if cleaned_dsn is not None and row.device_serial_number != target_dsn and row.device_serial_number:
            row.device_serial_number = ''
            tmp_fields.append('device_serial_number')
        if tmp_fields:
            row.save(update_fields=tmp_fields)

    to_create = []
    result_rows = []
    for idx, sn in enumerate(cleaned, start=1):
        row = existing_rows[idx - 1] if idx - 1 < len(existing_rows) else None
        target_dsn = cleaned_dsn[idx - 1] if cleaned_dsn is not None else (row.device_serial_number if row else '')
        if row is not None:
            row_fields = []
            if row.unit_index != idx:
                row.unit_index = idx
                row_fields.append('unit_index')
            if row.serial_number != sn:
                row.serial_number = sn
                row_fields.append('serial_number')
            if cleaned_dsn is not None and row.device_serial_number != target_dsn:
                row.device_serial_number = target_dsn
                row_fields.append('device_serial_number')
            if row_fields:
                row_fields.append('updated_at')
                row.save(update_fields=row_fields)
            result_rows.append(row)
        else:
            to_create.append(
                InventoryDeviceSerial(
                    inventory_item=item,
                    unit_index=idx,
                    serial_number=sn,
                    device_serial_number=target_dsn,
                    created_by=user,
                )
            )
    if to_create:
        created = InventoryDeviceSerial.objects.bulk_create(to_create)
        result_rows.extend(created)

    item.has_device_serials = True
    update_fields = ['has_device_serials', 'updated_at']
    if master_serial_number is not None:
        item.master_serial_number = master_serial_number.strip()
        update_fields.append('master_serial_number')
    item.save(update_fields=update_fields)

    log_activity(
        user=user,
        action=ActivityLog.Action.UPDATE,
        module='Inventory Device Serials',
        inventory_id=item.inventory_id,
        transaction_id=item.inventory_id,
        updated_value={
            'master_serial_number': item.master_serial_number,
            'serial_count': len(result_rows),
            'serials': cleaned[:20],
            'device_serials': (cleaned_dsn[:20] if cleaned_dsn is not None else []),
        },
        remarks=f'Saved {len(result_rows)} unique device serial numbers for {item.inventory_id}',
        request=request,
    )
    invalidate_dashboard_cache()
    return result_rows


@transaction.atomic
def update_inventory_item_with_stock(
    form,
    *,
    attachment_files: list | None = None,
    remove_attachment_ids: list[int] | None = None,
    user,
    request=None,
) -> tuple[InventoryItem, bool]:
    """
    Atomically updates an InventoryItem, safely adjusting total/available stock without
    accidentally deleting existing device serial records, and manages PO/Warranty/multi attachments.
    Returns (updated_item, needs_serial_entry).
    """
    orig = InventoryItem.objects.select_for_update().get(pk=form.instance.pk)
    old_meta = {
        'item_name': orig.item_name,
        'division': orig.division.division_code,
        'department': orig.department.department_code,
        'total_quantity': orig.total_quantity,
        'master_serial_number': orig.master_serial_number,
        'minimum_stock_level': orig.minimum_stock_level,
    }
    old_total = orig.total_quantity
    old_avail = orig.available_quantity
    allocated = (
        orig.issued_quantity
        + orig.returned_inspection_quantity
        + orig.faulty_quantity
        + orig.under_repair_quantity
        + orig.in_transit_quantity
    )

    updated = form.save(commit=False)
    # Handle explicit file removals when not uploading a replacement file
    if form.cleaned_data.get('remove_purchase_order_document') and 'purchase_order_document' not in form.changed_data:
        if updated.purchase_order_document:
            updated.purchase_order_document.delete(save=False)
        updated.purchase_order_document = None

    if 'warranty_invoice_document' in form.changed_data:
        if updated.warranty_invoice_document:
            updated.warranty_invoice_uploaded_by = user
            updated.warranty_invoice_uploaded_at = timezone.now()
        else:
            updated.warranty_invoice_uploaded_by = None
            updated.warranty_invoice_uploaded_at = None
    elif form.cleaned_data.get('remove_warranty_invoice_document'):
        if updated.warranty_invoice_document:
            updated.warranty_invoice_document.delete(save=False)
        updated.warranty_invoice_document = None
        updated.warranty_invoice_uploaded_by = None
        updated.warranty_invoice_uploaded_at = None

    new_qty = form.cleaned_data.get('quantity')
    if new_qty is None:
        new_qty = old_total
    if new_qty < allocated:
        raise ValidationError(
            f'Cannot reduce Total Quantity to {new_qty} because {allocated} unit(s) are currently allocated/issued/in transit.'
        )

    delta = new_qty - old_total
    needs_serial_entry = False
    if delta != 0:
        before = _snapshot_buckets(updated)
        updated.available_quantity = old_avail + delta
        if updated.initial_stock_quantity == old_total or updated.initial_stock_quantity == 0:
            updated.initial_stock_quantity = new_qty
        elif delta > 0:
            updated.initial_stock_quantity = max(new_qty, updated.initial_stock_quantity + delta)

        # Preserve single unit serials safely when expanding 1 -> >1 for Serialized items
        if updated.item_type == InventoryItem.ItemType.SERIALIZED and new_qty > 1 and not updated.has_device_serials:
            if updated.serial_number and not updated.device_serials.exists():
                preserved_sn = updated.serial_number.strip()
                preserved_dsn = (updated.device_serial_number or '').strip()
                updated.serial_number = None
                updated.device_serial_number = ''
                updated.has_device_serials = True
                updated.sync_totals_and_status()
                updated.full_clean()
                updated.save()
                InventoryDeviceSerial.objects.create(
                    inventory_item=updated,
                    unit_index=1,
                    serial_number=preserved_sn,
                    device_serial_number=preserved_dsn,
                    created_by=user,
                )
            else:
                updated.serial_number = None
                updated.device_serial_number = ''
                updated.has_device_serials = True
                updated.sync_totals_and_status()
                updated.full_clean()
                updated.save()
        else:
            if updated.has_device_serials:
                updated.serial_number = None
                updated.device_serial_number = ''
            elif new_qty <= 1 and updated.item_type == InventoryItem.ItemType.SERIALIZED and updated.serial_number:
                # Single unit keeps unique serial_number
                pass
            updated.sync_totals_and_status()
            updated.full_clean()
            updated.save()

        _create_ledger_entry(
            item=updated,
            before=before,
            transaction_type=StockLedger.TransactionType.ADJUSTMENT,
            reference_id=f'EDIT-{updated.inventory_id}',
            quantity_changed=delta,
            division=updated.division,
            user=user,
            remarks=f'Inventory edit updated total quantity from {old_total} to {new_qty}',
        )
    else:
        if updated.has_device_serials:
            updated.serial_number = None
            updated.device_serial_number = ''
        updated.sync_totals_and_status()
        updated.full_clean()
        updated.save()

    # Preserve existing attachments unless explicitly checked for removal
    if remove_attachment_ids:
        for att in InventoryAttachment.objects.filter(inventory_item=updated, pk__in=remove_attachment_ids):
            if att.file:
                att.file.delete(save=False)
            att.delete()

    for f in attachment_files or []:
        InventoryAttachment.objects.create(
            inventory_item=updated,
            file=f,
            title=getattr(f, 'name', '')[:255],
            uploaded_by=user,
        )

    required_serials = updated.total_quantity + updated.scrapped_quantity
    if (
        updated.item_type == InventoryItem.ItemType.SERIALIZED
        and updated.has_device_serials
        and required_serials > 1
        and updated.device_serials.count() < required_serials
    ):
        needs_serial_entry = True

    log_activity(
        user=user,
        action=ActivityLog.Action.UPDATE,
        module='Inventory Master',
        inventory_id=updated.inventory_id,
        transaction_id=updated.inventory_id,
        previous_value=old_meta,
        updated_value={
            'item_name': updated.item_name,
            'division': updated.division.division_code,
            'department': updated.department.department_code,
            'total_quantity': updated.total_quantity,
            'master_serial_number': updated.master_serial_number,
            'minimum_stock_level': updated.minimum_stock_level,
        },
        remarks=f'Updated inventory record for {updated.inventory_id}',
        request=request,
    )
    invalidate_dashboard_cache()
    return updated, needs_serial_entry


@transaction.atomic
def issue_outgoing_inventory(
    issue_obj,
    *,
    user,
    request=None,
    selected_device_serial_ids: list[int] | None = None,
    new_serial_numbers: list[str] | None = None,
):
    """Atomically validates and issues stock to an employee/department/line with serial lifecycle tracking."""
    from outgoing.models import OutgoingIssue

    item = InventoryItem.objects.select_for_update().get(pk=issue_obj.inventory_item_id)
    qty = issue_obj.quantity_issued

    if qty <= 0:
        raise ValidationError('Quantity issued must be greater than zero.')
    if item.inventory_status == InventoryItem.Status.SCRAPPED:
        raise ValidationError('Scrapped inventory cannot be issued.')
    if qty > item.available_quantity:
        raise ValidationError(
            f'Insufficient available stock for {item.inventory_id}. Requested {qty}, available {item.available_quantity}.'
        )

    selected_rows: list[InventoryDeviceSerial] = []
    extra_serial_strings: list[str] = []

    if item.item_type == InventoryItem.ItemType.SERIALIZED and not item.has_device_serials:
        if qty != 1:
            raise ValidationError('Serialized items must be issued in quantity of 1.')
        has_open_issue = OutgoingIssue.objects.filter(
            inventory_item=item,
            status__in=[
                OutgoingIssue.Status.ISSUED,
                OutgoingIssue.Status.IN_USE,
                OutgoingIssue.Status.PARTIALLY_RETURNED,
                OutgoingIssue.Status.OVERDUE,
            ],
        ).exists()
        if has_open_issue:
            raise ValidationError(f'Serialized item {item.inventory_id} ({item.serial_number}) already has an active issue.')
        if not issue_obj.serial_number and item.serial_number:
            issue_obj.serial_number = item.serial_number
    else:
        # Multi-unit serialized or consumable with optional/selected serial numbers
        raw_ids = []
        seen_ids = set()
        for raw_id in selected_device_serial_ids or []:
            if str(raw_id).isdigit():
                iv = int(raw_id)
                if iv not in seen_ids:
                    seen_ids.add(iv)
                    raw_ids.append(iv)

        if raw_ids:
            row_map = {
                r.pk: r
                for r in InventoryDeviceSerial.objects.select_for_update().filter(inventory_item=item, pk__in=raw_ids)
            }
            if len(row_map) != len(raw_ids):
                raise ValidationError('One or more selected serial numbers do not belong to the chosen inventory item.')
            for iv in raw_ids:
                row = row_map[iv]
                if row.status != InventoryDeviceSerial.UnitStatus.AVAILABLE:
                    raise ValidationError(
                        f'Serial number "{row.serial_number}" is currently {row.get_status_display()} and cannot be issued.'
                    )
                selected_rows.append(row)

        selected_sn_lower = {r.serial_number.lower() for r in selected_rows}
        candidate_tokens: list[str] = []
        seen_tokens = set(selected_sn_lower)
        for raw_new in list(new_serial_numbers or []) + [issue_obj.serial_number or '']:
            for tok in _parse_serial_tokens(raw_new):
                key = tok.lower()
                if key not in seen_tokens:
                    seen_tokens.add(key)
                    candidate_tokens.append(tok)

        tokens_to_create: list[str] = []
        for tok in candidate_tokens:
            existing_on_item = InventoryDeviceSerial.objects.select_for_update().filter(
                inventory_item=item,
                serial_number__iexact=tok,
            ).first()
            if existing_on_item is not None:
                if existing_on_item.status != InventoryDeviceSerial.UnitStatus.AVAILABLE:
                    raise ValidationError(
                        f'Serial number "{existing_on_item.serial_number}" is currently {existing_on_item.get_status_display()} and cannot be issued.'
                    )
                selected_rows.append(existing_on_item)
                selected_sn_lower.add(existing_on_item.serial_number.lower())
            else:
                if (
                    InventoryItem.objects.filter(serial_number__iexact=tok).exclude(pk=item.pk).exists()
                    or InventoryDeviceSerial.objects.filter(serial_number__iexact=tok).exclude(inventory_item=item).exists()
                ):
                    raise ValidationError(f'Serial number "{tok}" is already registered on another inventory record.')
                tokens_to_create.append(tok)

        total_serial_count = len(selected_rows) + len(tokens_to_create)
        if item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials:
            if total_serial_count != qty:
                raise ValidationError(
                    f'Serialized item {item.inventory_id} requires selecting or adding exactly {qty} unique serial number(s) before issuing (provided {total_serial_count}).'
                )
        elif len(selected_rows) > qty or (total_serial_count > qty):
            raise ValidationError(
                f'Number of selected/entered serial numbers ({total_serial_count}) cannot exceed quantity issued ({qty}).'
            )

        if tokens_to_create:
            if item.item_type == InventoryItem.ItemType.SERIALIZED or item.has_device_serials:
                max_idx = (
                    InventoryDeviceSerial.objects.filter(inventory_item=item).aggregate(m=Max('unit_index'))['m'] or 0
                )
                for offset, tok in enumerate(tokens_to_create, start=1):
                    created_row = InventoryDeviceSerial.objects.create(
                        inventory_item=item,
                        unit_index=max_idx + offset,
                        serial_number=tok,
                        status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
                        created_by=user,
                    )
                    selected_rows.append(created_row)
            else:
                extra_serial_strings.extend(tokens_to_create)

        combined_serials = [r.serial_number for r in selected_rows] + extra_serial_strings
        if combined_serials:
            issue_obj.serial_number = ', '.join(combined_serials)[:500]
        elif item.serial_number and not issue_obj.serial_number:
            issue_obj.serial_number = item.serial_number

    before = _snapshot_buckets(item)
    item.available_quantity -= qty
    item.issued_quantity += qty
    item.save()

    issue_obj.issued_by = user
    if not issue_obj.serial_number and item.serial_number:
        issue_obj.serial_number = item.serial_number
    issue_obj.save()

    for r in selected_rows:
        r.status = InventoryDeviceSerial.UnitStatus.ISSUED
        r.assigned_issue = issue_obj
        r.active_return = None
        r.save(update_fields=['status', 'assigned_issue', 'active_return', 'updated_at'])

    _create_ledger_entry(
        item=item,
        before=before,
        transaction_type=StockLedger.TransactionType.ISSUE,
        reference_id=issue_obj.transaction_id,
        quantity_changed=-qty,
        division=item.division,
        user=user,
        remarks=f'Issued {qty} to {issue_obj.recipient_name} ({issue_obj.employee_id})',
    )

    log_activity(
        user=user,
        action=ActivityLog.Action.ISSUE,
        module='Outgoing Inventory',
        inventory_id=item.inventory_id,
        transaction_id=issue_obj.transaction_id,
        previous_value={'available': before['available'], 'issued': before['issued']},
        updated_value={'available': item.available_quantity, 'issued': item.issued_quantity},
        remarks=f'Issued to {issue_obj.recipient_name} ({issue_obj.employee_id}) - {issue_obj.purpose_of_issue}',
        request=request,
    )
    invalidate_dashboard_cache()
    return issue_obj


@transaction.atomic
def cancel_outgoing_issue(issue_id: int, *, user, reason: str = '', request=None):
    """Cancels an unreturned outgoing issue and restores available stock."""
    from outgoing.models import OutgoingIssue

    issue = OutgoingIssue.objects.select_for_update().get(pk=issue_id)
    if issue.status in (OutgoingIssue.Status.CANCELLED, OutgoingIssue.Status.FULLY_RETURNED):
        raise ValidationError('This outgoing transaction cannot be cancelled.')
    if issue.quantity_returned > 0:
        raise ValidationError('Cannot cancel an issue that already has partial returns.')

    item = InventoryItem.objects.select_for_update().get(pk=issue.inventory_item_id)
    if item.issued_quantity < issue.quantity_issued:
        raise ValidationError('Issued stock bucket mismatch; cannot restore stock automatically.')

    before = _snapshot_buckets(item)
    item.issued_quantity -= issue.quantity_issued
    item.available_quantity += issue.quantity_issued
    item.save()

    old_status = issue.status
    issue.status = OutgoingIssue.Status.CANCELLED
    if reason:
        issue.handover_remarks = f"{issue.handover_remarks}\n[Cancelled]: {reason}".strip()
    issue.save()

    InventoryDeviceSerial.objects.filter(assigned_issue=issue).update(
        status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
        assigned_issue=None,
        updated_at=timezone.now(),
    )

    _create_ledger_entry(
        item=item,
        before=before,
        transaction_type=StockLedger.TransactionType.ISSUE_CANCEL,
        reference_id=issue.transaction_id,
        quantity_changed=issue.quantity_issued,
        division=item.division,
        user=user,
        remarks=reason or f'Cancelled outgoing issue {issue.transaction_id}',
    )

    log_activity(
        user=user,
        action=ActivityLog.Action.CANCEL,
        module='Outgoing Inventory',
        inventory_id=item.inventory_id,
        transaction_id=issue.transaction_id,
        previous_value={'status': old_status, 'available': before['available']},
        updated_value={'status': issue.status, 'available': item.available_quantity},
        remarks=reason or 'Cancelled outgoing issue and restored stock',
        request=request,
    )
    invalidate_dashboard_cache()
    return issue


def _register_inward_serials(
    item: InventoryItem,
    new_serial_numbers: list[str] | None,
    accepted_qty: int,
    *,
    user,
    inward_receipt=None,
) -> list[InventoryDeviceSerial]:
    """Register per-unit device serial numbers during inward stock posting (mandatory for multi-unit serialized)."""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in new_serial_numbers or []:
        for tok in _parse_serial_tokens(raw):
            key = tok.lower()
            if key not in seen:
                seen.add(key)
                tokens.append(tok)
    if item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials and accepted_qty > 0:
        if len(tokens) != accepted_qty:
            raise ValidationError(
                f'Multi-unit serialized item {item.inventory_id} requires entering {accepted_qty} unique serial number(s) when accepting inward stock (provided {len(tokens)}).'
            )
    if not tokens:
        return []
    if len(tokens) > accepted_qty:
        raise ValidationError(
            f'Provided {len(tokens)} serial number(s), which exceeds accepted inward quantity ({accepted_qty}).'
        )
    q_dup = Q()
    for tok in tokens:
        q_dup |= Q(serial_number__iexact=tok)
    if InventoryItem.objects.filter(q_dup).exists():
        raise ValidationError('One or more inward serial numbers already exist in Inventory Master.')
    existing = InventoryDeviceSerial.objects.filter(q_dup).values_list('serial_number', flat=True).first()
    if existing:
        raise ValidationError(f'Serial number "{existing}" is already registered on an inventory unit.')

    if not item.has_device_serials and item.item_type == InventoryItem.ItemType.SERIALIZED:
        item.has_device_serials = True
        item.save(update_fields=['has_device_serials', 'updated_at'])

    start_idx = (item.device_serials.aggregate(m=Max('unit_index'))['m'] or 0) + 1
    rows = [
        InventoryDeviceSerial(
            inventory_item=item,
            unit_index=start_idx + offset,
            serial_number=tok,
            status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
            source_inward_receipt=inward_receipt,
            created_by=user,
        )
        for offset, tok in enumerate(tokens)
    ]
    return InventoryDeviceSerial.objects.bulk_create(rows)


@transaction.atomic
def record_inward_receipt(
    receipt_obj,
    *,
    user,
    request=None,
    new_serial_numbers: list[str] | None = None,
    allow_direct_post: bool = False,
):
    """Records an inward receipt; requires Inspection Gate unless allow_direct_post=True for bulk import."""
    from inward.models import InwardReceipt

    item = InventoryItem.objects.select_for_update().get(pk=receipt_obj.inventory_item_id)
    qty = receipt_obj.quantity_received

    if qty <= 0:
        raise ValidationError('Quantity received must be greater than zero.')
    if not allow_direct_post and receipt_obj.inspection_status not in (
        InwardReceipt.InspectionStatus.PENDING_INSPECTION,
        InwardReceipt.InspectionStatus.RECEIVED,
    ):
        raise ValidationError(
            'New inward receipts must be recorded as Pending Inspection or Received (Uninspected) first, then finalized via the Inspection Gate.'
        )
    if item.item_type == InventoryItem.ItemType.SERIALIZED and not item.has_device_serials:
        if qty != 1:
            raise ValidationError('Serialized items can only receive quantity 1.')
        if (
            receipt_obj.inspection_status in (InwardReceipt.InspectionStatus.APPROVED, InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED)
            and (item.total_quantity + item.scrapped_quantity) >= 1
        ):
            raise ValidationError(f'Serialized item {item.inventory_id} already holds an active unit.')

    status = receipt_obj.inspection_status
    if status == InwardReceipt.InspectionStatus.APPROVED:
        receipt_obj.accepted_quantity = qty
        receipt_obj.rejected_quantity = 0
    elif status == InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED:
        acc = receipt_obj.accepted_quantity
        if acc <= 0 or acc >= qty:
            raise ValidationError('For Partially Accepted status, accepted quantity must be between 1 and total received.')
        receipt_obj.rejected_quantity = qty - acc
    elif status == InwardReceipt.InspectionStatus.REJECTED:
        receipt_obj.accepted_quantity = 0
        receipt_obj.rejected_quantity = qty
        receipt_obj.inspected_by = user
        receipt_obj.inspected_at = timezone.now()
    else:
        receipt_obj.accepted_quantity = 0
        receipt_obj.rejected_quantity = 0

    receipt_obj.received_by = user
    if not receipt_obj.item_category_id:
        receipt_obj.item_category = item.category

    should_post = status in (
        InwardReceipt.InspectionStatus.APPROVED,
        InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
    ) and receipt_obj.accepted_quantity > 0

    if should_post:
        before = _snapshot_buckets(item)
        item.available_quantity += receipt_obj.accepted_quantity
        if item.inventory_status == InventoryItem.Status.SCRAPPED and item.available_quantity > 0:
            item.inventory_condition = receipt_obj.item_condition
        item.save()
        receipt_obj.stock_posted = True
        receipt_obj.inspected_by = user
        receipt_obj.inspected_at = timezone.now()
        receipt_obj.save()
        _register_inward_serials(
            item,
            new_serial_numbers,
            receipt_obj.accepted_quantity,
            user=user,
            inward_receipt=receipt_obj,
        )
    else:
        receipt_obj.save()

    if should_post:
        _create_ledger_entry(
            item=item,
            before=before,
            transaction_type=StockLedger.TransactionType.INWARD,
            reference_id=receipt_obj.transaction_id,
            quantity_changed=receipt_obj.accepted_quantity,
            division=receipt_obj.receiving_division,
            user=user,
            remarks=f'Inward {receipt_obj.get_inward_type_display()}: {receipt_obj.reason_for_receiving}',
        )

    log_activity(
        user=user,
        action=ActivityLog.Action.RECEIVE,
        module='Inward Inventory',
        inventory_id=item.inventory_id,
        transaction_id=receipt_obj.transaction_id,
        updated_value={
            'inspection_status': receipt_obj.inspection_status,
            'quantity_received': qty,
            'accepted_quantity': receipt_obj.accepted_quantity,
            'stock_posted': receipt_obj.stock_posted,
        },
        remarks=f'From: {receipt_obj.received_from} | Reason: {receipt_obj.reason_for_receiving}',
        request=request,
    )
    invalidate_dashboard_cache()
    return receipt_obj


@transaction.atomic
def inspect_inward_receipt(
    receipt_id: int,
    *,
    inspection_status: str,
    accepted_quantity: int = 0,
    remarks: str = '',
    user,
    request=None,
    new_serial_numbers: list[str] | None = None,
):
    """Performs inspection on a pending/received inward entry and posts accepted quantity once."""
    from inward.models import InwardReceipt

    receipt = InwardReceipt.objects.select_for_update().get(pk=receipt_id)
    if receipt.stock_posted or receipt.inspection_status in (
        InwardReceipt.InspectionStatus.APPROVED,
        InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED,
        InwardReceipt.InspectionStatus.REJECTED,
    ):
        raise ValidationError('This inward receipt has already completed inspection.')

    item = InventoryItem.objects.select_for_update().get(pk=receipt.inventory_item_id)
    old_status = receipt.inspection_status
    qty = receipt.quantity_received

    if inspection_status == InwardReceipt.InspectionStatus.APPROVED:
        accepted = qty
        rejected = 0
    elif inspection_status == InwardReceipt.InspectionStatus.PARTIALLY_ACCEPTED:
        accepted = accepted_quantity
        if accepted <= 0 or accepted >= qty:
            raise ValidationError('Accepted quantity must be between 1 and total quantity received for partial acceptance.')
        rejected = qty - accepted
    elif inspection_status == InwardReceipt.InspectionStatus.REJECTED:
        accepted = 0
        rejected = qty
    else:
        raise ValidationError('Invalid final inspection status.')

    receipt.inspection_status = inspection_status
    receipt.accepted_quantity = accepted
    receipt.rejected_quantity = rejected
    receipt.inspected_by = user
    receipt.inspected_at = timezone.now()
    if remarks:
        receipt.remarks = f"{receipt.remarks}\n[Inspection]: {remarks}".strip()

    if accepted > 0:
        if (
            item.item_type == InventoryItem.ItemType.SERIALIZED
            and not item.has_device_serials
            and (item.total_quantity + item.scrapped_quantity) >= 1
        ):
            raise ValidationError(f'Serialized item {item.inventory_id} already holds an active unit.')
        before = _snapshot_buckets(item)
        item.available_quantity += accepted
        if item.inventory_status == InventoryItem.Status.SCRAPPED and item.available_quantity > 0:
            item.inventory_condition = receipt.item_condition
        item.save()
        receipt.stock_posted = True
        receipt.save()
        _register_inward_serials(
            item,
            new_serial_numbers,
            accepted,
            user=user,
            inward_receipt=receipt,
        )
        _create_ledger_entry(
            item=item,
            before=before,
            transaction_type=StockLedger.TransactionType.INWARD,
            reference_id=receipt.transaction_id,
            quantity_changed=accepted,
            division=receipt.receiving_division,
            user=user,
            remarks=remarks or f'Inward inspection {inspection_status}',
        )
    else:
        receipt.save()

    log_activity(
        user=user,
        action=ActivityLog.Action.INSPECT,
        module='Inward Inventory',
        inventory_id=item.inventory_id,
        transaction_id=receipt.transaction_id,
        previous_value={'inspection_status': old_status},
        updated_value={
            'inspection_status': receipt.inspection_status,
            'accepted_quantity': accepted,
            'rejected_quantity': rejected,
        },
        remarks=remarks or f'Inward inspection completed ({receipt.get_inspection_status_display()})',
        request=request,
    )
    invalidate_dashboard_cache()
    return receipt


def _parse_serial_tokens(raw: str) -> list[str]:
    """Splits a comma/semicolon/newline-delimited serial string into unique trimmed tokens preserving order."""
    import re
    if not raw:
        return []
    tokens = []
    seen = set()
    for part in re.split(r'[,\;\r\n]+', str(raw)):
        val = part.strip()
        if not val:
            continue
        key = val.lower()
        if key not in seen:
            seen.add(key)
            tokens.append(val)
    return tokens


def _sync_return_device_serials(ret, item: InventoryItem, new_status: str):
    """Keeps InventoryDeviceSerial unit statuses synchronized across return/repair transitions."""
    from returns.models import ReturnedFaultyItem

    RS = ReturnedFaultyItem.RepairStatus
    US = InventoryDeviceSerial.UnitStatus
    status_map = {
        RS.PENDING_INSPECTION: (US.RETURNED_INSPECTION, ret),
        RS.CONFIRMED_FAULTY: (US.FAULTY, ret),
        RS.BEYOND_REPAIR: (US.FAULTY, ret),
        RS.UNDER_REPAIR: (US.UNDER_REPAIR, ret),
        RS.SENT_TO_VENDOR: (US.UNDER_REPAIR, ret),
        RS.REPAIR_COMPLETED: (US.AVAILABLE, None),
        RS.READY_FOR_REUSE: (US.AVAILABLE, None),
        RS.SCRAPPED: (US.SCRAPPED, ret),
    }
    target_unit_status, target_return = status_map[new_status]

    rows = list(InventoryDeviceSerial.objects.select_for_update().filter(active_return=ret))
    if not rows and ret.serial_number:
        tokens = _parse_serial_tokens(ret.serial_number)
        if tokens:
            q_sn = Q()
            for tok in tokens:
                q_sn |= Q(serial_number__iexact=tok)
            rows = list(
                InventoryDeviceSerial.objects.select_for_update().filter(
                    q_sn,
                    inventory_item=item,
                    assigned_issue__isnull=True,
                )
            )
    for row in rows:
        row.status = target_unit_status
        row.active_return = target_return
        row.assigned_issue = None
        row.save(update_fields=['status', 'active_return', 'assigned_issue', 'updated_at'])


def _bucket_attr_for_repair_status(repair_status: str) -> str:
    from returns.models import ReturnedFaultyItem

    mapping = {
        ReturnedFaultyItem.RepairStatus.PENDING_INSPECTION: 'returned_inspection_quantity',
        ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY: 'faulty_quantity',
        ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR: 'faulty_quantity',
        ReturnedFaultyItem.RepairStatus.UNDER_REPAIR: 'under_repair_quantity',
        ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR: 'under_repair_quantity',
        ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED: 'available_quantity',
        ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE: 'available_quantity',
        ReturnedFaultyItem.RepairStatus.SCRAPPED: 'scrapped_quantity',
    }
    return mapping[repair_status]


def get_allowed_return_transitions(current_status: str):
    from returns.models import ReturnedFaultyItem

    RS = ReturnedFaultyItem.RepairStatus
    transitions = {
        RS.PENDING_INSPECTION: [
            RS.CONFIRMED_FAULTY,
            RS.UNDER_REPAIR,
            RS.SENT_TO_VENDOR,
            RS.BEYOND_REPAIR,
            RS.READY_FOR_REUSE,
            RS.SCRAPPED,
        ],
        RS.CONFIRMED_FAULTY: [
            RS.UNDER_REPAIR,
            RS.SENT_TO_VENDOR,
            RS.REPAIR_COMPLETED,
            RS.BEYOND_REPAIR,
            RS.SCRAPPED,
        ],
        RS.UNDER_REPAIR: [
            RS.REPAIR_COMPLETED,
            RS.SENT_TO_VENDOR,
            RS.CONFIRMED_FAULTY,
            RS.BEYOND_REPAIR,
            RS.SCRAPPED,
        ],
        RS.SENT_TO_VENDOR: [
            RS.REPAIR_COMPLETED,
            RS.UNDER_REPAIR,
            RS.CONFIRMED_FAULTY,
            RS.BEYOND_REPAIR,
            RS.SCRAPPED,
        ],
        RS.REPAIR_COMPLETED: [
            RS.READY_FOR_REUSE,
            RS.CONFIRMED_FAULTY,
            RS.UNDER_REPAIR,
        ],
        RS.BEYOND_REPAIR: [
            RS.SCRAPPED,
        ],
        RS.READY_FOR_REUSE: [],
        RS.SCRAPPED: [],
    }
    return transitions.get(current_status, [])


@transaction.atomic
def record_return_and_faulty(
    return_obj,
    *,
    user,
    request=None,
    selected_device_serial_ids: list[int] | None = None,
):
    """Records a return and places returned stock strictly into inspection stock first."""
    from outgoing.models import OutgoingIssue
    from returns.models import ReturnedFaultyItem

    item = InventoryItem.objects.select_for_update().get(pk=return_obj.inventory_item_id)
    qty = return_obj.returned_quantity

    if qty <= 0:
        raise ValidationError('Returned quantity must be greater than zero.')

    issue = None
    if return_obj.outgoing_issue_id:
        issue = OutgoingIssue.objects.select_for_update().get(pk=return_obj.outgoing_issue_id)
        if issue.inventory_item_id != item.id:
            raise ValidationError('Linked outgoing issue does not match the selected inventory item.')
        if issue.status == OutgoingIssue.Status.CANCELLED:
            raise ValidationError('Cannot record a return against a cancelled issue.')
        if qty > issue.remaining_quantity:
            raise ValidationError(
                f'Returned quantity ({qty}) exceeds unreturned quantity ({issue.remaining_quantity}) on {issue.transaction_id}.'
            )
        return_obj.return_source = ReturnedFaultyItem.ReturnSource.FROM_ISSUED
        if not return_obj.original_issue_date:
            return_obj.original_issue_date = issue.issue_date

    # Resolve any specific returned InventoryDeviceSerial rows
    ret_rows: list[InventoryDeviceSerial] = []
    raw_ids = []
    seen_ids = set()
    for raw_id in selected_device_serial_ids or []:
        if str(raw_id).isdigit():
            iv = int(raw_id)
            if iv not in seen_ids:
                seen_ids.add(iv)
                raw_ids.append(iv)

    if raw_ids:
        row_map = {
            r.pk: r
            for r in InventoryDeviceSerial.objects.select_for_update().filter(inventory_item=item, pk__in=raw_ids)
        }
        if len(row_map) != len(raw_ids):
            raise ValidationError('One or more selected serial numbers do not belong to the chosen inventory item.')
        if len(raw_ids) != qty:
            raise ValidationError(
                f'Selected {len(raw_ids)} serial number(s), which must match returned quantity ({qty}).'
            )
        for iv in raw_ids:
            row = row_map[iv]
            if issue is not None and row.assigned_issue_id != issue.pk:
                raise ValidationError(f'Serial "{row.serial_number}" is not assigned to issue {issue.transaction_id}.')
            expected_status = (
                InventoryDeviceSerial.UnitStatus.ISSUED
                if return_obj.return_source == ReturnedFaultyItem.ReturnSource.FROM_ISSUED
                else InventoryDeviceSerial.UnitStatus.AVAILABLE
            )
            if row.status != expected_status:
                raise ValidationError(
                    f'Serial "{row.serial_number}" is currently {row.get_status_display()} and cannot be returned from this source.'
                )
            if expected_status == InventoryDeviceSerial.UnitStatus.AVAILABLE and row.active_transfer_id is not None:
                raise ValidationError(
                    f'Serial "{row.serial_number}" is reserved on pending transfer {row.active_transfer.transfer_id}.'
                )
            ret_rows.append(row)
    elif return_obj.serial_number:
        tokens = _parse_serial_tokens(return_obj.serial_number)
        if tokens:
            q_sn = Q()
            for tok in tokens:
                q_sn |= Q(serial_number__iexact=tok)
            qs_sn = InventoryDeviceSerial.objects.select_for_update().filter(q_sn, inventory_item=item)
            if issue is not None:
                qs_sn = qs_sn.filter(assigned_issue=issue, status=InventoryDeviceSerial.UnitStatus.ISSUED)
            elif return_obj.return_source == ReturnedFaultyItem.ReturnSource.FROM_ISSUED:
                qs_sn = qs_sn.filter(status=InventoryDeviceSerial.UnitStatus.ISSUED)
            else:
                qs_sn = qs_sn.filter(status=InventoryDeviceSerial.UnitStatus.AVAILABLE, active_transfer__isnull=True)
            matched = list(qs_sn)
            if matched and len(matched) <= qty:
                ret_rows = matched

    if item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials and len(ret_rows) != qty:
        raise ValidationError(
            f'Multi-unit serialized item {item.inventory_id} requires selecting {qty} valid serial number(s) to return.'
        )

    before = _snapshot_buckets(item)
    if return_obj.return_source == ReturnedFaultyItem.ReturnSource.FROM_ISSUED:
        if qty > item.issued_quantity:
            raise ValidationError(
                f'Issued quantity ({item.issued_quantity}) on {item.inventory_id} is less than returned quantity ({qty}).'
            )
        item.issued_quantity -= qty
    else:
        if qty > item.available_quantity:
            raise ValidationError(
                f'Available store quantity ({item.available_quantity}) on {item.inventory_id} is less than returned quantity ({qty}).'
            )
        item.available_quantity -= qty

    # Rule: Returned inventory ALWAYS enters inspection stock first
    item.returned_inspection_quantity += qty
    if item.item_type == InventoryItem.ItemType.SERIALIZED:
        item.inventory_condition = return_obj.physical_condition
    item.save()

    return_obj.repair_status = ReturnedFaultyItem.RepairStatus.PENDING_INSPECTION
    return_obj.received_by = user
    if ret_rows:
        return_obj.serial_number = ', '.join(r.serial_number for r in ret_rows)[:500]
    elif not return_obj.serial_number and item.serial_number:
        return_obj.serial_number = item.serial_number
    return_obj.save()

    for r in ret_rows:
        r.status = InventoryDeviceSerial.UnitStatus.RETURNED_INSPECTION
        r.assigned_issue = None
        r.active_return = return_obj
        r.save(update_fields=['status', 'assigned_issue', 'active_return', 'updated_at'])

    if issue is not None:
        issue.quantity_returned += qty
        if issue.quantity_returned >= issue.quantity_issued:
            issue.status = OutgoingIssue.Status.FULLY_RETURNED
            issue.actual_return_date = return_obj.return_date
        else:
            issue.status = OutgoingIssue.Status.PARTIALLY_RETURNED
        issue.save()

    _create_ledger_entry(
        item=item,
        before=before,
        transaction_type=StockLedger.TransactionType.RETURN,
        reference_id=return_obj.transaction_id,
        quantity_changed=qty,
        division=return_obj.division,
        user=user,
        remarks=f'Returned ({return_obj.get_reason_for_return_display()}) -> Pending Inspection',
    )

    log_activity(
        user=user,
        action=ActivityLog.Action.RETURN,
        module='Returned & Faulty',
        inventory_id=item.inventory_id,
        transaction_id=return_obj.transaction_id,
        previous_value={'issued': before['issued'], 'returned_inspection': before['returned']},
        updated_value={'issued': item.issued_quantity, 'returned_inspection': item.returned_inspection_quantity},
        remarks=f'Reason: {return_obj.get_reason_for_return_display()} | {return_obj.fault_description}',
        request=request,
    )
    invalidate_dashboard_cache()
    return return_obj


@transaction.atomic
def transition_return_repair_status(
    return_id: int,
    *,
    new_status: str,
    inspection_remarks: str = '',
    final_remarks: str = '',
    user,
    request=None,
):
    """Transitions a returned item through inspection, repair, approval for reuse, or scrap."""
    from returns.models import ReturnedFaultyItem

    ret = ReturnedFaultyItem.objects.select_for_update().get(pk=return_id)
    old_status = ret.repair_status
    allowed = get_allowed_return_transitions(old_status)
    if new_status not in allowed:
        raise ValidationError(
            f'Invalid transition from {ret.get_repair_status_display()} to {ReturnedFaultyItem.RepairStatus(new_status).label}.'
        )

    item = InventoryItem.objects.select_for_update().get(pk=ret.inventory_item_id)
    qty = ret.returned_quantity
    old_bucket = _bucket_attr_for_repair_status(old_status)
    new_bucket = _bucket_attr_for_repair_status(new_status)

    current_old_val = getattr(item, old_bucket)
    if current_old_val < qty:
        raise ValidationError(
            f'Stock bucket mismatch on {item.inventory_id}: {old_bucket} has {current_old_val}, expected >= {qty}.'
        )

    before = _snapshot_buckets(item)
    if old_bucket != new_bucket:
        setattr(item, old_bucket, current_old_val - qty)
        setattr(item, new_bucket, getattr(item, new_bucket) + qty)

    if item.item_type == InventoryItem.ItemType.SERIALIZED:
        if new_status in (
            ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
            ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
        ):
            item.inventory_condition = InventoryItem.Condition.GOOD
        elif new_status in (ReturnedFaultyItem.RepairStatus.UNDER_REPAIR, ReturnedFaultyItem.RepairStatus.SENT_TO_VENDOR):
            item.inventory_condition = InventoryItem.Condition.UNDER_REPAIR
        elif new_status == ReturnedFaultyItem.RepairStatus.CONFIRMED_FAULTY:
            item.inventory_condition = InventoryItem.Condition.FAULTY
        elif new_status in (ReturnedFaultyItem.RepairStatus.BEYOND_REPAIR, ReturnedFaultyItem.RepairStatus.SCRAPPED):
            item.inventory_condition = InventoryItem.Condition.BEYOND_REPAIR

    item.save()
    _sync_return_device_serials(ret, item, new_status)

    ret.repair_status = new_status
    ret.inspected_by = user
    ret.inspected_at = timezone.now()
    if inspection_remarks:
        ret.inspection_remarks = f"{ret.inspection_remarks}\n[{new_status}]: {inspection_remarks}".strip()
    if final_remarks:
        ret.final_remarks = final_remarks
    if new_status in (
        ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
        ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
        ReturnedFaultyItem.RepairStatus.SCRAPPED,
    ):
        ret.resolved_at = timezone.now()
    elif old_status == ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED:
        ret.resolved_at = None
    ret.save()

    RS = ReturnedFaultyItem.RepairStatus
    ledger_type_map = {
        RS.CONFIRMED_FAULTY: StockLedger.TransactionType.INSPECTION_FAULTY,
        RS.BEYOND_REPAIR: StockLedger.TransactionType.INSPECTION_FAULTY,
        RS.UNDER_REPAIR: StockLedger.TransactionType.SENT_REPAIR,
        RS.SENT_TO_VENDOR: StockLedger.TransactionType.SENT_REPAIR,
        RS.REPAIR_COMPLETED: StockLedger.TransactionType.REPAIR_COMPLETED,
        RS.READY_FOR_REUSE: StockLedger.TransactionType.REPAIR_APPROVED,
        RS.SCRAPPED: StockLedger.TransactionType.SCRAP,
    }
    qty_delta = -qty if new_status == RS.SCRAPPED else (item.available_quantity - before['available'])

    _create_ledger_entry(
        item=item,
        before=before,
        transaction_type=ledger_type_map[new_status],
        reference_id=ret.transaction_id,
        quantity_changed=qty_delta,
        division=ret.division,
        user=user,
        remarks=inspection_remarks or f'Status updated: {old_status} -> {new_status}',
    )

    action_type = ActivityLog.Action.REPAIR if new_status in (RS.UNDER_REPAIR, RS.SENT_TO_VENDOR, RS.REPAIR_COMPLETED) else ActivityLog.Action.INSPECT
    log_activity(
        user=user,
        action=action_type,
        module='Returned & Faulty',
        inventory_id=item.inventory_id,
        transaction_id=ret.transaction_id,
        previous_value={'repair_status': old_status, 'available': before['available'], 'faulty': before['faulty']},
        updated_value={'repair_status': new_status, 'available': item.available_quantity, 'faulty': item.faulty_quantity},
        remarks=inspection_remarks or final_remarks or f'Transitioned to {ret.get_repair_status_display()}',
        request=request,
    )
    invalidate_dashboard_cache()
    return ret


@transaction.atomic
def create_inter_division_transfer(
    transfer_obj,
    *,
    user,
    request=None,
    selected_device_serial_ids: list[int] | None = None,
):
    """Creates an inter-division transfer request without deducting stock until dispatch."""
    from transfers.models import InterDivisionTransfer

    item = InventoryItem.objects.select_for_update().get(pk=transfer_obj.inventory_item_id)
    qty = transfer_obj.quantity_transferred

    if qty <= 0:
        raise ValidationError('Quantity transferred must be greater than zero.')
    if transfer_obj.sending_division_id == transfer_obj.receiving_division_id:
        raise ValidationError('Sending and receiving divisions must be different for inter-division transfers.')
    if item.division_id != transfer_obj.sending_division_id:
        raise ValidationError('Selected inventory item does not belong to the sending division.')
    if item.item_type == InventoryItem.ItemType.SERIALIZED and not item.has_device_serials and qty != 1:
        raise ValidationError('Serialized items can only be transferred in quantity 1.')
    if qty > item.available_quantity:
        raise ValidationError(
            f'Insufficient available stock to initiate transfer. Available: {item.available_quantity}, Requested: {qty}.'
        )

    trf_rows: list[InventoryDeviceSerial] = []
    raw_ids = []
    seen_ids = set()
    for raw_id in selected_device_serial_ids or []:
        if str(raw_id).isdigit():
            iv = int(raw_id)
            if iv not in seen_ids:
                seen_ids.add(iv)
                raw_ids.append(iv)

    if raw_ids:
        row_map = {
            r.pk: r
            for r in InventoryDeviceSerial.objects.select_for_update().filter(inventory_item=item, pk__in=raw_ids)
        }
        if len(row_map) != len(raw_ids):
            raise ValidationError('One or more selected serial numbers do not belong to the chosen inventory item.')
        if len(raw_ids) != qty:
            raise ValidationError(f'Selected {len(raw_ids)} serial number(s), which must match transfer quantity ({qty}).')
        for iv in raw_ids:
            row = row_map[iv]
            if row.status != InventoryDeviceSerial.UnitStatus.AVAILABLE or row.active_transfer_id is not None:
                raise ValidationError(f'Serial "{row.serial_number}" is not available for transfer.')
            trf_rows.append(row)
    elif transfer_obj.serial_number:
        tokens = _parse_serial_tokens(transfer_obj.serial_number)
        if tokens:
            q_sn = Q()
            for tok in tokens:
                q_sn |= Q(serial_number__iexact=tok)
            matched = list(
                InventoryDeviceSerial.objects.select_for_update().filter(
                    q_sn,
                    inventory_item=item,
                    status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
                    active_transfer__isnull=True,
                )
            )
            if matched and len(matched) <= qty:
                trf_rows = matched

    if item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials and len(trf_rows) != qty:
        raise ValidationError(
            f'Multi-unit serialized item {item.inventory_id} requires selecting {qty} available serial number(s) to transfer.'
        )

    if trf_rows:
        transfer_obj.serial_number = ', '.join(r.serial_number for r in trf_rows)[:500]
    elif item.serial_number and not transfer_obj.serial_number:
        transfer_obj.serial_number = item.serial_number

    transfer_obj.created_by = user
    transfer_obj.status = InterDivisionTransfer.Status.PENDING_APPROVAL
    transfer_obj.save()

    for row in trf_rows:
        row.active_transfer = transfer_obj
        row.save(update_fields=['active_transfer', 'updated_at'])

    log_activity(
        user=user,
        action=ActivityLog.Action.TRANSFER,
        module='Inter-Division Transfer',
        inventory_id=item.inventory_id,
        transaction_id=transfer_obj.transfer_id,
        updated_value={
            'status': transfer_obj.status,
            'quantity': qty,
            'from': transfer_obj.sending_division.division_code,
            'to': transfer_obj.receiving_division.division_code,
        },
        remarks=transfer_obj.transfer_reason,
        request=request,
    )
    return transfer_obj


@transaction.atomic
def approve_inter_division_transfer(transfer_id: int, *, user, request=None):
    from transfers.models import InterDivisionTransfer

    transfer = InterDivisionTransfer.objects.select_for_update().get(pk=transfer_id)
    if transfer.status != InterDivisionTransfer.Status.PENDING_APPROVAL:
        raise ValidationError('Only Pending Approval transfers can be approved.')
    transfer.status = InterDivisionTransfer.Status.APPROVED
    transfer.authorized_by = user
    transfer.save()

    log_activity(
        user=user,
        action=ActivityLog.Action.TRANSFER,
        module='Inter-Division Transfer',
        inventory_id=transfer.inventory_item.inventory_id,
        transaction_id=transfer.transfer_id,
        previous_value={'status': InterDivisionTransfer.Status.PENDING_APPROVAL},
        updated_value={'status': transfer.status},
        remarks='Transfer approved for dispatch',
        request=request,
    )
    return transfer


@transaction.atomic
def dispatch_inter_division_transfer(transfer_id: int, *, dispatch_remarks: str = '', user, request=None):
    """Dispatches transfer: deducts available stock from sender and moves it to in_transit_quantity."""
    from transfers.models import InterDivisionTransfer

    transfer = InterDivisionTransfer.objects.select_for_update().get(pk=transfer_id)
    if transfer.status != InterDivisionTransfer.Status.APPROVED:
        raise ValidationError('Transfer must be Approved before it can be dispatched.')

    item = InventoryItem.objects.select_for_update().get(pk=transfer.inventory_item_id)
    qty = transfer.quantity_transferred
    if qty > item.available_quantity:
        raise ValidationError(
            f'Insufficient available stock at dispatch. Available: {item.available_quantity}, Required: {qty}.'
        )

    before = _snapshot_buckets(item)
    trf_rows = list(InventoryDeviceSerial.objects.select_for_update().filter(active_transfer=transfer))
    if item.item_type == InventoryItem.ItemType.SERIALIZED and item.has_device_serials and len(trf_rows) != qty:
        raise ValidationError(
            f'Cannot dispatch {transfer.transfer_id}: expected {qty} reserved serial(s), found {len(trf_rows)}.'
        )
    for row in trf_rows:
        if row.inventory_item_id != item.id or row.status != InventoryDeviceSerial.UnitStatus.AVAILABLE:
            raise ValidationError(f'Serial "{row.serial_number}" is no longer available for dispatch.')

    item.available_quantity -= qty
    item.in_transit_quantity += qty
    item.save()

    for row in trf_rows:
        row.status = InventoryDeviceSerial.UnitStatus.IN_TRANSIT
        row.save(update_fields=['status', 'updated_at'])

    old_status = transfer.status
    if not transfer.authorized_by:
        transfer.authorized_by = user
    transfer.dispatched_by = user
    transfer.dispatched_at = timezone.now()
    transfer.status = InterDivisionTransfer.Status.IN_TRANSIT
    if dispatch_remarks:
        transfer.dispatch_remarks = dispatch_remarks
    transfer.save()

    _create_ledger_entry(
        item=item,
        before=before,
        transaction_type=StockLedger.TransactionType.TRANSFER_DISPATCH,
        reference_id=transfer.transfer_id,
        quantity_changed=-qty,
        division=transfer.sending_division,
        user=user,
        remarks=f'Dispatched {qty} to {transfer.receiving_division.division_code}',
    )

    log_activity(
        user=user,
        action=ActivityLog.Action.TRANSFER,
        module='Inter-Division Transfer',
        inventory_id=item.inventory_id,
        transaction_id=transfer.transfer_id,
        previous_value={'status': old_status, 'available': before['available'], 'in_transit': before['in_transit']},
        updated_value={'status': transfer.status, 'available': item.available_quantity, 'in_transit': item.in_transit_quantity},
        remarks=dispatch_remarks or f'Dispatched to {transfer.receiving_division.division_name}',
        request=request,
    )
    invalidate_dashboard_cache()
    return transfer


@transaction.atomic
def receive_inter_division_transfer(transfer_id: int, *, receiving_remarks: str = '', user, request=None):
    """Confirms receipt at receiving division, clearing in-transit stock without double counting."""
    from transfers.models import InterDivisionTransfer

    transfer = InterDivisionTransfer.objects.select_for_update().get(pk=transfer_id)
    if transfer.status not in (
        InterDivisionTransfer.Status.DISPATCHED,
        InterDivisionTransfer.Status.IN_TRANSIT,
    ):
        raise ValidationError('Only Dispatched or In Transit transfers can be confirmed as received.')

    source_item = InventoryItem.objects.select_for_update().get(pk=transfer.inventory_item_id)
    qty = transfer.quantity_transferred
    if source_item.in_transit_quantity < qty:
        raise ValidationError(
            f'In-transit quantity mismatch on {source_item.inventory_id}. Expected >= {qty}, found {source_item.in_transit_quantity}.'
        )

    before_src = _snapshot_buckets(source_item)
    source_item.in_transit_quantity -= qty

    if source_item.item_type == InventoryItem.ItemType.SERIALIZED and not source_item.has_device_serials:
        # Transfer ownership of the unique serialized unit cleanly to the receiving division
        source_item.division = transfer.receiving_division
        source_item.department = transfer.receiving_department
        source_item.railway_zone = transfer.receiving_division.railway_zone
        source_item.railway_line = None
        source_item.station_location = transfer.receiving_location
        source_item.storage_location = transfer.receiving_storage_location
        source_item.available_quantity += qty
        source_item.save()
        dest_item = source_item
        _create_ledger_entry(
            item=source_item,
            before=before_src,
            transaction_type=StockLedger.TransactionType.TRANSFER_RECEIVE,
            reference_id=transfer.transfer_id,
            quantity_changed=qty,
            division=transfer.receiving_division,
            user=user,
            remarks=f'Serialized unit received by {transfer.receiving_division.division_code}',
        )
    else:
        # Deduct from sender's total ownership (in_transit removed, not returned to sender available)
        source_item.save()
        _create_ledger_entry(
            item=source_item,
            before=before_src,
            transaction_type=StockLedger.TransactionType.TRANSFER_RECEIVE,
            reference_id=transfer.transfer_id,
            quantity_changed=0,
            division=transfer.sending_division,
            user=user,
            remarks=f'Transferred out {qty} confirmed received by {transfer.receiving_division.division_code}',
        )

        # Find or create matching inventory record in receiving division & department
        dest_qs = InventoryItem.objects.select_for_update().filter(
            division=transfer.receiving_division,
            department=transfer.receiving_department,
            item_type=source_item.item_type,
            item_name=source_item.item_name,
            part_number=source_item.part_number,
        )
        dest_item = dest_qs.first()
        if dest_item is None:
            dest_item = InventoryItem(
                item_name=source_item.item_name,
                item_description=source_item.item_description,
                category=source_item.category,
                item_type=source_item.item_type,
                has_device_serials=source_item.has_device_serials,
                initial_stock_quantity=qty,
                part_number=source_item.part_number,
                manufacturer=source_item.manufacturer,
                model_number=source_item.model_number,
                unit_of_measurement=source_item.unit_of_measurement,
                railway_zone=transfer.receiving_division.railway_zone,
                division=transfer.receiving_division,
                department=transfer.receiving_department,
                station_location=transfer.receiving_location,
                storage_location=transfer.receiving_storage_location,
                minimum_stock_level=source_item.minimum_stock_level,
                low_stock_trigger_mode=source_item.low_stock_trigger_mode,
                low_stock_threshold_pct=source_item.low_stock_threshold_pct,
                inventory_condition=source_item.inventory_condition,
                remarks=f'Created via inter-division transfer {transfer.transfer_id}',
                created_by=user,
            )
            before_dest = {
                'available': 0,
                'issued': 0,
                'returned': 0,
                'faulty': 0,
                'under_repair': 0,
                'in_transit': 0,
                'scrapped': 0,
                'total': 0,
            }
        else:
            before_dest = _snapshot_buckets(dest_item)
            if dest_item.initial_stock_quantity == 0:
                dest_item.initial_stock_quantity = qty

        dest_item.available_quantity += qty
        dest_item.save()

        trf_rows = list(
            InventoryDeviceSerial.objects.select_for_update()
            .filter(active_transfer=transfer)
            .order_by('unit_index', 'id')
        )
        if trf_rows:
            if not dest_item.has_device_serials and dest_item.item_type == InventoryItem.ItemType.SERIALIZED:
                dest_item.has_device_serials = True
                dest_item.save(update_fields=['has_device_serials', 'updated_at'])
            next_idx = (dest_item.device_serials.aggregate(m=Max('unit_index'))['m'] or 0) + 1
            for row in trf_rows:
                row.inventory_item = dest_item
                row.unit_index = next_idx
                next_idx += 1
                row.status = InventoryDeviceSerial.UnitStatus.AVAILABLE
                row.active_transfer = None
                row.save(update_fields=['inventory_item', 'unit_index', 'status', 'active_transfer', 'updated_at'])

        _create_ledger_entry(
            item=dest_item,
            before=before_dest,
            transaction_type=StockLedger.TransactionType.TRANSFER_RECEIVE,
            reference_id=transfer.transfer_id,
            quantity_changed=qty,
            division=transfer.receiving_division,
            user=user,
            remarks=f'Received {qty} from {transfer.sending_division.division_code}',
        )

    old_status = transfer.status
    transfer.destination_inventory_item = dest_item
    transfer.received_by = user
    transfer.received_at = timezone.now()
    transfer.status = InterDivisionTransfer.Status.RECEIVED
    if receiving_remarks:
        transfer.receiving_remarks = receiving_remarks
    transfer.save()

    log_activity(
        user=user,
        action=ActivityLog.Action.TRANSFER,
        module='Inter-Division Transfer',
        inventory_id=dest_item.inventory_id,
        transaction_id=transfer.transfer_id,
        previous_value={'status': old_status},
        updated_value={'status': transfer.status, 'destination_inventory_id': dest_item.inventory_id, 'qty': qty},
        remarks=receiving_remarks or f'Confirmed received in {transfer.receiving_division.division_name}',
        request=request,
    )
    invalidate_dashboard_cache()
    return transfer


@transaction.atomic
def reject_or_cancel_transfer(transfer_id: int, *, new_status: str, remarks: str = '', user, request=None):
    """Cancels or rejects a transfer; if already in transit, restores stock to sending division."""
    from transfers.models import InterDivisionTransfer

    if new_status not in (InterDivisionTransfer.Status.REJECTED, InterDivisionTransfer.Status.CANCELLED):
        raise ValidationError('Status must be Rejected or Cancelled.')

    transfer = InterDivisionTransfer.objects.select_for_update().get(pk=transfer_id)
    if transfer.status in (
        InterDivisionTransfer.Status.RECEIVED,
        InterDivisionTransfer.Status.REJECTED,
        InterDivisionTransfer.Status.CANCELLED,
    ):
        raise ValidationError('Transfer is already finalized.')

    old_status = transfer.status
    item = InventoryItem.objects.select_for_update().get(pk=transfer.inventory_item_id)

    if old_status in (InterDivisionTransfer.Status.DISPATCHED, InterDivisionTransfer.Status.IN_TRANSIT):
        qty = transfer.quantity_transferred
        if item.in_transit_quantity < qty:
            raise ValidationError('In-transit bucket mismatch; cannot reverse transfer.')
        before = _snapshot_buckets(item)
        item.in_transit_quantity -= qty
        item.available_quantity += qty
        item.save()
        _create_ledger_entry(
            item=item,
            before=before,
            transaction_type=StockLedger.TransactionType.TRANSFER_CANCEL,
            reference_id=transfer.transfer_id,
            quantity_changed=qty,
            division=transfer.sending_division,
            user=user,
            remarks=remarks or f'Transfer {new_status.lower()}: stock returned to sending division',
        )

    for row in InventoryDeviceSerial.objects.select_for_update().filter(active_transfer=transfer):
        if row.status == InventoryDeviceSerial.UnitStatus.IN_TRANSIT:
            row.status = InventoryDeviceSerial.UnitStatus.AVAILABLE
        row.active_transfer = None
        row.save(update_fields=['status', 'active_transfer', 'updated_at'])

    transfer.status = new_status
    if remarks:
        transfer.receiving_remarks = f"{transfer.receiving_remarks}\n[{new_status}]: {remarks}".strip()
    transfer.save()

    log_activity(
        user=user,
        action=ActivityLog.Action.CANCEL,
        module='Inter-Division Transfer',
        inventory_id=item.inventory_id,
        transaction_id=transfer.transfer_id,
        previous_value={'status': old_status},
        updated_value={'status': new_status},
        remarks=remarks or f'Transfer marked as {new_status}',
        request=request,
    )
    invalidate_dashboard_cache()
    return transfer


@transaction.atomic
def delete_inventory_item(item_id: int, *, user, request=None):
    """Deletes an InventoryItem when no operational transactions remain, removing its ledger history."""
    item = InventoryItem.objects.select_for_update().get(pk=item_id)

    linked = []
    out_cnt = item.outgoing_issues.count()
    inw_cnt = item.inward_receipts.count()
    ret_cnt = item.return_records.count()
    trf_out_cnt = item.outgoing_transfers.count()
    trf_in_cnt = item.incoming_transfers.count()
    if out_cnt:
        linked.append(f'{out_cnt} Outgoing Issue(s)')
    if inw_cnt:
        linked.append(f'{inw_cnt} Inward Receipt(s)')
    if ret_cnt:
        linked.append(f'{ret_cnt} Return Record(s)')
    if trf_out_cnt or trf_in_cnt:
        linked.append(f'{trf_out_cnt + trf_in_cnt} Transfer(s)')

    if linked:
        raise ValidationError(
            f'Cannot delete {item.inventory_id} because it has linked transactions ({", ".join(linked)}). Delete those records first.'
        )

    inv_id = item.inventory_id
    item_name = item.item_name
    prev = {
        'item_name': item.item_name,
        'total_quantity': item.total_quantity,
        'available_quantity': item.available_quantity,
    }
    item.ledger_entries.all().delete()
    try:
        item.delete()
    except ProtectedError:
        raise ValidationError(f'Cannot delete {inv_id} because protected records still reference it.')

    log_activity(
        user=user,
        action=ActivityLog.Action.CANCEL,
        module='Inventory Master',
        inventory_id=inv_id,
        transaction_id=inv_id,
        previous_value=prev,
        remarks=f'Deleted inventory item {inv_id} ({item_name})',
        request=request,
    )
    invalidate_dashboard_cache()


@transaction.atomic
def delete_outgoing_issue(issue_id: int, *, user, request=None):
    """Deletes an OutgoingIssue and restores any unreturned issued quantity to available stock."""
    from outgoing.models import OutgoingIssue

    issue = OutgoingIssue.objects.select_for_update().get(pk=issue_id)
    item = InventoryItem.objects.select_for_update().get(pk=issue.inventory_item_id)

    if issue.return_records.exists():
        raise ValidationError(
            f'Cannot delete outgoing issue {issue.transaction_id} because return record(s) are linked to it. Delete the linked return record(s) first.'
        )

    tx_id = issue.transaction_id
    inv_id = item.inventory_id
    prev_status = issue.status
    qty_issued = issue.quantity_issued
    recipient = issue.recipient_name
    qty_to_restore = issue.remaining_quantity

    if prev_status != OutgoingIssue.Status.CANCELLED and qty_to_restore > 0:
        if item.issued_quantity < qty_to_restore:
            raise ValidationError(
                f'Issued stock bucket mismatch on {inv_id}; cannot restore {qty_to_restore} unit(s) automatically.'
            )
        before = _snapshot_buckets(item)
        item.issued_quantity -= qty_to_restore
        item.available_quantity += qty_to_restore
        item.save()
        _create_ledger_entry(
            item=item,
            before=before,
            transaction_type=StockLedger.TransactionType.ISSUE_CANCEL,
            reference_id=tx_id,
            quantity_changed=qty_to_restore,
            division=item.division,
            user=user,
            remarks=f'Deleted outgoing issue {tx_id}; restored {qty_to_restore} unit(s) to available stock',
        )

    InventoryDeviceSerial.objects.filter(assigned_issue=issue).update(
        status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
        assigned_issue=None,
        updated_at=timezone.now(),
    )
    issue.delete()
    log_activity(
        user=user,
        action=ActivityLog.Action.CANCEL,
        module='Outgoing Inventory',
        inventory_id=inv_id,
        transaction_id=tx_id,
        previous_value={'status': prev_status, 'quantity_issued': qty_issued, 'recipient': recipient},
        remarks=f'Deleted outgoing issue {tx_id}',
        request=request,
    )
    invalidate_dashboard_cache()


@transaction.atomic
def delete_inward_receipt(receipt_id: int, *, user, request=None):
    """Deletes an InwardReceipt, reversing posted available stock if it has not been consumed."""
    from inward.models import InwardReceipt

    receipt = InwardReceipt.objects.select_for_update().get(pk=receipt_id)
    item = InventoryItem.objects.select_for_update().get(pk=receipt.inventory_item_id)

    tx_id = receipt.transaction_id
    inv_id = item.inventory_id
    prev_status = receipt.inspection_status
    qty_rec = receipt.quantity_received
    acc_qty = receipt.accepted_quantity

    inward_serials = list(
        InventoryDeviceSerial.objects.select_for_update().filter(source_inward_receipt=receipt)
    )
    for row in inward_serials:
        if (
            row.inventory_item_id != item.id
            or row.status != InventoryDeviceSerial.UnitStatus.AVAILABLE
            or row.assigned_issue_id is not None
            or row.active_return_id is not None
            or row.active_transfer_id is not None
        ):
            raise ValidationError(
                f'Cannot delete inward receipt {tx_id}: serial "{row.serial_number}" from this receipt has already been allocated or transferred.'
            )

    if receipt.stock_posted and acc_qty > 0:
        if item.available_quantity < acc_qty:
            raise ValidationError(
                f'Cannot delete inward receipt {tx_id}: {acc_qty} accepted unit(s) were posted, but only {item.available_quantity} remain available.'
            )
        before = _snapshot_buckets(item)
        item.available_quantity -= acc_qty
        item.save()
        _create_ledger_entry(
            item=item,
            before=before,
            transaction_type=StockLedger.TransactionType.ADJUSTMENT,
            reference_id=tx_id,
            quantity_changed=-acc_qty,
            division=receipt.receiving_division,
            user=user,
            remarks=f'Deleted inward receipt {tx_id}; reversed {acc_qty} accepted unit(s)',
        )

    if inward_serials:
        InventoryDeviceSerial.objects.filter(pk__in=[r.pk for r in inward_serials]).delete()

    receipt.delete()
    log_activity(
        user=user,
        action=ActivityLog.Action.CANCEL,
        module='Inward Inventory',
        inventory_id=inv_id,
        transaction_id=tx_id,
        previous_value={
            'inspection_status': prev_status,
            'quantity_received': qty_rec,
            'accepted_quantity': acc_qty,
        },
        remarks=f'Deleted inward receipt {tx_id}',
        request=request,
    )
    invalidate_dashboard_cache()


@transaction.atomic
def delete_return_record(return_id: int, *, user, request=None):
    """Deletes a ReturnedFaultyItem and restores stock buckets and any linked OutgoingIssue."""
    from outgoing.models import OutgoingIssue
    from returns.models import ReturnedFaultyItem

    ret = ReturnedFaultyItem.objects.select_for_update().get(pk=return_id)
    item = InventoryItem.objects.select_for_update().get(pk=ret.inventory_item_id)
    qty = ret.returned_quantity

    current_bucket = _bucket_attr_for_repair_status(ret.repair_status)
    bucket_val = getattr(item, current_bucket)
    if bucket_val < qty:
        raise ValidationError(
            f'Cannot delete return record {ret.transaction_id}: expected {qty} unit(s) in {current_bucket.replace("_", " ")}, found {bucket_val}.'
        )

    issue = None
    if ret.outgoing_issue_id:
        issue = OutgoingIssue.objects.select_for_update().get(pk=ret.outgoing_issue_id)
        if issue.status == OutgoingIssue.Status.CANCELLED:
            raise ValidationError(
                f'Cannot delete return {ret.transaction_id}: linked outgoing issue {issue.transaction_id} is cancelled.'
            )

    before = _snapshot_buckets(item)
    setattr(item, current_bucket, bucket_val - qty)
    if ret.return_source == ReturnedFaultyItem.ReturnSource.FROM_ISSUED:
        item.issued_quantity += qty
        if issue is not None:
            issue.quantity_returned = max(0, issue.quantity_returned - qty)
            issue.actual_return_date = None
            issue.status = (
                OutgoingIssue.Status.ISSUED
                if issue.quantity_returned == 0
                else OutgoingIssue.Status.PARTIALLY_RETURNED
            )
            issue.save()
    else:
        item.available_quantity += qty

    if (
        item.item_type == InventoryItem.ItemType.SERIALIZED
        and item.inventory_condition == InventoryItem.Condition.BEYOND_REPAIR
    ):
        item.inventory_condition = InventoryItem.Condition.GOOD

    item.save()

    qty_delta = item.available_quantity - before['available']
    _create_ledger_entry(
        item=item,
        before=before,
        transaction_type=StockLedger.TransactionType.ADJUSTMENT,
        reference_id=ret.transaction_id,
        quantity_changed=qty_delta,
        division=ret.division,
        user=user,
        remarks=f'Deleted return record {ret.transaction_id} (reversed from {ret.repair_status})',
    )

    ret_rows = list(InventoryDeviceSerial.objects.select_for_update().filter(active_return=ret))
    if not ret_rows and ret.serial_number and ret.repair_status in (
        ReturnedFaultyItem.RepairStatus.REPAIR_COMPLETED,
        ReturnedFaultyItem.RepairStatus.READY_FOR_REUSE,
    ):
        tokens = _parse_serial_tokens(ret.serial_number)
        if tokens:
            q_sn = Q()
            for tok in tokens:
                q_sn |= Q(serial_number__iexact=tok)
            ret_rows = list(
                InventoryDeviceSerial.objects.select_for_update().filter(
                    q_sn,
                    inventory_item=item,
                    status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
                    active_return__isnull=True,
                    assigned_issue__isnull=True,
                )
            )
    for r in ret_rows:
        if ret.return_source == ReturnedFaultyItem.ReturnSource.FROM_ISSUED:
            r.status = InventoryDeviceSerial.UnitStatus.ISSUED
            r.assigned_issue = issue
            r.active_return = None
        else:
            r.status = InventoryDeviceSerial.UnitStatus.AVAILABLE
            r.assigned_issue = None
            r.active_return = None
        r.save(update_fields=['status', 'assigned_issue', 'active_return', 'updated_at'])

    tx_id = ret.transaction_id
    inv_id = item.inventory_id
    prev_status = ret.repair_status
    ret.delete()

    log_activity(
        user=user,
        action=ActivityLog.Action.CANCEL,
        module='Returned & Faulty',
        inventory_id=inv_id,
        transaction_id=tx_id,
        previous_value={'repair_status': prev_status, 'returned_quantity': qty},
        remarks=f'Deleted return record {tx_id}',
        request=request,
    )
    invalidate_dashboard_cache()


@transaction.atomic
def delete_inter_division_transfer(transfer_id: int, *, user, request=None):
    """Deletes an InterDivisionTransfer and safely reverses any in-transit or received stock movement."""
    from transfers.models import InterDivisionTransfer

    transfer = InterDivisionTransfer.objects.select_for_update().get(pk=transfer_id)
    source_item = InventoryItem.objects.select_for_update().get(pk=transfer.inventory_item_id)
    qty = transfer.quantity_transferred
    trf_id = transfer.transfer_id
    prev_status = transfer.status
    inv_id = source_item.inventory_id

    if prev_status in (
        InterDivisionTransfer.Status.DISPATCHED,
        InterDivisionTransfer.Status.IN_TRANSIT,
    ):
        if source_item.in_transit_quantity < qty:
            raise ValidationError(f'In-transit bucket mismatch on {inv_id}; cannot delete transfer {trf_id}.')
        before = _snapshot_buckets(source_item)
        source_item.in_transit_quantity -= qty
        source_item.available_quantity += qty
        source_item.save()
        _create_ledger_entry(
            item=source_item,
            before=before,
            transaction_type=StockLedger.TransactionType.TRANSFER_CANCEL,
            reference_id=trf_id,
            quantity_changed=qty,
            division=transfer.sending_division,
            user=user,
            remarks=f'Deleted in-transit transfer {trf_id}',
        )
    elif prev_status == InterDivisionTransfer.Status.RECEIVED:
        if source_item.item_type == InventoryItem.ItemType.SERIALIZED and not source_item.has_device_serials:
            dest_item = source_item
            if dest_item.available_quantity < qty or dest_item.division_id != transfer.receiving_division_id:
                raise ValidationError(
                    f'Cannot delete received transfer {trf_id}: serialized item is no longer available in {transfer.receiving_division.division_code}.'
                )
            has_newer_transfer = (
                InterDivisionTransfer.objects.filter(inventory_item=dest_item, created_at__gt=transfer.created_at)
                .exclude(status__in=[InterDivisionTransfer.Status.CANCELLED, InterDivisionTransfer.Status.REJECTED])
                .exists()
            )
            if has_newer_transfer:
                raise ValidationError(
                    f'Cannot delete received transfer {trf_id}: a newer transfer exists for this serialized item.'
                )
            if transfer.received_at is not None:
                from inward.models import InwardReceipt
                from outgoing.models import OutgoingIssue
                from returns.models import ReturnedFaultyItem

                has_post_tx = (
                    OutgoingIssue.objects.filter(inventory_item=dest_item, created_at__gte=transfer.received_at).exists()
                    or InwardReceipt.objects.filter(inventory_item=dest_item, created_at__gte=transfer.received_at).exists()
                    or ReturnedFaultyItem.objects.filter(inventory_item=dest_item, created_at__gte=transfer.received_at).exists()
                )
                if has_post_tx:
                    raise ValidationError(
                        f'Cannot delete received transfer {trf_id}: subsequent transactions exist in {transfer.receiving_division.division_code}.'
                    )
            before = _snapshot_buckets(dest_item)
            dest_item.division = transfer.sending_division
            dest_item.department = transfer.sending_department
            dest_item.railway_zone = transfer.sending_division.railway_zone
            dest_item.railway_line = None
            dest_item.storage_location = None
            dest_item.station_location = transfer.sending_location
            dest_item.save()
            _create_ledger_entry(
                item=dest_item,
                before=before,
                transaction_type=StockLedger.TransactionType.TRANSFER_CANCEL,
                reference_id=trf_id,
                quantity_changed=0,
                division=transfer.sending_division,
                user=user,
                remarks=f'Deleted received transfer {trf_id}; reverted ownership to {transfer.sending_division.division_code}',
            )
        else:
            dest_item = InventoryItem.objects.select_for_update().filter(
                pk=transfer.destination_inventory_item_id
            ).first()
            if dest_item is None or dest_item.available_quantity < qty:
                raise ValidationError(
                    f'Cannot delete received transfer {trf_id}: destination stock has already been issued, transferred, or removed.'
                )
            before_dest = _snapshot_buckets(dest_item)
            dest_item.available_quantity -= qty
            dest_item.save()
            if transfer.serial_number:
                tokens = _parse_serial_tokens(transfer.serial_number)
                if tokens:
                    q_sn = Q()
                    for tok in tokens:
                        q_sn |= Q(serial_number__iexact=tok)
                    rev_rows = list(
                        InventoryDeviceSerial.objects.select_for_update().filter(
                            q_sn,
                            inventory_item=dest_item,
                            status=InventoryDeviceSerial.UnitStatus.AVAILABLE,
                            active_transfer__isnull=True,
                        ).order_by('unit_index', 'id')
                    )
                    if rev_rows:
                        next_src_idx = (source_item.device_serials.aggregate(m=Max('unit_index'))['m'] or 0) + 1
                        for row in rev_rows:
                            row.inventory_item = source_item
                            row.unit_index = next_src_idx
                            next_src_idx += 1
                            row.save(update_fields=['inventory_item', 'unit_index', 'updated_at'])
            _create_ledger_entry(
                item=dest_item,
                before=before_dest,
                transaction_type=StockLedger.TransactionType.TRANSFER_CANCEL,
                reference_id=trf_id,
                quantity_changed=-qty,
                division=transfer.receiving_division,
                user=user,
                remarks=f'Reversed received transfer {trf_id} on deletion',
            )
            before_src = _snapshot_buckets(source_item)
            source_item.available_quantity += qty
            source_item.save()
            _create_ledger_entry(
                item=source_item,
                before=before_src,
                transaction_type=StockLedger.TransactionType.TRANSFER_CANCEL,
                reference_id=trf_id,
                quantity_changed=qty,
                division=transfer.sending_division,
                user=user,
                remarks=f'Restored {qty} unit(s) from deleted transfer {trf_id}',
            )

    for row in InventoryDeviceSerial.objects.select_for_update().filter(active_transfer=transfer):
        if row.status == InventoryDeviceSerial.UnitStatus.IN_TRANSIT:
            row.status = InventoryDeviceSerial.UnitStatus.AVAILABLE
        row.active_transfer = None
        row.save(update_fields=['status', 'active_transfer', 'updated_at'])

    transfer.delete()
    log_activity(
        user=user,
        action=ActivityLog.Action.CANCEL,
        module='Inter-Division Transfer',
        inventory_id=inv_id,
        transaction_id=trf_id,
        previous_value={'status': prev_status, 'quantity': qty},
        remarks=f'Deleted transfer {trf_id}',
        request=request,
    )
    invalidate_dashboard_cache()
