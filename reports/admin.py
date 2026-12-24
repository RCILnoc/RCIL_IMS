from django.contrib import admin
from reports.models import GeneratedReport


@admin.register(GeneratedReport)
class GeneratedReportAdmin(admin.ModelAdmin):
    list_display = ('report_code', 'report_type', 'title', 'row_count', 'is_shared_with_viewers', 'generated_by', 'generated_at')
    list_filter = ('report_type', 'is_shared_with_viewers')
    list_select_related = ('generated_by',)
    raw_id_fields = ('generated_by',)
    search_fields = ('report_code', 'title')
