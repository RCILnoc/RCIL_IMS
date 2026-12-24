from django.urls import path
from . import views

app_name = 'inward'

urlpatterns = [
    path('', views.receipt_list, name='receipt_list'),
    path('create/', views.receipt_create, name='receipt_create'),
    path('<int:pk>/', views.receipt_detail, name='receipt_detail'),
    path('<int:pk>/edit/', views.receipt_edit, name='receipt_edit'),
    path('<int:pk>/inspect/', views.receipt_inspect, name='receipt_inspect'),
    path('<int:pk>/delete/', views.receipt_delete, name='receipt_delete'),
]
