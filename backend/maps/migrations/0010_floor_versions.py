import django.contrib.gis.db.models.fields
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('maps', '0009_simple_model_attributes'),
    ]

    operations = [
        migrations.CreateModel(
            name='FloorVersion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('version_number', models.PositiveIntegerField()),
                ('geometry', django.contrib.gis.db.models.fields.PolygonField(help_text='Frontera de la planta en el marco local de píxeles de esta versión', srid=0)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('floor', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='versions', to='maps.floor')),
                ('source_plan', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='created_floor_versions', to='maps.spatialplan')),
            ],
            options={'ordering': ['floor_id', 'version_number']},
        ),
        migrations.AddConstraint(
            model_name='floorversion',
            constraint=models.UniqueConstraint(fields=('floor', 'version_number'), name='unique_floor_version_number'),
        ),
        migrations.AddField(
            model_name='floor',
            name='active_version',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='active_for_floors', to='maps.floorversion'),
        ),
        migrations.RemoveField(model_name='floor', name='geometry'),
        migrations.AddField(
            model_name='space',
            name='floor_version',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='spaces', to='maps.floorversion'),
        ),
        migrations.RemoveField(model_name='space', name='floor'),
        migrations.AlterField(
            model_name='space',
            name='geometry',
            field=django.contrib.gis.db.models.fields.PolygonField(help_text='Geometría en píxeles del plano de su versión de planta', srid=0),
        ),
        migrations.AddField(
            model_name='navigationedge',
            name='floor_version',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='navigation_edges', to='maps.floorversion'),
        ),
        migrations.AddField(
            model_name='portal',
            name='floor_version',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='portals', to='maps.floorversion'),
        ),
        migrations.RemoveField(model_name='portal', name='floor'),
        migrations.AddField(
            model_name='vconn',
            name='floor_version',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vertical_connections', to='maps.floorversion'),
        ),
    ]
