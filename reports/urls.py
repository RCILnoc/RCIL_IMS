from django.urls import path
from . import views

app_name = 'reports'

urlpatterns = [
    path('', views.report_hub, name='report_hub'),
    path('generate/', views.report_generate, name='report_generate'),
    path('<int:pk>/', views.report_detail, name='report_detail'),
    path('<int:pk>/edit/', views.report_edit, name='report_edit'),
    path('<int:pk>/toggle-share/', views.report_toggle_share, name='report_toggle_share'),
    path('<int:pk>/delete/', views.report_delete, name='report_delete'),
]
