from django.urls import path
from . import views

app_name = 'returns'

urlpatterns = [
    path('', views.return_list, name='return_list'),
    path('create/', views.return_create, name='return_create'),
    path('<int:pk>/', views.return_detail, name='return_detail'),
    path('<int:pk>/edit/', views.return_edit, name='return_edit'),
    path('<int:pk>/transition/', views.return_transition, name='return_transition'),
    path('<int:pk>/delete/', views.return_delete, name='return_delete'),
]
