from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('maps', '0005_alter_spatialplan_status'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='campus',
            name='external_id',
        ),
        migrations.RemoveField(
            model_name='building',
            name='external_id',
        ),
        migrations.RemoveField(
            model_name='floor',
            name='external_id',
        ),
        migrations.RemoveField(
            model_name='space',
            name='external_id',
        ),
    ]
