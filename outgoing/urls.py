from django.urls import path
from . import views

app_name = 'outgoing'

urlpatterns = [
    path('', views.issue_list, name='issue_list'),
    path('create/', views.issue_create, name='issue_create'),
    path('api/issue-info/', views.outgoing_info_api, name='issue_info_api'),
    path('employee-records/', views.employee_issue_records, name='employee_records'),
    path('<int:pk>/', views.issue_detail, name='issue_detail'),
    path('<int:pk>/edit/', views.issue_edit, name='issue_edit'),
    path('<int:pk>/in-use/', views.issue_mark_in_use, name='issue_mark_in_use'),
    path('<int:pk>/cancel/', views.issue_cancel, name='issue_cancel'),
    path('<int:pk>/delete/', views.issue_delete, name='issue_delete'),
]
