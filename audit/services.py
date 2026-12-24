import json
from django.conf import settings
from .models import ActivityLog


def get_client_ip(request):
    if not request:
        return None
    if getattr(settings, 'USE_X_FORWARDED_HOST', False):
        xff = request.META.get('HTTP_X_FORWARDED_FOR')
        if xff:
            return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def _serialize_val(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except TypeError:
        return str(value)


def log_activity(
    *,
    user=None,
    action,
    module,
    inventory_id='',
    transaction_id='',
    previous_value='',
    updated_value='',
    remarks='',
    request=None,
):
    """Creates an immutable ActivityLog record."""
    if user is not None and getattr(user, 'is_authenticated', False):
        username = user.username
        user_role = getattr(user, 'role_display', 'User')
        user_obj = user
    else:
        username = 'system'
        user_role = 'System'
        user_obj = None

    return ActivityLog.objects.create(
        user=user_obj,
        username=username,
        user_role=user_role,
        module=module,
        action=action,
        inventory_id=inventory_id or '',
        transaction_id=transaction_id or '',
        previous_value=_serialize_val(previous_value),
        updated_value=_serialize_val(updated_value),
        remarks=remarks or '',
        ip_address=get_client_ip(request),
    )
