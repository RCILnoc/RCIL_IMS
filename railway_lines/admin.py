from django.contrib import admin
from railway_lines.models import RailwayLine, StorageLocation


@admin.register(RailwayLine)
class RailwayLineAdmin(admin.ModelAdmin):
    list_display = ('line_code', 'line_name', 'division', 'department', 'station_location', 'is_active')
    list_filter = ('is_active', 'division')
    list_select_related = ('division', 'department')
    raw_id_fields = ('division', 'department')
    search_fields = ('line_code', 'line_name', 'station_location')


@admin.register(StorageLocation)
class StorageLocationAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'division', 'department', 'railway_line', 'is_active')
    list_filter = ('is_active', 'division')
    list_select_related = ('division', 'department', 'railway_line')
    raw_id_fields = ('division', 'department', 'railway_line')
    search_fields = ('code', 'name', 'station_name')
