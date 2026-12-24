from django.urls import path
from . import views

app_name = 'divisions'

urlpatterns = [
    path('', views.division_list, name='division_list'),
    path('create/', views.division_create, name='division_create'),
    path('cities/', views.city_list, name='city_list'),
    path('cities/create/', views.city_create, name='city_create'),
    path('cities/<int:pk>/', views.city_detail, name='city_detail'),
    path('cities/<int:pk>/edit/', views.city_edit, name='city_edit'),
    path('cities/<int:pk>/delete/', views.city_delete, name='city_delete'),
    path('api/cities/quick-create/', views.city_quick_create, name='city_quick_create'),
    path('<int:pk>/', views.division_detail, name='division_detail'),
    path('<int:pk>/edit/', views.division_edit, name='division_edit'),
    path('<int:pk>/delete/', views.division_delete, name='division_delete'),
    path('api/dependencies/', views.division_dependencies_api, name='dependencies_api'),
]
