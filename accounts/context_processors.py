from django.db.utils import OperationalError, ProgrammingError
from .models import SystemSetting


def system_context(request):
    """Injects global system configuration and quick alert counts into templates."""
    try:
        settings_obj = SystemSetting.get_solo()
    except (OperationalError, ProgrammingError):
        settings_obj = None

    return {
        'system_settings': settings_obj,
    }
