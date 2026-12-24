from django.urls import path
from . import views

app_name = 'transfers'

urlpatterns = [
    path('', views.transfer_list, name='transfer_list'),
    path('create/', views.transfer_create, name='transfer_create'),
    path('<int:pk>/', views.transfer_detail, name='transfer_detail'),
    path('<int:pk>/edit/', views.transfer_edit, name='transfer_edit'),
    path('<int:pk>/approve/', views.transfer_approve, name='transfer_approve'),
    path('<int:pk>/dispatch/', views.transfer_dispatch, name='transfer_dispatch'),
    path('<int:pk>/receive/', views.transfer_receive, name='transfer_receive'),
    path('<int:pk>/cancel-reject/', views.transfer_cancel_reject, name='transfer_cancel_reject'),
    path('<int:pk>/delete/', views.transfer_delete, name='transfer_delete'),
]
