from django.urls import path
from . import views

app_name = 'inventory'

urlpatterns = [
    path('', views.item_list, name='item_list'),
    path('create/', views.item_create, name='item_create'),
    path('api/item-info/', views.item_info_api, name='item_info_api'),
    path('api/item-search/', views.item_search_api, name='item_search_api'),
    path('<int:pk>/', views.item_detail, name='item_detail'),
    path('<int:pk>/serial-numbers/', views.item_serial_entry, name='item_serial_entry'),
    path('<int:pk>/warranty-invoice/', views.warranty_invoice_manage, name='warranty_invoice_manage'),
    path('<int:pk>/attachments/add/', views.attachment_add, name='attachment_add'),
    path('<int:pk>/attachments/<int:att_pk>/delete/', views.attachment_delete, name='attachment_delete'),
    path('<int:pk>/edit/', views.item_edit, name='item_edit'),
    path('<int:pk>/delete/', views.item_delete, name='item_delete'),
    path('<int:pk>/adjust/', views.item_adjust_stock, name='item_adjust'),
    path('categories/', views.category_list, name='category_list'),
    path('categories/create/', views.category_create, name='category_create'),
    path('categories/quick-create/', views.category_quick_create, name='category_quick_create'),
    path('categories/<int:pk>/', views.category_detail, name='category_detail'),
    path('categories/<int:pk>/edit/', views.category_edit, name='category_edit'),
    path('categories/<int:pk>/delete/', views.category_delete, name='category_delete'),
    path('ledger/', views.ledger_list, name='ledger_list'),
    path('ledger/<int:pk>/delete/', views.ledger_delete, name='ledger_delete'),
]
