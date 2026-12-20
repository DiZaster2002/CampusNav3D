import django.contrib.gis.db.models.fields
import django.db.models.deletion
from django.db import migrations, models


def copy_current_campus_geometry(apps, schema_editor):
    Campus = apps.get_model('maps', 'Campus')
    Building = apps.get_model('maps', 'Building')
    CampusVersion = apps.get_model('maps', 'CampusVersion')
    BuildingFootprint = apps.get_model('maps', 'BuildingFootprint')
    database = schema_editor.connection.alias

    for campus in Campus.objects.using(database).all().iterator():
        version = CampusVersion.objects.using(database).create(
            campus_id=campus.pk,
            version_number=1,
            geometry=campus.geometry,
        )
        for building in Building.objects.using(database).filter(campus_id=campus.pk).iterator():
            BuildingFootprint.objects.using(database).create(
                campus_version_id=version.pk,
                building_id=building.pk,
                geometry=building.geometry,
            )
        Campus.objects.using(database).filter(pk=campus.pk).update(active_version_id=version.pk)


class Migration(migrations.Migration):

    dependencies = [
        ('maps', '0011_spatialplan_reprocessing_audit'),
    ]

    operations = [
        migrations.CreateModel(
            name='CampusVersion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('version_number', models.PositiveIntegerField()),
                ('geometry', django.contrib.gis.db.models.fields.PolygonField(help_text='Límite del campus en coordenadas locales de esta versión', srid=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('campus', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='versions', to='maps.campus')),
                ('source_plan', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='created_campus_versions', to='maps.spatialplan')),
            ],
            options={'ordering': ['campus_id', 'version_number']},
        ),
        migrations.AddConstraint(
            model_name='campusversion',
            constraint=models.UniqueConstraint(fields=('campus', 'version_number'), name='unique_campus_version_number'),
        ),
        migrations.CreateModel(
            name='BuildingFootprint',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('geometry', django.contrib.gis.db.models.fields.PolygonField(help_text='Huella del edificio en coordenadas locales del plano de campus', srid=0)),
                ('building', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='footprints', to='maps.building')),
                ('campus_version', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='building_footprints', to='maps.campusversion')),
            ],
            options={'ordering': ['campus_version_id', 'building_id']},
        ),
        migrations.AddConstraint(
            model_name='buildingfootprint',
            constraint=models.UniqueConstraint(fields=('campus_version', 'building'), name='unique_building_footprint_per_campus_version'),
        ),
        migrations.AddField(
            model_name='campus',
            name='active_version',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='active_for_campuses', to='maps.campusversion'),
        ),
        migrations.RunPython(copy_current_campus_geometry, migrations.RunPython.noop),
        migrations.RemoveField(model_name='campus', name='geometry'),
        migrations.RemoveField(model_name='building', name='geometry'),
    ]
