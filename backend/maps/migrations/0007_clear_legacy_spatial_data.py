from django.db import migrations


def clear_old_spatial_records(apps, schema_editor):
    """Clear records that used geographic coordinates before switching to pixels."""
    db = schema_editor.connection.alias
    apps.get_model('maps', 'SpatialPlan').objects.using(db).all().delete()
    apps.get_model('maps', 'Campus').objects.using(db).all().delete()


class Migration(migrations.Migration):
    dependencies = [('maps', '0006_remove_external_id_fields')]
    operations = [migrations.RunPython(clear_old_spatial_records)]
