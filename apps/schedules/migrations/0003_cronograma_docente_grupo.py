import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('schedules', '0002_cronograma_tipo_alter_cronograma_publico_objetivo'),
        ('academic', '0003_grupo'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='PlantillaActividad',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('nombre', models.CharField(max_length=255, unique=True)),
            ],
            options={
                'db_table': 'plantilla_actividad',
                'ordering': ['nombre'],
            },
        ),
        migrations.AddField(
            model_name='cronograma',
            name='creado_por',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='eventos_cronograma',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='cronograma',
            name='grupo',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='eventos_cronograma',
                to='academic.grupo',
            ),
        ),
        migrations.AlterField(
            model_name='cronograma',
            name='publico_objetivo',
            field=models.CharField(
                choices=[
                    ('ESTUDIANTES', 'Estudiantes'),
                    ('DOCENTES', 'Docentes'),
                    ('TODOS', 'Todos'),
                    ('TUTOR', 'Tutor'),
                    ('TRIBUNAL', 'Tribunal'),
                    ('GRUPO', 'Grupo'),
                ],
                default='ESTUDIANTES',
                max_length=20,
            ),
        ),
    ]
