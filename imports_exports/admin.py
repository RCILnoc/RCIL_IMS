from django.contrib import admin
from imports_exports.models import ExcelImportLog


@admin.register(ExcelImportLog)
class ExcelImportLogAdmin(admin.ModelAdmin):
    list_display = ('batch_id', 'import_type', 'file_name', 'status', 'total_rows', 'created_rows', 'updated_rows', 'failed_rows', 'uploaded_by', 'created_at')
    list_filter = ('import_type', 'status')
    list_select_related = ('uploaded_by',)
    raw_id_fields = ('uploaded_by',)
    search_fields = ('batch_id', 'file_name')
