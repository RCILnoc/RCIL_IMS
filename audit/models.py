from django.conf import settings
from django.db import models


class ActivityLog(models.Model):
    """Immutable audit log recording all inventory, transaction, and admin operations."""

    class Action(models.TextChoices):
        CREATE = 'CREATE', 'Create'
        UPDATE = 'UPDATE', 'Update'
        ISSUE = 'ISSUE', 'Issue'
        RECEIVE = 'RECEIVE', 'Receive'
        RETURN = 'RETURN', 'Return'
        INSPECT = 'INSPECT', 'Inspection'
        REPAIR = 'REPAIR', 'Repair'
        TRANSFER = 'TRANSFER', 'Transfer'
        ADJUST = 'ADJUST', 'Stock Adjustment'
        EXCEL_IMPORT = 'EXCEL_IMPORT', 'Excel Import'
        EXCEL_EXPORT = 'EXCEL_EXPORT', 'Excel Export'
        REPORT_GENERATE = 'REPORT_GENERATE', 'Report Generated'
        CANCEL = 'CANCEL', 'Cancelled / Voided'
        USER_MANAGE = 'USER_MANAGE', 'User Management'
        SETTINGS = 'SETTINGS', 'Settings Updated'
        LOGIN = 'LOGIN', 'User Login'
        LOGOUT = 'LOGOUT', 'User Logout'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='activity_logs',
    )
    username = models.CharField(max_length=150, db_index=True)
    user_role = models.CharField(max_length=30, db_index=True)
    module = models.CharField(max_length=60, db_index=True)
    action = models.CharField(max_length=30, choices=Action.choices, db_index=True)
    inventory_id = models.CharField(max_length=60, blank=True, db_index=True)
    transaction_id = models.CharField(max_length=60, blank=True, db_index=True)
    previous_value = models.TextField(blank=True)
    updated_value = models.TextField(blank=True)
    remarks = models.TextField(blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['module', 'action']),
            models.Index(fields=['created_at', 'username']),
            models.Index(fields=['-created_at', '-id'], name='aud_created_id_desc_idx'),
        ]

    def __str__(self):
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.username} ({self.action}) {self.transaction_id or self.inventory_id}"
