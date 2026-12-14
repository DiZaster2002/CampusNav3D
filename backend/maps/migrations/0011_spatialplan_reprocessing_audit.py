import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('maps', '0010_floor_versions'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name='spatialplan',
            unique_together=set(),
        ),
        migrations.AlterField(
            model_name='spatialplan',
            name='file_hash',
            field=models.CharField(
                db_index=True,
                help_text='Hash SHA-256 del archivo para auditoría y búsqueda de reprocesamientos',
                max_length=64,
            ),
        ),
        migrations.AddField(
            model_name='spatialplan',
            name='reviewed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='spatialplan',
            name='review_notes',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='spatialplan',
            name='reviewed_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='reviewed_spatial_plans',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='spatialplan',
            name='deleted_at',
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name='spatialplan',
            name='deleted_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='deleted_spatial_plans',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name='floorversion',
            name='source_plan',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='created_floor_versions',
                to='maps.spatialplan',
            ),
        ),
        migrations.AddIndex(
            model_name='spatialplan',
            index=models.Index(fields=['content_type', 'object_id'], name='spatialplan_target_idx'),
        ),
    ]
