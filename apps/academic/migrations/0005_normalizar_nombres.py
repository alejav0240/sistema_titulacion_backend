from django.db import migrations


def normalizar(apps, schema_editor):
    Materia = apps.get_model('academic', 'Materia')
    Grupo = apps.get_model('academic', 'Grupo')
    for m in Materia.objects.all():
        nombre = m.nombre.strip().upper()
        grupo = m.grupo.strip().upper()
        if nombre != m.nombre or grupo != m.grupo:
            m.nombre = nombre
            m.grupo = grupo
            m.save(update_fields=['nombre', 'grupo'])
    for g in Grupo.objects.all():
        nombre = g.nombre.strip().upper()
        if nombre != g.nombre:
            g.nombre = nombre
            g.save(update_fields=['nombre'])


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ('academic', '0004_materia_gestion_anio_materia_gestion_semestre'),
    ]

    operations = [
        migrations.RunPython(normalizar, noop),
    ]
