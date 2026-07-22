from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import registrar
from apps.notifications.models import CategoriaNotificacion
from apps.notifications.services import notify
from apps.relationships.models import TipoRelacion, TutorTribunal
from apps.relationships.serializers import TutorTribunalSerializer
from apps.users.models import DocenteCupos, Rol, Usuario
from apps.users.permissions import ADMIN_ROLES, IsAuthenticated, IsDirectorOrDTC


def _ultima_version_en_revision(estudiante):
    from apps.projects.models import Version

    # No se filtra por estado: si el tutor/tribunal se asigna cuando la versión
    # ya quedó OBSERVADA (o en cualquier otro estado), igual debe verse su
    # revisión en la versión vigente en vez de desaparecer de la tabla.
    return (
        Version.objects.filter(proyecto__estudiante=estudiante)
        .order_by('-numero_version')
        .first()
    )


def _agregar_revision(relacion):
    """Al asignar un revisor, se le crea su revisión pendiente en la versión activa."""
    from apps.projects.models import VersionRevision
    from apps.projects.views import recalcular_estado_version

    version = _ultima_version_en_revision(relacion.estudiante)
    if not version:
        return
    VersionRevision.objects.get_or_create(
        version=version,
        revisor=relacion.docente,
        defaults={'rol_revision': relacion.relacion},
    )
    recalcular_estado_version(version)


def _quitar_revision_pendiente(relacion):
    """Al remover un revisor, sus revisiones pendientes dejan de bloquear la versión."""
    from apps.projects.models import EstadoRevision, VersionRevision
    from apps.projects.views import recalcular_estado_version

    version = _ultima_version_en_revision(relacion.estudiante)
    if not version:
        return
    VersionRevision.objects.filter(
        version=version, revisor=relacion.docente, estado=EstadoRevision.PENDIENTE
    ).delete()
    recalcular_estado_version(version)


class TutorTribunalListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = TutorTribunal.objects.select_related('estudiante', 'docente')
        if request.user.rol == Rol.ESTUDIANTE:
            qs = qs.filter(estudiante=request.user, is_active=True)
        elif request.user.rol not in ADMIN_ROLES:
            qs = qs.filter(docente=request.user, is_active=True)

        estudiante = request.query_params.get('estudiante')
        if estudiante:
            qs = qs.filter(estudiante_id=estudiante)
        docente = request.query_params.get('docente')
        if docente:
            qs = qs.filter(docente_id=docente)
        relacion = request.query_params.get('relacion')
        if relacion:
            qs = qs.filter(relacion=relacion)

        return Response(TutorTribunalSerializer(qs, many=True).data)

    def post(self, request):
        if request.user.rol not in ADMIN_ROLES:
            return Response(
                {'detail': 'Solo el director puede asignar tutores/tribunales.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = TutorTribunalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        relacion, created, error = _asignar_relacion(
            request.user,
            estudiante=serializer.validated_data['estudiante'],
            docente=serializer.validated_data['docente'],
            relacion_tipo=serializer.validated_data['relacion'],
            force=bool(request.data.get('force')),
        )
        if error:
            return error
        status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(TutorTribunalSerializer(relacion).data, status=status_code)


def _proyecto_de(estudiante, relacion_tipo):
    """Proyecto vigente del estudiante, para asociar el log (no aplica a tuplas)."""
    if relacion_tipo == TipoRelacion.TUPLA_EVALUACION:
        return None
    from apps.projects.models import ProyectoGrado

    return (
        ProyectoGrado.objects.filter(estudiante=estudiante)
        .exclude(estado='CONCLUIDO')
        .order_by('-created_at')
        .first()
    )


def _asignar_relacion(actor, estudiante, docente, relacion_tipo, force=False):
    """Crea o reactiva una relación estudiante(o docente)-docente.

    Devuelve (relacion, created, None) si tuvo éxito, o (None, None, Response) con
    el error. Las tuplas de evaluación (docente-docente) no pasan por el chequeo
    de cupo: ese cupo aplica solo a asignaciones reales sobre un estudiante.
    """
    proyecto = _proyecto_de(estudiante, relacion_tipo)
    if relacion_tipo != TipoRelacion.TUPLA_EVALUACION and proyecto is None:
        return None, None, Response(
            {'detail': 'El estudiante no tiene un proyecto activo al cual asignar tutor/tribunal.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    existente = TutorTribunal.objects.filter(
        estudiante=estudiante, docente=docente, relacion=relacion_tipo,
    ).first()
    if existente:
        existente.is_active = True
        existente.save(update_fields=['is_active', 'updated_at'])
        if relacion_tipo != TipoRelacion.TUPLA_EVALUACION:
            _agregar_revision(existente)
        registrar(actor, 'ASIGNAR', 'relacion',
                  f'{existente.docente.nombre} reasignado como {existente.relacion.lower()} de {existente.estudiante.nombre}',
                  entidad_id=existente.id, proyecto=proyecto)
        return existente, False, None

    if relacion_tipo != TipoRelacion.TUPLA_EVALUACION:
        activos = TutorTribunal.objects.filter(
            docente=docente, relacion=relacion_tipo, is_active=True
        ).count()
        cupos, _ = DocenteCupos.objects.get_or_create(docente=docente)
        cupo = cupos.cupos_tutor if relacion_tipo == 'TUTOR' else cupos.cupos_tribunal
        if activos >= cupo:
            if not force:
                return None, None, Response(
                    {
                        'detail': f'El docente ya alcanzó su límite de {cupo} '
                                  f'{"tutorados" if relacion_tipo == "TUTOR" else "tribunales"}.',
                        'code': 'CUPO_EXCEDIDO',
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if relacion_tipo == 'TUTOR':
                cupos.cupos_tutor += 1
                cupos.save(update_fields=['cupos_tutor'])
            else:
                cupos.cupos_tribunal += 1
                cupos.save(update_fields=['cupos_tribunal'])

    relacion = TutorTribunal.objects.create(
        estudiante=estudiante, docente=docente, relacion=relacion_tipo,
    )
    if relacion_tipo != TipoRelacion.TUPLA_EVALUACION:
        _agregar_revision(relacion)
    registrar(actor, 'ASIGNAR', 'relacion',
              f'{relacion.docente.nombre} asignado como {relacion.relacion.lower()} de {relacion.estudiante.nombre}'
              + (' (cupo ampliado)' if force else ''),
              entidad_id=relacion.id, proyecto=proyecto)

    if relacion_tipo != TipoRelacion.TUPLA_EVALUACION:
        notify(
            relacion.docente,
            f"Fuiste asignado como {relacion.relacion.lower()} de "
            f"{relacion.estudiante.nombre}.",
            titulo='Nueva asignación',
            categoria=CategoriaNotificacion.SISTEMA,
            emisor=actor,
        )
        notify(
            relacion.estudiante,
            f"{relacion.docente.nombre} fue asignado como tu "
            f"{relacion.relacion.lower()}.",
            titulo='Nueva asignación',
            categoria=CategoriaNotificacion.SISTEMA,
            emisor=actor,
        )

    return relacion, True, None


class AsignarTuplaView(APIView):
    """Asigna como tribunal, de una sola vez, a los 2 docentes de una tupla de evaluación."""

    permission_classes = [IsDirectorOrDTC]

    def post(self, request):
        estudiante_id = request.data.get('estudiante')
        tupla_id = request.data.get('tupla_id')
        estudiante = Usuario.objects.filter(pk=estudiante_id, rol=Rol.ESTUDIANTE).first()
        tupla = TutorTribunal.objects.filter(
            pk=tupla_id, relacion=TipoRelacion.TUPLA_EVALUACION, is_active=True,
        ).select_related('docente', 'estudiante').first()
        if not estudiante or not tupla:
            return Response(
                {'detail': 'Estudiante o tupla de evaluación no encontrados.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        force = bool(request.data.get('force'))
        creadas = []
        error_response = None
        with transaction.atomic():
            for docente in (tupla.docente, tupla.estudiante):
                relacion, _created, error = _asignar_relacion(
                    request.user, estudiante=estudiante, docente=docente,
                    relacion_tipo=TipoRelacion.TRIBUNAL, force=force,
                )
                if error:
                    error_response = error
                    transaction.set_rollback(True)
                    break
                creadas.append(relacion)

        if error_response:
            return error_response

        return Response(
            TutorTribunalSerializer(creadas, many=True).data,
            status=status.HTTP_201_CREATED,
        )


class CuposSugeridosView(APIView):
    """Sugerencia de cupos: estudiantes inscritos en Taller I / docentes activos."""

    permission_classes = [IsDirectorOrDTC]

    def get(self, request):
        from apps.academic.models import EstudiantesMateria

        estudiantes_taller1 = EstudiantesMateria.objects.filter(
            materia__nombre__icontains='TALLER I'
        ).count()
        docentes = Usuario.objects.filter(rol=Rol.DOCENTE, is_active=True).count()
        sugerido = -(-estudiantes_taller1 // docentes) if docentes else 0  # ceil
        return Response({
            'estudiantes_taller1': estudiantes_taller1,
            'docentes': docentes,
            'sugerido': sugerido,
        })


class TutorTribunalDetailView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsAuthenticated()]
        return [IsDirectorOrDTC()]

    def patch(self, request, pk):
        relacion = TutorTribunal.objects.select_related('docente').filter(pk=pk).first()
        if not relacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        es_propio = relacion.docente_id == request.user.id
        if not es_propio and request.user.rol not in ADMIN_ROLES:
            return Response(status=status.HTTP_403_FORBIDDEN)

        campos = []
        for campo in ('aval_enviado', 'carta_firmada'):
            if campo in request.data:
                setattr(relacion, campo, bool(request.data[campo]))
                campos.append(campo)
        if campos:
            relacion.save(update_fields=[*campos, 'updated_at'])
        return Response(TutorTribunalSerializer(relacion).data)

    def delete(self, request, pk):
        relacion = TutorTribunal.objects.select_related('docente', 'estudiante').filter(pk=pk).first()
        if not relacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        motivo = (request.data.get('motivo') or '').strip()
        if not motivo:
            return Response(
                {'detail': 'Debes indicar el motivo de la remoción.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        docente_nombre = relacion.docente.nombre
        estudiante_nombre = relacion.estudiante.nombre
        relacion_label = relacion.relacion.lower()
        proyecto = _proyecto_de(relacion.estudiante, relacion.relacion)

        relacion.is_active = False
        relacion.save(update_fields=['is_active', 'updated_at'])
        _quitar_revision_pendiente(relacion)
        registrar(request.user, 'REMOVER', 'relacion',
                  f'{docente_nombre} removido como {relacion_label} de {estudiante_nombre}. '
                  f'Motivo: {motivo}',
                  entidad_id=pk, proyecto=proyecto)

        return Response({'detail': 'Relación removida correctamente.'})
