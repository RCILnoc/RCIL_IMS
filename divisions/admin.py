from django.contrib import admin
from divisions.models import City, Division


@admin.register(City)
class CityAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'state', 'is_active', 'created_at')
    list_filter = ('is_active', 'state')
    search_fields = ('name', 'code', 'state')


@admin.register(Division)
class DivisionAdmin(admin.ModelAdmin):
    list_display = ('division_code', 'division_name', 'city', 'railway_zone', 'is_active')
    list_filter = ('is_active', 'railway_zone')
    list_select_related = ('city',)
    raw_id_fields = ('city',)
    search_fields = ('division_code', 'division_name', 'railway_zone', 'location')
