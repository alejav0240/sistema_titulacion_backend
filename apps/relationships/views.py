from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import registrar
from apps.notifications.models import CategoriaNotificacion
from apps.notifications.services import notify
from apps.relationships.models import TutorTribunal
from apps.relationships.serializers import TutorTribunalSerializer
from apps.users.models import Rol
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

        docente = serializer.validated_data['docente']
        relacion_tipo = serializer.validated_data['relacion']

        force = bool(request.data.get('force'))

        existente = TutorTribunal.objects.filter(
            estudiante=serializer.validated_data['estudiante'],
            docente=docente,
            relacion=relacion_tipo,
        ).first()
        if existente:
            existente.is_active = True
            existente.save(update_fields=['is_active', 'updated_at'])
            _agregar_revision(existente)
            registrar(request.user, 'ASIGNAR', 'relacion',
                      f'{existente.docente.nombre} reasignado como {existente.relacion.lower()} de {existente.estudiante.nombre}',
                      entidad_id=existente.id)
            return Response(TutorTribunalSerializer(existente).data)

        # Validar cupo solo al crear una asignación nueva
        activos = TutorTribunal.objects.filter(
            docente=docente, relacion=relacion_tipo, is_active=True
        ).count()
        cupo = docente.cupos_tutor if relacion_tipo == 'TUTOR' else docente.cupos_tribunal
        if activos >= cupo:
            if not force:
                return Response(
                    {
                        'detail': f'El docente ya alcanzó su límite de {cupo} '
                                  f'{"tutorados" if relacion_tipo == "TUTOR" else "tribunales"}.',
                        'code': 'CUPO_EXCEDIDO',
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Asignación forzada: se amplía el cupo del docente en 1
            if relacion_tipo == 'TUTOR':
                docente.cupos_tutor += 1
                docente.save(update_fields=['cupos_tutor'])
            else:
                docente.cupos_tribunal += 1
                docente.save(update_fields=['cupos_tribunal'])

        relacion = serializer.save()
        _agregar_revision(relacion)
        registrar(request.user, 'ASIGNAR', 'relacion',
                  f'{relacion.docente.nombre} asignado como {relacion.relacion.lower()} de {relacion.estudiante.nombre}'
                  + (' (cupo ampliado)' if force else ''),
                  entidad_id=relacion.id)

        notify(
            relacion.docente,
            f"Fuiste asignado como {relacion.relacion.lower()} de "
            f"{relacion.estudiante.nombre}.",
            titulo='Nueva asignación',
            categoria=CategoriaNotificacion.SISTEMA,
            emisor=request.user,
        )
        notify(
            relacion.estudiante,
            f"{relacion.docente.nombre} fue asignado como tu "
            f"{relacion.relacion.lower()}.",
            titulo='Nueva asignación',
            categoria=CategoriaNotificacion.SISTEMA,
            emisor=request.user,
        )

        return Response(
            TutorTribunalSerializer(relacion).data, status=status.HTTP_201_CREATED
        )


class TutorTribunalDetailView(APIView):
    permission_classes = [IsDirectorOrDTC]

    def delete(self, request, pk):
        relacion = TutorTribunal.objects.filter(pk=pk).first()
        if not relacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        relacion.is_active = False
        relacion.save(update_fields=['is_active', 'updated_at'])
        _quitar_revision_pendiente(relacion)
        registrar(request.user, 'REMOVER', 'relacion',
                  f'{relacion.docente.nombre} removido como {relacion.relacion.lower()} de {relacion.estudiante.nombre}',
                  entidad_id=relacion.id)
        return Response(status=status.HTTP_204_NO_CONTENT)
