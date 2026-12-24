from django.db import migrations


def update_system_branding(apps, schema_editor):
    SystemSetting = apps.get_model('accounts', 'SystemSetting')
    SystemSetting.objects.filter(
        organization_name='RailTrack Central Inventory Management'
    ).update(organization_name='MPLS NOC IMS')


def revert_system_branding(apps, schema_editor):
    SystemSetting = apps.get_model('accounts', 'SystemSetting')
    SystemSetting.objects.filter(
        organization_name='MPLS NOC IMS'
    ).update(organization_name='RailTrack Central Inventory Management')


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0002_alter_systemsetting_organization_name'),
    ]

    operations = [
        migrations.RunPython(update_system_branding, revert_system_branding),
    ]
