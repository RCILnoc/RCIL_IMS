from django.contrib import admin
from departments.models import Department


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('department_code', 'department_name', 'division', 'in_charge', 'is_active')
    list_filter = ('is_active', 'division')
    list_select_related = ('division',)
    raw_id_fields = ('division',)
    search_fields = ('department_code', 'department_name', 'in_charge')
