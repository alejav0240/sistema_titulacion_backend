from apps.audit.models import LogActividad


def registrar(actor, accion, entidad, descripcion, entidad_id=None, proyecto=None, materia=None):
    return LogActividad.objects.create(
        actor=actor,
        accion=accion,
        entidad=entidad,
        entidad_id=entidad_id,
        descripcion=descripcion[:255],
        proyecto=proyecto,
        materia=materia,
    )
