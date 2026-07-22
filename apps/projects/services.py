from django.db import transaction

from apps.audit.services import registrar
from apps.notifications.models import CategoriaNotificacion
from apps.notifications.services import notify_many


def _entregas_a_crear(project, formulario, publicos, roles_existentes=frozenset()):
    """Arma las FormularioEntrega que faltan para `formulario`, según qué
    `publicos` fueron seleccionados y qué roles ya existen (para reactivación,
    donde no hay que duplicar ni tocar entregas ya creadas)."""
    from apps.projects.models import FormularioEntrega, RolEntregaFormulario

    publicos = publicos or []
    incluir = lambda publico: not publicos or publico in publicos  # noqa: E731

    entregas = []
    if incluir('ESTUDIANTES') and RolEntregaFormulario.ESTUDIANTE not in roles_existentes:
        entregas.append(FormularioEntrega(
            formulario=formulario,
            rol=RolEntregaFormulario.ESTUDIANTE,
            usuario=project.estudiante,
        ))
    if incluir('TUTORES') and RolEntregaFormulario.TUTOR not in roles_existentes:
        tutor = project.estudiante.tutores_asignados.filter(
            relacion='TUTOR', is_active=True
        ).select_related('docente').first()
        if tutor:
            entregas.append(FormularioEntrega(
                formulario=formulario, rol=RolEntregaFormulario.TUTOR,
                usuario=tutor.docente,
            ))
    if incluir('TRIBUNALES'):
        tribunales = list(
            project.estudiante.tutores_asignados.filter(
                relacion='TRIBUNAL', is_active=True
            ).select_related('docente').order_by('created_at')[:2]
        )
        for i, rel in enumerate(tribunales):
            rol = RolEntregaFormulario.TRIBUNAL1 if i == 0 else RolEntregaFormulario.TRIBUNAL2
            if rol in roles_existentes:
                continue
            entregas.append(FormularioEntrega(
                formulario=formulario, rol=rol, usuario=rel.docente,
            ))
    return entregas


def _notificar_formulario(formulario, tipo, project, creado_por):
    """Notifica a quienes aún no entregaron (a los que ya entregaron no hace
    falta avisarles de nuevo, ni siquiera en una reactivación)."""
    destinatarios = [
        e.usuario for e in formulario.entregas.select_related('usuario').all()
        if e.usuario_id and e.usuario_id != creado_por.id and e.estado != 'ENTREGADO'
    ]
    notify_many(
        destinatarios,
        f'Se habilitó el formulario {tipo} de "{project.titulo}". '
        f'Sube tu link cuando lo completes.',
        titulo=f'Formulario {tipo} disponible',
        categoria=CategoriaNotificacion.SISTEMA,
        link=f'/proyectos/{project.id}',
        emisor=creado_por,
    )


def crear_formulario(project, tipo, creado_por, carpeta_url='', actividad_cronograma=None, publicos=None):
    """Crea un Formulario (o lo reactiva si ya existía deshabilitado) + sus
    FormularioEntrega para estudiante/tutor/tribunales del proyecto.

    `publicos` (vacío/None = todos, mismo convenio que Cronograma) filtra qué
    entregas se crean — pero NUNCA mirando el `rol` almacenado del usuario, sino
    el tipo de relación (`TutorTribunal.relacion`) que tiene con ESE estudiante:
    un docente puede tener rol=DOCENTE y aun así ser tutor/tribunal puntual."""
    from apps.projects.models import Formulario, FormularioEntrega

    existente = Formulario.objects.filter(proyecto=project, tipo=tipo).first()
    if existente:
        if existente.activo:
            return None  # ya activo: idempotente, sin cambios

        # Estaba deshabilitado (su actividad anterior se borró): se reactiva sin
        # tocar las entregas ya existentes — nada de lo ya entregado se pierde.
        with transaction.atomic():
            existente.activo = True
            existente.actividad_cronograma = actividad_cronograma
            if carpeta_url:
                existente.carpeta_url = carpeta_url
            existente.save(update_fields=['activo', 'actividad_cronograma', 'carpeta_url'])
            roles_existentes = set(existente.entregas.values_list('rol', flat=True))
            nuevas = _entregas_a_crear(project, existente, publicos, roles_existentes)
            FormularioEntrega.objects.bulk_create(nuevas)

        registrar(creado_por, 'REACTIVAR', 'formulario',
                  f'{tipo} reactivado para "{project.titulo}"',
                  entidad_id=existente.id, proyecto=project)
        _notificar_formulario(existente, tipo, project, creado_por)
        return existente

    with transaction.atomic():
        formulario = Formulario.objects.create(
            proyecto=project, tipo=tipo, creado_por=creado_por, carpeta_url=carpeta_url,
            actividad_cronograma=actividad_cronograma,
        )
        entregas = _entregas_a_crear(project, formulario, publicos)
        FormularioEntrega.objects.bulk_create(entregas)

    registrar(creado_por, 'CREAR', 'formulario',
              f'{tipo} habilitado para "{project.titulo}"',
              entidad_id=formulario.id, proyecto=project)
    _notificar_formulario(formulario, tipo, project, creado_por)
    return formulario


def personas_del_proyecto(project):
    """Docente(s) de la materia del estudiante + el propio estudiante + tutor y
    tribunales activos — las personas directamente involucradas en este
    proyecto (usado para la visibilidad del evento de Cronograma de su defensa)."""
    from apps.relationships.models import TutorTribunal
    from apps.users.models import Usuario

    personas = {project.estudiante}
    docentes = Usuario.objects.filter(
        materias_impartidas__estudiantes__estudiante=project.estudiante
    ).distinct()
    personas.update(docentes)
    relaciones = TutorTribunal.objects.filter(
        estudiante=project.estudiante, is_active=True
    ).select_related('docente')
    personas.update(rel.docente for rel in relaciones)
    return list(personas)


def habilitar_formulario_para_grupos(
    tipo, grupos, creado_por, carpeta_url='', actividad_cronograma=None, publicos=None,
):
    """Habilita el Formulario `tipo` para todos los ProyectoGrado de los
    estudiantes inscritos en `grupos` (vacío = todos los grupos/estudiantes)."""
    from apps.academic.models import EstudiantesMateria
    from apps.projects.models import EstadoProyecto, ProyectoGrado

    inscripciones = EstudiantesMateria.objects.all()
    if grupos:
        inscripciones = inscripciones.filter(materia__grupos__in=grupos)
    estudiante_ids = inscripciones.values_list('estudiante_id', flat=True).distinct()

    proyectos = ProyectoGrado.objects.filter(
        estudiante_id__in=estudiante_ids
    ).exclude(estado=EstadoProyecto.CONCLUIDO).select_related('estudiante')

    for project in proyectos:
        crear_formulario(
            project, tipo, creado_por, carpeta_url=carpeta_url,
            actividad_cronograma=actividad_cronograma, publicos=publicos,
        )
