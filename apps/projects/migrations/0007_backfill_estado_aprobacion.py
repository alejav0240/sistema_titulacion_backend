from django.db import migrations


def backfill(apps, schema_editor):
    ProyectoGrado = apps.get_model('projects', 'ProyectoGrado')
    ProyectoGrado.objects.exclude(etapa='PROPUESTA').update(estado_aprobacion='APROBADO')


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ('projects', '0006_proyectogrado_estado_aprobacion_versionrevision'),
    ]

    operations = [
        migrations.RunPython(backfill, noop),
    ]
