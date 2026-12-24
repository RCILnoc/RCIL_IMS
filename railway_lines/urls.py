from django.urls import path
from . import views

app_name = 'railway_lines'

urlpatterns = [
    path('', views.line_list, name='line_list'),
    path('create/', views.line_create, name='line_create'),
    path('compare/', views.line_compare, name='line_compare'),
    path('<int:pk>/', views.line_detail, name='line_detail'),
    path('<int:pk>/edit/', views.line_edit, name='line_edit'),
    path('<int:pk>/delete/', views.line_delete, name='line_delete'),
    path('storage-locations/', views.storage_list, name='storage_list'),
    path('storage-locations/create/', views.storage_create, name='storage_create'),
    path('storage-locations/<int:pk>/', views.storage_detail, name='storage_detail'),
    path('storage-locations/<int:pk>/edit/', views.storage_edit, name='storage_edit'),
    path('storage-locations/<int:pk>/delete/', views.storage_delete, name='storage_delete'),
]
