from django.db import migrations, models


PUBLICO_MAP = {
    'ESTUDIANTES': ['ESTUDIANTES'],
    'DOCENTES': ['DOCENTES'],
    'TUTOR': ['TUTORES'],
    'TRIBUNAL': ['TRIBUNALES'],
    'TODOS': [],
    'GRUPO': [],
}


def migrar_datos(apps, schema_editor):
    Cronograma = apps.get_model('schedules', 'Cronograma')
    TipoActividad = apps.get_model('schedules', 'TipoActividad')

    for evento in Cronograma.objects.all():
        evento.publicos = PUBLICO_MAP.get(evento.publico_objetivo, [])
        evento.tipo = evento.tipo.strip().upper()
        evento.descripcion = evento.descripcion.strip().upper()
        evento.save(update_fields=['publicos', 'tipo', 'descripcion'])
        if evento.grupo_id:
            evento.grupos.add(evento.grupo_id)
        if evento.tipo:
            TipoActividad.objects.get_or_create(nombre=evento.tipo)

    # Tipos base para el combobox aunque no haya eventos
    for nombre in ('ENTREGA', 'REVISION', 'DEFENSA', 'ADMINISTRATIVO'):
        TipoActividad.objects.get_or_create(nombre=nombre)


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ('academic', '0005_normalizar_nombres'),
        ('schedules', '0003_cronograma_docente_grupo'),
    ]

    operations = [
        migrations.CreateModel(
            name='TipoActividad',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('nombre', models.CharField(max_length=100, unique=True)),
            ],
            options={'db_table': 'tipo_actividad', 'ordering': ['nombre']},
        ),
        migrations.AddField(
            model_name='cronograma',
            name='publicos',
            field=models.JSONField(blank=True, default=list),
        ),
        # Liberar el related_name del FK viejo antes de crear el M2M
        migrations.AlterField(
            model_name='cronograma',
            name='grupo',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.SET_NULL,
                related_name='+',
                to='academic.grupo',
            ),
        ),
        migrations.AddField(
            model_name='cronograma',
            name='grupos',
            field=models.ManyToManyField(
                blank=True, related_name='eventos_cronograma', to='academic.grupo'
            ),
        ),
        migrations.AlterField(
            model_name='cronograma',
            name='tipo',
            field=models.CharField(max_length=100),
        ),
        migrations.RunPython(migrar_datos, noop),
        migrations.RemoveField(model_name='cronograma', name='publico_objetivo'),
        migrations.RemoveField(model_name='cronograma', name='grupo'),
    ]
