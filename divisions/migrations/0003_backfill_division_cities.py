from django.db import migrations


def backfill_cities_for_existing_divisions(apps, schema_editor):
    City = apps.get_model('divisions', 'City')
    Division = apps.get_model('divisions', 'Division')
    for div in Division.objects.filter(city__isnull=True):
        loc = (div.location or '').strip()
        if not loc:
            continue
        # Extract primary city token (e.g. "State Entry Road, New Delhi" -> "New Delhi" or first comma-part)
        parts = [p.strip() for p in loc.split(',') if p.strip()]
        city_name = parts[-1] if len(parts) > 1 and parts[-1].lower() not in ('india', 'maharashtra', 'tamil nadu', 'delhi') else parts[0]
        if city_name == 'Maharashtra' and len(parts) > 1:
            city_name = parts[0]
        city_obj = City.objects.filter(name__iexact=city_name).first()
        if city_obj is None:
            city_obj = City.objects.create(name=city_name)
        div.city = city_obj
        div.save(update_fields=['city'])


class Migration(migrations.Migration):
    dependencies = [
        ('divisions', '0002_city_division_city'),
    ]

    operations = [
        migrations.RunPython(backfill_cities_for_existing_divisions, migrations.RunPython.noop),
    ]
