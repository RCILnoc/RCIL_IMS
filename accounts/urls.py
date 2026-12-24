from django.urls import path
from . import backup_views, views

app_name = 'accounts'

urlpatterns = [
    path('login/', views.RailwayLoginView.as_view(), name='login'),
    path('logout/', views.RailwayLogoutView.as_view(), name='logout'),
    path('profile/', views.profile_view, name='profile'),
    path('users/', views.user_list, name='user_list'),
    path('users/create/', views.user_create, name='user_create'),
    path('users/<int:pk>/', views.user_detail, name='user_detail'),
    path('users/<int:pk>/edit/', views.user_edit, name='user_edit'),
    path('users/<int:pk>/reset-password/', views.user_reset_password, name='user_reset_password'),
    path('users/<int:pk>/toggle-active/', views.user_toggle_active, name='user_toggle_active'),
    path('users/<int:pk>/delete/', views.user_delete, name='user_delete'),
    path('settings/', views.system_settings_view, name='settings'),
    path('backups/', backup_views.backup_dashboard, name='backup_dashboard'),
    path('backups/create/', backup_views.backup_create, name='backup_create'),
    path('backups/schedule/', backup_views.backup_schedule_update, name='backup_schedule_update'),
    path('backups/sync-scheduler/', backup_views.backup_sync_windows_task, name='backup_sync_windows_task'),
    path('backups/upload-restore/', backup_views.backup_upload_restore, name='backup_upload_restore'),
    path('backups/<str:snapshot_id>/download/', backup_views.backup_download, name='backup_download'),
    path('backups/<str:snapshot_id>/restore/', backup_views.backup_restore, name='backup_restore'),
    path('backups/<str:snapshot_id>/delete/', backup_views.backup_delete, name='backup_delete'),
]
