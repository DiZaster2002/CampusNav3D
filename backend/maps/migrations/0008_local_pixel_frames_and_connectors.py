from django.contrib.gis.db import models as gis_models
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('maps', '0007_clear_legacy_spatial_data')]

    operations = [
        migrations.AlterField('campus', 'geometry', gis_models.PolygonField(help_text='Geometría en píxeles del plano asociado al campus', srid=0)),
        migrations.AlterField('building', 'geometry', gis_models.PolygonField(help_text='Geometría en píxeles del plano del campus', srid=0)),
        migrations.AlterField('floor', 'geometry', gis_models.PolygonField(help_text='Geometría en píxeles del plano de esta planta', srid=0)),
        migrations.RemoveField('floor', 'altitude'),
        migrations.AlterField('space', 'geometry', gis_models.PolygonField(help_text='Geometría en píxeles del plano de su planta', srid=0)),
        migrations.AlterField('navigationedge', 'geometry', gis_models.LineStringField(help_text='Línea de navegación en píxeles del plano de la planta', srid=0)),
        migrations.CreateModel(
            name='Portal',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('type', models.CharField(choices=[('DOOR', 'Puerta de acceso'), ('VIRTUAL', 'Conexión virtual')], max_length=10)),
                ('geometry', gis_models.PointField(help_text='Punto en píxeles del plano de la planta', srid=0)),
                ('metadata', models.JSONField(blank=True, default=dict)),
                ('validation_status', models.CharField(choices=[('UPLOADED', 'Cargado / Pendiente'), ('PREPROCESSING', 'Preprocesando Imagen'), ('EXTRACTING', 'Extrayendo con IA'), ('REQUIRES_REVIEW', 'Requiere Revisión Manual'), ('PROCESSED', 'Procesado Completamente'), ('APPROVED', 'Aprobado y Persistido'), ('REJECTED', 'Rechazado por el Revisor'), ('FAILED', 'Error en el Pipeline')], default='REQUIRES_REVIEW', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('floor', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='portals', to='maps.floor')),
                ('space_a', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='portals_as_a', to='maps.space')),
                ('space_b', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='portals_as_b', to='maps.space')),
            ],
        ),
        migrations.CreateModel(
            name='VConn',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('group_id', models.UUIDField(db_index=True, help_text='Identifica el conector vertical común a varios pares')),
                ('type', models.CharField(choices=[('STAIRS', 'Escaleras'), ('LIFT', 'Ascensor')], max_length=10)),
                ('geometry', gis_models.PointField(help_text='Punto del extremo en píxeles del plano de la planta', srid=0)),
                ('metadata', models.JSONField(blank=True, default=dict)),
                ('validation_status', models.CharField(choices=[('UPLOADED', 'Cargado / Pendiente'), ('PREPROCESSING', 'Preprocesando Imagen'), ('EXTRACTING', 'Extrayendo con IA'), ('REQUIRES_REVIEW', 'Requiere Revisión Manual'), ('PROCESSED', 'Procesado Completamente'), ('APPROVED', 'Aprobado y Persistido'), ('REJECTED', 'Rechazado por el Revisor'), ('FAILED', 'Error en el Pipeline')], default='REQUIRES_REVIEW', max_length=20)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('space', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vertical_connections', to='maps.space')),
                ('vconn_next', models.ForeignKey(blank=True, help_text='Extremo recíproco del par en otra planta', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='vconn_previous', to='maps.vconn')),
            ],
        ),
    ]
