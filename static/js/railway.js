document.addEventListener('DOMContentLoaded', function () {
    // Day / Night Mode switcher (persisted across login and all inner pages)
    const THEME_STORAGE_KEY = 'mpls_ims_theme';

    function applyTheme(theme, persist) {
        const normalized = theme === 'dark' ? 'dark' : 'light';
        document.documentElement.setAttribute('data-bs-theme', normalized);
        if (persist) {
            try {
                localStorage.setItem(THEME_STORAGE_KEY, normalized);
            } catch (err) {
                console.debug('Theme storage unavailable:', err);
            }
        }
        const isDark = normalized === 'dark';
        document.querySelectorAll('[data-theme-toggle]').forEach(function (btn) {
            const icon = btn.querySelector('[data-theme-icon]');
            const label = btn.querySelector('[data-theme-label]');
            if (icon) icon.className = isDark ? 'bi bi-sun-fill' : 'bi bi-moon-stars-fill';
            if (label) label.textContent = isDark ? 'Day' : 'Night';
            btn.setAttribute('aria-label', isDark ? 'Switch to Day Mode' : 'Switch to Night Mode');
            btn.setAttribute('aria-pressed', isDark ? 'true' : 'false');
        });
        window.dispatchEvent(new CustomEvent('rail-theme-change', { detail: { theme: normalized } }));
    }

    const initialTheme = document.documentElement.getAttribute('data-bs-theme') || 'light';
    applyTheme(initialTheme, false);

    document.querySelectorAll('[data-theme-toggle]').forEach(function (btn) {
        btn.addEventListener('click', function () {
            const current = document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'dark' : 'light';
            applyTheme(current === 'dark' ? 'light' : 'dark', true);
        });
    });

    window.addEventListener('storage', function (e) {
        if (e.key === THEME_STORAGE_KEY && (e.newValue === 'dark' || e.newValue === 'light')) {
            applyTheme(e.newValue, false);
        }
    });

    // Mobile sidebar toggle
    const sidebar = document.getElementById('railSidebar');
    const backdrop = document.getElementById('railBackdrop');
    const toggleBtn = document.getElementById('sidebarToggleBtn');

    function closeSidebar() {
        if (sidebar) sidebar.classList.remove('show');
        if (backdrop) backdrop.classList.remove('show');
    }

    if (toggleBtn && sidebar) {
        toggleBtn.addEventListener('click', function () {
            sidebar.classList.toggle('show');
            if (backdrop) backdrop.classList.toggle('show');
        });
    }

    if (backdrop) {
        backdrop.addEventListener('click', closeSidebar);
    }

    // Close mobile sidebar after navigation link click (same-tab navigation)
    document.querySelectorAll('.rail-nav-link').forEach(function (link) {
        link.addEventListener('click', closeSidebar);
    });

    // '/' keyboard shortcut to focus Global Search quickly
    const globalSearchInput = document.getElementById('globalSearchInput');
    if (globalSearchInput) {
        let slashFocusTs = 0;
        document.addEventListener('keydown', function (e) {
            if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey) {
                const tag = (document.activeElement && document.activeElement.tagName) || '';
                if (!['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) && !document.activeElement.isContentEditable) {
                    e.preventDefault();
                    slashFocusTs = Date.now();
                    globalSearchInput.focus();
                    globalSearchInput.select();
                }
            }
        });
        globalSearchInput.addEventListener('input', function () {
            if (Date.now() - slashFocusTs < 150 && globalSearchInput.value.startsWith('/')) {
                globalSearchInput.value = globalSearchInput.value.slice(1);
            }
        });
    }

    // Ensure Bootstrap modals render directly under <body> so no parent stacking context can trap them behind backdrop
    document.querySelectorAll('.modal').forEach(function (modalEl) {
        if (modalEl.parentElement !== document.body) {
            document.body.appendChild(modalEl);
        }
    });

    // Confirmation modal for forms/links with data-confirm
    const confirmModalEl = document.getElementById('globalConfirmModal');
    if (confirmModalEl && typeof bootstrap !== 'undefined') {
        const confirmModal = new bootstrap.Modal(confirmModalEl);
        const confirmMsgEl = document.getElementById('globalConfirmMessage');
        const confirmBtnEl = document.getElementById('globalConfirmSubmitBtn');
        let pendingForm = null;
        let pendingHref = null;

        document.querySelectorAll('[data-confirm]').forEach(function (el) {
            el.addEventListener('click', function (e) {
                const form = el.closest('form');
                const message = el.getAttribute('data-confirm') || 'Are you sure you want to proceed?';
                if (form) {
                    if (!form.checkValidity()) {
                        return;
                    }
                    e.preventDefault();
                    pendingForm = form;
                    pendingHref = null;
                } else if (el.getAttribute('href')) {
                    e.preventDefault();
                    pendingHref = el.getAttribute('href');
                    pendingForm = null;
                } else {
                    return;
                }
                confirmMsgEl.textContent = message;
                confirmModal.show();
            });
        });

        confirmModalEl.addEventListener('show.bs.modal', function () {
            confirmBtnEl.disabled = false;
        });

        confirmBtnEl.addEventListener('click', function () {
            confirmModal.hide();
            if (pendingForm) {
                confirmBtnEl.disabled = true;
                pendingForm.submit();
            } else if (pendingHref) {
                window.location.href = pendingHref;
            }
        });
    }

    // Prevent accidental double-submits on POST forms (and restore if returning via browser Back/bfcache)
    window.addEventListener('pageshow', function (event) {
        if (event.persisted || performance.getEntriesByType?.('navigation')?.[0]?.type === 'back_forward') {
            document.querySelectorAll('button[data-original-html], input[data-was-disabled="1"]').forEach(function (btn) {
                btn.disabled = false;
                if (btn.dataset.originalHtml) {
                    btn.innerHTML = btn.dataset.originalHtml;
                }
            });
        }
    });

    document.querySelectorAll('form[method="post"], form[method="POST"]').forEach(function (form) {
        if (form.hasAttribute('data-no-disable') || form.getAttribute('target') === '_blank') {
            return;
        }
        form.addEventListener('submit', function (e) {
            if (!form.checkValidity()) {
                return;
            }
            const submitter = e.submitter || form.querySelector('button[type="submit"], input[type="submit"]');
            if (submitter && !submitter.hasAttribute('data-no-disable')) {
                setTimeout(function () {
                    submitter.disabled = true;
                    submitter.dataset.wasDisabled = '1';
                    if (submitter.tagName === 'BUTTON' && !submitter.classList.contains('rail-nav-link')) {
                        submitter.dataset.originalHtml = submitter.innerHTML;
                        submitter.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true"></span>Working...';
                    }
                }, 0);
            }
        });
    });

    // Auto-scroll to first form validation error so users see immediately what to fix
    const firstInvalid = document.querySelector('form .is-invalid, form .text-danger.small');
    if (firstInvalid) {
        setTimeout(function () {
            firstInvalid.scrollIntoView({ behavior: 'smooth', block: 'center' });
            if (typeof firstInvalid.focus === 'function' && ['INPUT', 'SELECT', 'TEXTAREA'].includes(firstInvalid.tagName)) {
                firstInvalid.focus({ preventScroll: true });
            }
        }, 120);
    }

    // Auto-dismiss transient success & info banners after 7s (hover pauses), keep error/warning sticky
    document.querySelectorAll('.rail-alert.alert-success, .rail-alert.alert-info').forEach(function (alertEl) {
        let timer = setTimeout(function () {
            if (typeof bootstrap !== 'undefined' && bootstrap.Alert) {
                bootstrap.Alert.getOrCreateInstance(alertEl).close();
            } else {
                alertEl.remove();
            }
        }, 7000);
        alertEl.addEventListener('mouseenter', function () {
            if (timer) { clearTimeout(timer); timer = null; }
        });
    });

    // One-click copy-to-clipboard buttons ([data-copy])
    document.querySelectorAll('[data-copy]').forEach(function (btn) {
        btn.addEventListener('click', async function () {
            const text = btn.getAttribute('data-copy') || '';
            if (!text) return;
            try {
                await navigator.clipboard.writeText(text);
                const prevHtml = btn.innerHTML;
                const prevTitle = btn.getAttribute('title') || 'Copy';
                btn.innerHTML = '<i class="bi bi-check2 text-success"></i>';
                btn.setAttribute('title', 'Copied!');
                setTimeout(function () {
                    btn.innerHTML = prevHtml;
                    btn.setAttribute('title', prevTitle);
                }, 1500);
            } catch (err) {
                console.debug('Clipboard unavailable:', err);
            }
        });
    });

    // Dependent Division -> Department / Line / Storage filtering in forms
    const divisionSelect = document.querySelector(
        'select[data-dependent-division="true"], select#id_division, select#id_receiving_division'
    );
    const departmentSelect = document.querySelector('select#id_department');
    const lineSelect = document.querySelector('select#id_railway_line');
    const storageSelect = document.querySelector('select#id_storage_location');

    const repopulateSelect = (selectEl, items, labelKey, preferredVal, emptyLabelText) => {
        if (!selectEl || selectEl.disabled) return;
        const currentVal = preferredVal !== undefined && preferredVal !== null && preferredVal !== ''
            ? String(preferredVal)
            : String(selectEl.value || '');
        const blankOption = selectEl.querySelector('option[value=""]');
        selectEl.innerHTML = '';
        if (emptyLabelText) {
            const opt = document.createElement('option');
            opt.value = '';
            opt.textContent = emptyLabelText;
            selectEl.appendChild(opt);
        } else if (blankOption) {
            const cloned = blankOption.cloneNode(true);
            if (cloned.textContent.startsWith('-- Select Territory')) {
                cloned.textContent = '---------';
            }
            selectEl.appendChild(cloned);
        } else {
            const opt = document.createElement('option');
            opt.value = '';
            opt.textContent = '---------';
            selectEl.appendChild(opt);
        }
        const autoSelectSingle = !emptyLabelText && !currentVal && items.length === 1 && selectEl.id === 'id_department';
        items.forEach((item) => {
            const opt = document.createElement('option');
            opt.value = item.id;
            opt.textContent = item[labelKey];
            if (String(item.id) === currentVal || autoSelectSingle) {
                opt.selected = true;
            }
            selectEl.appendChild(opt);
        });
    };

    const loadDivisionDependencies = async function (divId, overrides = {}) {
        const zoneInput = document.querySelector('input#id_railway_zone');
        if (!divId) {
            repopulateSelect(departmentSelect, [], 'label', '', '-- Select Territory first --');
            repopulateSelect(lineSelect, [], 'label', '', '-- Select Territory first --');
            repopulateSelect(storageSelect, [], 'label', '', '-- Select Territory first --');
            if (zoneInput && zoneInput.dataset.autoFilledZone === '1') {
                zoneInput.value = '';
                delete zoneInput.dataset.autoFilledZone;
            }
            return;
        }
        try {
            const resp = await fetch(`/divisions/api/dependencies/?division_id=${encodeURIComponent(divId)}`);
            if (!resp.ok) return;
            const data = await resp.json();
            repopulateSelect(departmentSelect, data.departments || [], 'label', overrides.department);
            repopulateSelect(lineSelect, data.lines || [], 'label', overrides.railway_line);
            repopulateSelect(storageSelect, data.storage_locations || [], 'label', overrides.storage_location);
            if (zoneInput && data.railway_zone && (!zoneInput.value.trim() || zoneInput.dataset.autoFilledZone === '1')) {
                zoneInput.value = data.railway_zone;
                zoneInput.dataset.autoFilledZone = '1';
            }
        } catch (err) {
            console.debug('Dependency fetch skipped:', err);
        }
    };

    const zoneInputTrack = document.querySelector('input#id_railway_zone');
    if (zoneInputTrack) {
        zoneInputTrack.addEventListener('input', function () {
            delete zoneInputTrack.dataset.autoFilledZone;
        });
    }

    if (divisionSelect && (departmentSelect || lineSelect || storageSelect)) {
        if (divisionSelect.value) {
            loadDivisionDependencies(divisionSelect.value);
        } else if (!divisionSelect.disabled) {
            loadDivisionDependencies('');
        }
        divisionSelect.addEventListener('change', function () {
            loadDivisionDependencies(divisionSelect.value);
        });
    }

    // Live Inventory Item lookup & smart auto-fill on transaction forms
    const itemSelect = document.getElementById('id_inventory_item');
    const itemBanner = document.getElementById('itemLiveInfoBanner');
    if (itemSelect && itemBanner) {
        const autoFillMode = itemBanner.getAttribute('data-autofill') || '';

        // Outgoing Issue Serial Selection & Quick-Add Panel state
        const issueSerialPanel = document.getElementById('issueSerialPanel');
        const availSerialWrap = document.getElementById('availableSerialPickerWrap');
        const availSerialList = document.getElementById('availableSerialList');
        const availSerialSearch = document.getElementById('availableSerialSearch');
        const syncQtyChk = document.getElementById('syncQtyFromSerials');
        const addSerialBtn = document.getElementById('addIssueSerialBtn');
        const newSerialContainer = document.getElementById('newSerialInputsContainer');
        const serialCountBadge = document.getElementById('issueSerialCountBadge');
        const serialReqStar = document.getElementById('issueSerialReqStar');
        const serialHelp = document.getElementById('issueSerialHelp');
        const issuePanelSub = document.getElementById('issueSerialPanelSub');
        const serialTextInput = document.getElementById('id_serial_number');
        const qtyIssuedInput = document.getElementById('id_quantity_issued');
        let currentItemMeta = null;

        const syncIssueSerialState = (shouldSyncQty = false) => {
            if (!issueSerialPanel || !currentItemMeta) return;
            const checkedBoxes = availSerialList
                ? Array.from(availSerialList.querySelectorAll('input[type="checkbox"]:checked'))
                : [];
            const newInputs = newSerialContainer
                ? Array.from(newSerialContainer.querySelectorAll('input[name="new_serial_numbers"]'))
                : [];
            const checkedVals = checkedBoxes.map(cb => cb.dataset.serialLabel).filter(Boolean);
            const newVals = newInputs.map(inp => inp.value.trim()).filter(Boolean);
            const combined = [...checkedVals, ...newVals];

            if (serialTextInput && (checkedBoxes.length > 0 || newInputs.length > 0)) {
                serialTextInput.value = combined.join(', ');
            }
            if (shouldSyncQty && syncQtyChk && syncQtyChk.checked && qtyIssuedInput && combined.length > 0) {
                qtyIssuedInput.value = combined.length;
            }
            const qty = qtyIssuedInput ? Number(qtyIssuedInput.value || 1) : 1;
            if (serialCountBadge) {
                if (currentItemMeta.item_type === 'SERIALIZED' && !currentItemMeta.has_device_serials) {
                    serialCountBadge.textContent = currentItemMeta.serial_number ? `SN: ${currentItemMeta.serial_number}` : '1 unit';
                    serialCountBadge.className = 'badge bg-success-subtle text-success border border-success-subtle';
                } else {
                    const count = combined.length > 0
                        ? combined.length
                        : (serialTextInput && serialTextInput.value.trim() ? serialTextInput.value.split(/[,;\n]+/).filter(s => s.trim()).length : 0);
                    serialCountBadge.textContent = currentItemMeta.item_type === 'SERIALIZED'
                        ? `${count} / ${qty} required`
                        : `${count} serial(s) added`;
                    if (currentItemMeta.item_type === 'SERIALIZED') {
                        serialCountBadge.className = count === qty
                            ? 'badge bg-success-subtle text-success border border-success-subtle'
                            : 'badge bg-warning-subtle text-warning-emphasis border border-warning-subtle';
                    } else {
                        serialCountBadge.className = 'badge bg-secondary-subtle text-dark border';
                    }
                }
            }
        };

        const addNewSerialRow = (initialVal = '') => {
            if (!newSerialContainer) return;
            const col = document.createElement('div');
            col.className = 'col-md-4 col-sm-6';
            const grp = document.createElement('div');
            grp.className = 'input-group input-group-sm';
            const inp = document.createElement('input');
            inp.type = 'text';
            inp.name = 'new_serial_numbers';
            inp.className = 'form-control';
            inp.placeholder = 'Enter unique serial number...';
            inp.autocomplete = 'off';
            inp.value = initialVal;
            const rmBtn = document.createElement('button');
            rmBtn.type = 'button';
            rmBtn.className = 'btn btn-outline-danger';
            rmBtn.title = 'Remove serial';
            rmBtn.innerHTML = '<i class="bi bi-x-lg"></i>';
            rmBtn.addEventListener('click', () => {
                col.remove();
                syncIssueSerialState(true);
            });
            inp.addEventListener('input', () => syncIssueSerialState(false));
            grp.appendChild(inp);
            grp.appendChild(rmBtn);
            col.appendChild(grp);
            newSerialContainer.appendChild(col);
            inp.focus();
            syncIssueSerialState(false);
        };

        if (issueSerialPanel && !issueSerialPanel.dataset.bound) {
            issueSerialPanel.dataset.bound = '1';
            if (addSerialBtn) {
                addSerialBtn.addEventListener('click', () => addNewSerialRow(''));
            }
            if (availSerialSearch && availSerialList) {
                availSerialSearch.addEventListener('input', () => {
                    const term = availSerialSearch.value.trim().toLowerCase();
                    availSerialList.querySelectorAll('.serial-picker-chip').forEach(lbl => {
                        const text = (lbl.dataset.searchText || '').toLowerCase();
                        lbl.classList.toggle('d-none', Boolean(term && !text.includes(term)));
                    });
                });
            }
            if (qtyIssuedInput) {
                qtyIssuedInput.addEventListener('input', () => syncIssueSerialState(false));
            }
            if (serialTextInput) {
                serialTextInput.addEventListener('input', () => syncIssueSerialState(false));
            }
        }

        const renderOutgoingSerialPanel = (d, forceAutoFill) => {
            if (!issueSerialPanel) return;
            currentItemMeta = d;
            issueSerialPanel.classList.remove('d-none');
            const isSingleSerialized = d.item_type === 'SERIALIZED' && !d.has_device_serials;
            const availSerials = d.available_device_serials || [];
            const preSelected = new Set(
                (serialTextInput && serialTextInput.value ? serialTextInput.value.split(/[,;\n]+/) : [])
                    .map(s => s.trim().toLowerCase())
                    .filter(Boolean)
            );

            if (availSerialList) availSerialList.innerHTML = '';
            if (forceAutoFill && newSerialContainer) newSerialContainer.innerHTML = '';

            if (isSingleSerialized) {
                if (serialReqStar) serialReqStar.classList.remove('d-none');
                if (availSerialWrap) availSerialWrap.classList.add('d-none');
                if (addSerialBtn) addSerialBtn.classList.add('d-none');
                if (serialTextInput) {
                    if (forceAutoFill || !serialTextInput.value) serialTextInput.value = d.serial_number || '';
                    serialTextInput.readOnly = Boolean(d.serial_number);
                }
                if (serialHelp) serialHelp.textContent = 'Auto-filled from single-unit serialized asset.';
                if (issuePanelSub) issuePanelSub.textContent = 'Single serialized unit — serial number is locked to this asset.';
            } else {
                if (serialTextInput) serialTextInput.readOnly = false;
                if (addSerialBtn) addSerialBtn.classList.remove('d-none');
                if (serialReqStar) serialReqStar.classList.toggle('d-none', d.item_type !== 'SERIALIZED');
                if (serialHelp) {
                    serialHelp.textContent = d.item_type === 'SERIALIZED'
                        ? 'Required: check available serial(s) or click "+ Add Serial Number" to match quantity.'
                        : 'Optional for consumables: select or add serial number(s) if tracking units.';
                }
                if (availSerials.length > 0 && availSerialWrap && availSerialList) {
                    availSerialWrap.classList.remove('d-none');
                    if (issuePanelSub) issuePanelSub.textContent = `${availSerials.length} available serial(s) ready to assign, or add new serial(s).`;
                    availSerials.forEach(s => {
                        const lbl = document.createElement('label');
                        lbl.className = 'serial-picker-chip';
                        lbl.dataset.searchText = `${s.serial_number} ${s.device_serial_number || ''}`;
                        const cb = document.createElement('input');
                        cb.type = 'checkbox';
                        cb.name = 'selected_device_serial_ids';
                        cb.value = String(s.id);
                        cb.className = 'form-check-input me-1';
                        cb.dataset.serialLabel = s.serial_number;
                        if (!forceAutoFill && preSelected.has(s.serial_number.toLowerCase())) {
                            cb.checked = true;
                        }
                        const txt = document.createElement('span');
                        txt.className = 'small font-monospace';
                        txt.textContent = `#${s.unit_index}: ${s.serial_number}` + (s.device_serial_number ? ` (${s.device_serial_number})` : '');
                        lbl.appendChild(cb);
                        lbl.appendChild(txt);
                        availSerialList.appendChild(lbl);
                        cb.addEventListener('change', () => syncIssueSerialState(true));
                    });
                } else {
                    if (availSerialWrap) availSerialWrap.classList.add('d-none');
                    if (issuePanelSub) {
                        issuePanelSub.textContent = d.item_type === 'SERIALIZED'
                            ? 'No pre-registered serials available — click "+ Add Serial Number" to enter serial(s) now.'
                            : 'Optional: click "+ Add Serial Number" to attach serial number(s) to this issue.';
                    }
                }
            }
            syncIssueSerialState(false);
        };

        const updateItemBanner = async function (forceAutoFill) {
            const itemId = itemSelect.value;
            if (!itemId) {
                itemBanner.classList.add('d-none');
                itemBanner.innerHTML = '';
                if (issueSerialPanel) issueSerialPanel.classList.add('d-none');
                return;
            }
            try {
                const resp = await fetch(`/inventory/api/item-info/?item_id=${encodeURIComponent(itemId)}`);
                if (!resp.ok) return;
                const d = await resp.json();
                const availCls = d.available_quantity > 0 ? 'text-success' : 'text-danger';
                const snText = d.serial_number ? ` &middot; SN: <strong>${d.serial_number}</strong>` : (d.master_serial_number ? ` &middot; Master SN: <strong>${d.master_serial_number}</strong>` : '');
                itemBanner.innerHTML =
                    `<div class="d-flex flex-wrap justify-content-between align-items-center gap-2">` +
                    `<div><strong>${d.inventory_id}</strong> &mdash; ${d.item_name} <span class="badge bg-light text-dark border ms-1">${d.item_type_label}</span>${snText}` +
                    `<div class="small text-muted mt-1">${d.category_label} &middot; ${d.division_label} / ${d.department_label}</div></div>` +
                    `<div class="text-end tabular-nums"><span class="small text-muted d-block">Available / Total</span>` +
                    `<strong class="${availCls} fs-6">${d.available_quantity}</strong> / <strong>${d.total_quantity}</strong> <span class="small text-muted">${d.unit}</span></div>` +
                    `</div>`;
                itemBanner.classList.remove('d-none');

                if (autoFillMode === 'outgoing') {
                    renderOutgoingSerialPanel(d, forceAutoFill);
                } else if (autoFillMode === 'transfer') {
                    const trfPanel = document.getElementById('transferSerialPanel');
                    const trfList = document.getElementById('transferSerialList');
                    const trfBadge = document.getElementById('transferSerialBadge');
                    const trfQtyEl = document.getElementById('id_quantity_transferred');
                    if (trfPanel && trfList) {
                        const avail = d.available_device_serials || [];
                        trfList.innerHTML = '';
                        if (d.item_type === 'SERIALIZED' && d.has_device_serials && avail.length > 0) {
                            trfPanel.classList.remove('d-none');
                            avail.forEach(s => {
                                const lbl = document.createElement('label');
                                lbl.className = 'serial-picker-chip';
                                const cb = document.createElement('input');
                                cb.type = 'checkbox';
                                cb.name = 'selected_device_serial_ids';
                                cb.value = String(s.id);
                                cb.className = 'form-check-input me-1';
                                const txt = document.createElement('span');
                                txt.className = 'small font-monospace';
                                txt.textContent = `#${s.unit_index}: ${s.serial_number}` + (s.device_serial_number ? ` (${s.device_serial_number})` : '');
                                lbl.appendChild(cb);
                                lbl.appendChild(txt);
                                trfList.appendChild(lbl);
                                cb.addEventListener('change', () => {
                                    const checkedCount = trfList.querySelectorAll('input[type="checkbox"]:checked').length;
                                    if (trfBadge) trfBadge.textContent = `${checkedCount} selected`;
                                    if (checkedCount > 0 && trfQtyEl) trfQtyEl.value = checkedCount;
                                });
                            });
                            if (trfBadge) trfBadge.textContent = '0 selected';
                        } else {
                            trfPanel.classList.add('d-none');
                        }
                    }
                } else if (autoFillMode === 'inward') {
                    const inwPanel = document.getElementById('inwardSerialPanel');
                    if (inwPanel) {
                        inwPanel.classList.toggle('d-none', !(d.item_type === 'SERIALIZED' && d.has_device_serials));
                    }
                }

                if (forceAutoFill) {
                    if (autoFillMode === 'outgoing') {
                        if (divisionSelect) divisionSelect.value = d.division_id;
                        await loadDivisionDependencies(d.division_id, {
                            department: d.department_id,
                            railway_line: d.railway_line_id,
                        });
                        const stationEl = document.getElementById('id_station_location');
                        if (stationEl && !stationEl.value && d.station_location) stationEl.value = d.station_location;
                        const qtyEl = document.getElementById('id_quantity_issued');
                        if (qtyEl && d.item_type === 'SERIALIZED' && !d.has_device_serials) qtyEl.value = 1;
                    } else if (autoFillMode === 'inward') {
                        const catEl = document.getElementById('id_item_category');
                        if (catEl && d.category_id) catEl.value = d.category_id;
                        if (divisionSelect) divisionSelect.value = d.division_id;
                        await loadDivisionDependencies(d.division_id, {
                            department: d.department_id,
                            railway_line: d.railway_line_id,
                        });
                        const locEl = document.getElementById('id_receiving_location');
                        if (locEl && !locEl.value && d.storage_name) locEl.value = d.storage_name;
                    } else if (autoFillMode === 'transfer') {
                        const sendDivEl = document.getElementById('id_sending_division');
                        const sendDeptEl = document.getElementById('id_sending_department');
                        const sendLocEl = document.getElementById('id_sending_location');
                        const qtyEl = document.getElementById('id_quantity_transferred');
                        if (sendDivEl) {
                            sendDivEl.value = d.division_id;
                            const depResp = await fetch(`/divisions/api/dependencies/?division_id=${encodeURIComponent(d.division_id)}`);
                            if (depResp.ok) {
                                const depData = await depResp.json();
                                repopulateSelect(sendDeptEl, depData.departments || [], 'label', d.department_id);
                            }
                        }
                        if (sendLocEl && d.storage_name) sendLocEl.value = d.storage_name;
                        if (qtyEl && d.item_type === 'SERIALIZED') qtyEl.value = 1;
                    } else if (autoFillMode === 'return') {
                        if (divisionSelect && String(divisionSelect.value || '') !== String(d.division_id)) {
                            divisionSelect.value = d.division_id;
                            await loadDivisionDependencies(d.division_id, {
                                department: d.department_id,
                                railway_line: d.railway_line_id,
                            });
                        }
                    }
                }
            } catch (err) {
                console.debug('Item lookup skipped:', err);
            }
        };

        if (itemSelect.value) {
            updateItemBanner(false);
        }
        itemSelect.addEventListener('change', function () {
            updateItemBanner(true);
        });

        if (itemSelect.dataset.ajaxItemSelect === '1' && !itemSelect.dataset.ajaxSearchBound) {
            itemSelect.dataset.ajaxSearchBound = '1';
            const searchWrap = document.createElement('div');
            searchWrap.className = 'mb-2';
            const searchInput = document.createElement('input');
            searchInput.type = 'search';
            searchInput.className = 'form-control form-control-sm';
            searchInput.placeholder = 'Search catalog by Inventory ID, item name, or serial number...';
            searchInput.autocomplete = 'off';
            const helperText = document.createElement('div');
            helperText.className = 'form-text small';
            helperText.textContent = 'Type 2+ characters to query all PostgreSQL inventory items without loading the full catalog.';
            searchWrap.appendChild(searchInput);
            searchWrap.appendChild(helperText);
            itemSelect.parentNode.insertBefore(searchWrap, itemSelect);

            let debounceTimer = null;
            searchInput.addEventListener('input', function () {
                const q = searchInput.value.trim();
                clearTimeout(debounceTimer);
                if (q.length < 2) {
                    helperText.textContent = 'Type 2+ characters to query all PostgreSQL inventory items without loading the full catalog.';
                    return;
                }
                debounceTimer = setTimeout(async function () {
                    try {
                        helperText.textContent = 'Searching catalog...';
                        const params = new URLSearchParams({ q: q });
                        if (autoFillMode === 'outgoing' || autoFillMode === 'transfer') {
                            params.set('available_only', '1');
                        }
                        const resp = await fetch(`/inventory/api/item-search/?${params.toString()}`);
                        if (!resp.ok) return;
                        const payload = await resp.json();
                        const results = payload.results || [];
                        const currentVal = itemSelect.value;
                        const currentOpt = currentVal ? itemSelect.querySelector(`option[value="${CSS.escape(currentVal)}"]`) : null;
                        itemSelect.innerHTML = '';
                        const blankOpt = document.createElement('option');
                        blankOpt.value = '';
                        blankOpt.textContent = '---------';
                        itemSelect.appendChild(blankOpt);
                        if (currentOpt && !results.some(r => String(r.id) === String(currentVal))) {
                            itemSelect.appendChild(currentOpt.cloneNode(true));
                        }
                        results.forEach(r => {
                            const opt = document.createElement('option');
                            opt.value = String(r.id);
                            opt.textContent = r.label;
                            if (String(r.id) === String(currentVal)) opt.selected = true;
                            itemSelect.appendChild(opt);
                        });
                        if (currentVal) itemSelect.value = currentVal;
                        helperText.textContent = `Showing ${results.length} matching item(s).`;
                    } catch (err) {
                        console.debug('Item search failed:', err);
                        helperText.textContent = 'Live catalog search unavailable.';
                    }
                }, 250);
            });
        } else if (itemSelect.options.length > 6 && !itemSelect.dataset.localFilterBound) {
            // Instant local quick-filter for small/medium item dropdowns (< 250 records)
            itemSelect.dataset.localFilterBound = '1';
            const allOptions = Array.from(itemSelect.options).map(opt => ({
                value: opt.value,
                text: opt.textContent,
            }));
            const filterWrap = document.createElement('div');
            filterWrap.className = 'mb-2';
            const filterInput = document.createElement('input');
            filterInput.type = 'search';
            filterInput.className = 'form-control form-control-sm';
            filterInput.placeholder = 'Quick filter items by ID, name, or serial...';
            filterInput.autocomplete = 'off';
            filterWrap.appendChild(filterInput);
            itemSelect.parentNode.insertBefore(filterWrap, itemSelect);

            filterInput.addEventListener('input', function () {
                const term = filterInput.value.trim().toLowerCase();
                const currentVal = itemSelect.value;
                itemSelect.innerHTML = '';
                allOptions.forEach(o => {
                    if (!o.value || !term || o.text.toLowerCase().includes(term) || o.value === currentVal) {
                        const opt = document.createElement('option');
                        opt.value = o.value;
                        opt.textContent = o.text;
                        if (o.value === currentVal) opt.selected = true;
                        itemSelect.appendChild(opt);
                    }
                });
            });
        }
    }

    // Consistent Pre-Submit Document Upload Validation & Live Preview ([data-doc-preview="1"])
    document.querySelectorAll('input[type="file"][data-doc-preview="1"]').forEach(function (fileInput) {
        if (fileInput.dataset.docPreviewBound === '1') return;
        fileInput.dataset.docPreviewBound = '1';

        const wrapper = document.createElement('div');
        wrapper.className = 'mt-2 d-none doc-client-preview';
        fileInput.parentNode.appendChild(wrapper);
        let activeObjectUrls = [];

        const clearPreview = () => {
            activeObjectUrls.forEach((u) => URL.revokeObjectURL(u));
            activeObjectUrls = [];
            wrapper.innerHTML = '';
            wrapper.classList.add('d-none');
        };

        const fmtSize = (bytes) => {
            if (!bytes) return '0 B';
            if (bytes < 1024) return `${bytes} B`;
            if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
            return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
        };

        fileInput.addEventListener('change', function () {
            clearPreview();
            const files = Array.from(fileInput.files || []);
            if (!files.length) return;

            const customAllowed = (fileInput.dataset.allowedExts || '').split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
            const allowed = customAllowed.length ? customAllowed : ['pdf', 'jpg', 'jpeg'];
            const maxBytes = 20 * 1024 * 1024;

            for (const file of files) {
                const name = file.name || '';
                const ext = name.includes('.') ? name.split('.').pop().toLowerCase() : '';
                if (!allowed.includes(ext)) {
                    clearPreview();
                    wrapper.className = 'mt-2 alert alert-danger small py-2 px-3 mb-0 doc-client-preview';
                    wrapper.textContent = `Unsupported file format (.${ext || 'unknown'}). Allowed: ${allowed.map((e) => e.toUpperCase()).join(', ')}.`;
                    fileInput.value = '';
                    return;
                }
                if (file.size <= 0) {
                    clearPreview();
                    wrapper.className = 'mt-2 alert alert-danger small py-2 px-3 mb-0 doc-client-preview';
                    wrapper.textContent = `Selected file "${name}" is empty.`;
                    fileInput.value = '';
                    return;
                }
                if (file.size > maxBytes) {
                    clearPreview();
                    wrapper.className = 'mt-2 alert alert-danger small py-2 px-3 mb-0 doc-client-preview';
                    wrapper.textContent = `File "${name}" exceeds maximum allowed size of 20 MB (${fmtSize(file.size)}).`;
                    fileInput.value = '';
                    return;
                }
            }

            wrapper.className = 'mt-2 d-flex flex-column gap-2 doc-client-preview';

            files.forEach((file) => {
                const name = file.name || '';
                const ext = name.includes('.') ? name.split('.').pop().toLowerCase() : '';
                const objUrl = URL.createObjectURL(file);
                activeObjectUrls.push(objUrl);

                const card = document.createElement('div');
                card.className = 'border rounded-3 p-2 bg-light-subtle';

                const header = document.createElement('div');
                header.className = 'd-flex justify-content-between align-items-center flex-wrap gap-2';

                const meta = document.createElement('div');
                meta.className = 'small';
                const badge = document.createElement('span');
                badge.className = 'badge bg-primary-subtle text-primary border me-1';
                badge.textContent = ext === 'pdf' ? 'PDF Preview' : (['jpg', 'jpeg', 'png'].includes(ext) ? 'Image Preview' : `${ext.toUpperCase()} File`);
                const fname = document.createElement('strong');
                fname.textContent = name;
                const fsize = document.createElement('span');
                fsize.className = 'text-muted ms-1';
                fsize.textContent = `(${fmtSize(file.size)})`;
                meta.appendChild(badge);
                meta.appendChild(fname);
                meta.appendChild(fsize);

                const btns = document.createElement('div');
                btns.className = 'd-flex gap-1';
                const openBtn = document.createElement('a');
                openBtn.href = objUrl;
                openBtn.target = '_blank';
                openBtn.rel = 'noopener';
                openBtn.className = 'btn btn-outline-primary btn-sm';
                openBtn.innerHTML = '<i class="bi bi-box-arrow-up-right me-1"></i> Open Preview';
                btns.appendChild(openBtn);

                const canInline = ext === 'pdf' || ['jpg', 'jpeg', 'png'].includes(ext);
                let body = null;
                if (canInline) {
                    const toggleBtn = document.createElement('button');
                    toggleBtn.type = 'button';
                    toggleBtn.className = 'btn btn-outline-secondary btn-sm';
                    toggleBtn.innerHTML = '<i class="bi bi-eye-slash me-1"></i> Hide';
                    btns.appendChild(toggleBtn);

                    body = document.createElement('div');
                    body.className = 'doc-preview-box bg-white border rounded p-2 text-center mt-2';
                    if (ext === 'pdf') {
                        const frame = document.createElement('iframe');
                        frame.src = objUrl;
                        frame.className = 'doc-preview-frame';
                        frame.title = `Preview: ${name}`;
                        body.appendChild(frame);
                    } else {
                        const img = document.createElement('img');
                        img.src = objUrl;
                        img.alt = `Preview: ${name}`;
                        img.className = 'doc-preview-img img-fluid rounded';
                        body.appendChild(img);
                    }

                    toggleBtn.addEventListener('click', function () {
                        const hidden = body.classList.toggle('d-none');
                        toggleBtn.innerHTML = hidden
                            ? '<i class="bi bi-eye me-1"></i> Show Preview'
                            : '<i class="bi bi-eye-slash me-1"></i> Hide';
                    });
                }

                header.appendChild(meta);
                header.appendChild(btns);
                card.appendChild(header);
                if (body) card.appendChild(body);
                wrapper.appendChild(card);
            });
        });
    });

    // Keep full selected option label visible on hover in compact select controls
    const syncSelectTitle = function (sel) {
        if (!sel || sel.hasAttribute('data-custom-title')) return;
        const opt = sel.options && sel.selectedIndex >= 0 ? sel.options[sel.selectedIndex] : null;
        sel.title = opt ? (opt.textContent || '').trim() : '';
    };
    document.querySelectorAll('select.form-select').forEach(function (sel) {
        if (sel.getAttribute('title')) {
            sel.setAttribute('data-custom-title', '1');
        }
        syncSelectTitle(sel);
        sel.addEventListener('change', function () {
            syncSelectTitle(sel);
        });
    });
});
