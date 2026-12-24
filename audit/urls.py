from django.urls import path
from . import views

app_name = 'audit'

urlpatterns = [
    path('', views.log_list, name='log_list'),
    path('<int:pk>/delete/', views.log_delete, name='log_delete'),
]
