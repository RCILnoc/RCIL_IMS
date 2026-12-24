import os
import posixpath

from django.conf import settings
from django.contrib import admin
from django.http import FileResponse, Http404
from django.urls import include, path, re_path
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.static import serve as static_serve

from accounts.permissions import viewer_or_admin_required


@viewer_or_admin_required
@xframe_options_sameorigin
def serve_protected_media(request, path):
    """Serve uploaded media files only to authenticated users, blocking internal staging data."""
    normalized = posixpath.normpath(path.replace('\\', '/')).lstrip('/')
    if (
        not normalized
        or normalized == '.'
        or normalized.startswith('..')
        or normalized == 'import_staging'
        or normalized.startswith('import_staging/')
    ):
        raise Http404('Media file not found.')
    if request.GET.get('download') == '1':
        full_path = os.path.join(settings.MEDIA_ROOT, normalized)
        if not os.path.isfile(full_path):
            raise Http404('Media file not found.')
        resp = FileResponse(open(full_path, 'rb'), as_attachment=True, filename=os.path.basename(full_path))
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp
    resp = static_serve(request, normalized, document_root=settings.MEDIA_ROOT)
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


urlpatterns = [
    path('django-admin/', admin.site.urls),
    path('', include('dashboard.urls')),
    path('accounts/', include('accounts.urls')),
    path('divisions/', include('divisions.urls')),
    path('departments/', include('departments.urls')),
    path('railway-lines/', include('railway_lines.urls')),
    path('inventory/', include('inventory.urls')),
    path('outgoing/', include('outgoing.urls')),
    path('inward/', include('inward.urls')),
    path('returns/', include('returns.urls')),
    path('transfers/', include('transfers.urls')),
    path('reports/', include('reports.urls')),
    path('excel/', include('imports_exports.urls')),
    path('audit/', include('audit.urls')),
    re_path(r'^media/(?P<path>.*)$', serve_protected_media, name='protected_media'),
]
