from django.urls import path
from . import views

app_name = 'imports_exports'

urlpatterns = [
    path('import/', views.import_hub, name='import_hub'),
    path('import/template/<str:import_type>/', views.download_template, name='download_template'),
    path('import/<str:batch_id>/preview/', views.import_preview, name='import_preview'),
    path('import/<str:batch_id>/confirm/', views.import_confirm, name='import_confirm'),
    path('import/<str:batch_id>/cancel/', views.import_cancel, name='import_cancel'),
    path('import/<str:batch_id>/delete/', views.import_delete, name='import_delete'),
    path('import/<str:batch_id>/report/', views.import_report_download, name='import_report'),
    path('export/<str:dataset>/', views.export_excel, name='export_excel'),
]
