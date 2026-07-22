from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.annotations.models import (
    Anotacion,
    AnotacionEvento,
    EstadoAnotacion,
    NotaComentario,
    TipoEvento,
)
from apps.annotations.serializers import (
    AnotacionCreateSerializer,
    AnotacionEventoSerializer,
    AnotacionSerializer,
    AnotacionUpdateSerializer,
    FeedbackSerializer,
    SubsanarSerializer,
)
from apps.audit.services import registrar
from apps.notifications.models import CategoriaNotificacion, Prioridad
from apps.notifications.services import notify, notify_many
from apps.projects.models import EstadoProyecto, Version
from apps.relationships.models import TutorTribunal
from apps.users.models import Usuario
from apps.users.permissions import (
    ADMIN_ROLES,
    IsAuthenticated,
    es_revisor_de,
    puede_ver_proyecto,
)

REOBSERVACIONES_PARA_ALERTA = 2


def get_version_visible(request, pk):
    version = (
        Version.objects.select_related('proyecto__estudiante').filter(pk=pk).first()
    )
    if not version or not puede_ver_proyecto(request.user, version.proyecto):
        return None
    return version


def get_anotacion_visible(request, pk):
    anotacion = (
        Anotacion.objects.select_related(
            'version__proyecto__estudiante', 'autor',
            'nota_observacion', 'nota_correccion',
        )
        .filter(pk=pk)
        .first()
    )
    if not anotacion or not puede_ver_proyecto(
        request.user, anotacion.version.proyecto
    ):
        return None
    return anotacion


class ProyectoAnotacionesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from apps.projects.models import ProyectoGrado
        proyecto = ProyectoGrado.objects.select_related('estudiante').filter(pk=pk).first()
        if not proyecto or not puede_ver_proyecto(request.user, proyecto):
            return Response(status=status.HTTP_404_NOT_FOUND)
        anotaciones = (
            Anotacion.objects.filter(version__proyecto=proyecto)
            .select_related('version', 'autor', 'nota_observacion', 'nota_correccion')
            .order_by('creado_el')
        )
        return Response(AnotacionSerializer(anotaciones, many=True).data)


class VersionAnotacionesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        version = get_version_visible(request, pk)
        if not version:
            return Response(status=status.HTTP_404_NOT_FOUND)
        # Incluye tanto las anotaciones creadas en esta versión como las
        # subsanadas aquí (su corrección se dibuja en `version_correccion`,
        # que puede ser distinta de `version`).
        anotaciones = Anotacion.objects.filter(
            Q(version_id=pk) | Q(version_correccion_id=pk)
        ).select_related(
            'version', 'autor', 'nota_observacion', 'nota_correccion'
        ).order_by('codigo')
        return Response(AnotacionSerializer(anotaciones, many=True).data)

    def post(self, request, pk):
        version = get_version_visible(request, pk)
        if not version:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not es_revisor_de(request.user, version.proyecto):
            return Response(
                {'detail': 'No tienes permisos para anotar esta versión.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        ultima_version = version.proyecto.versiones.order_by('-numero_version').first()
        if ultima_version and ultima_version.numero_version != version.numero_version:
            return Response(
                {'detail': 'Solo se pueden crear observaciones en la última versión del proyecto.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = AnotacionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            nota = NotaComentario.objects.create(
                pagina=data['pagina'],
                x=data['x'],
                y=data['y'],
                ancho=data['ancho'],
                alto=data['alto'],
                comentario=data['comentario'],
            )
            ultimo = version.anotaciones.aggregate(n=Max('codigo'))['n'] or 0
            anotacion = Anotacion.objects.create(
                autor=request.user,
                version=version,
                codigo=ultimo + 1,
                severidad=data['severidad'],
                accion_a_realizar=data.get('accion_a_realizar', ''),
                nota_observacion=nota,
            )
            AnotacionEvento.objects.create(
                anotacion=anotacion,
                autor=request.user,
                tipo=TipoEvento.CREACION,
                texto=data['comentario'],
            )
        registrar(request.user, 'CREAR', 'anotacion',
                  f'Observación {anotacion.codigo_display} creada en V{version.numero_version}',
                  entidad_id=anotacion.id, proyecto=version.proyecto)

        # Al marcar una observación, el revisor queda automáticamente como
        # "observó" esta versión, sin necesitar el paso manual aparte.
        from apps.projects.models import EstadoRevision, EstadoVersion, VersionRevision
        from apps.projects.views import recalcular_estado_version

        relacion = TutorTribunal.objects.filter(
            estudiante=version.proyecto.estudiante, docente=request.user, is_active=True,
        ).first()
        if relacion:
            revision, _ = VersionRevision.objects.get_or_create(
                version=version, revisor=request.user,
                defaults={'rol_revision': relacion.relacion},
            )
            revision.estado = EstadoRevision.OBSERVADO
            revision.save(update_fields=['estado', 'actualizado_el'])
            recalcular_estado_version(version)
        elif request.user.rol in ADMIN_ROLES:
            version.estado = EstadoVersion.OBSERVADO
            version.save(update_fields=['estado'])

        notify(
            version.proyecto.estudiante,
            f"{request.user.nombre} marcó la observación "
            f"{anotacion.codigo_display} en la V{version.numero_version} de "
            f"\"{version.proyecto.titulo}\".",
            titulo='Nueva observación',
            categoria=CategoriaNotificacion.OBSERVACION,
            prioridad=Prioridad.ALTA,
            link=f"/revision/{version.id}",
            emisor=request.user,
        )

        return Response(
            AnotacionSerializer(anotacion).data, status=status.HTTP_201_CREATED
        )


class AnotacionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        anotacion = get_anotacion_visible(request, pk)
        if not anotacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if anotacion.autor_id != request.user.id:
            return Response(
                {'detail': 'Solo el autor puede editar la observación.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if anotacion.estado != EstadoAnotacion.PENDIENTE:
            return Response(
                {'detail': 'Solo se pueden editar observaciones pendientes.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = AnotacionUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if 'comentario' in data and anotacion.nota_observacion:
            anotacion.nota_observacion.comentario = data['comentario']
            anotacion.nota_observacion.save(update_fields=['comentario'])
        if 'severidad' in data:
            anotacion.severidad = data['severidad']
        if 'accion_a_realizar' in data:
            anotacion.accion_a_realizar = data['accion_a_realizar']
        anotacion.save()

        return Response(AnotacionSerializer(anotacion).data)

    def delete(self, request, pk):
        anotacion = get_anotacion_visible(request, pk)
        if not anotacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if anotacion.autor_id != request.user.id:
            return Response(
                {'detail': 'Solo el autor puede eliminar la observación.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if anotacion.estado != EstadoAnotacion.PENDIENTE:
            return Response(
                {'detail': 'Solo se pueden eliminar observaciones pendientes.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        anotacion.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SubsanarView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        anotacion = get_anotacion_visible(request, pk)
        if not anotacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if anotacion.version.proyecto.estudiante_id != request.user.id:
            return Response(
                {'detail': 'Solo el estudiante dueño puede subsanar.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if anotacion.estado == EstadoAnotacion.APROBADA:
            return Response(
                {'detail': 'La observación ya fue aprobada.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if anotacion.version.proyecto.estado == EstadoProyecto.CONCLUIDO:
            return Response(
                {'detail': 'El proyecto ya está concluido: no se pueden subsanar observaciones.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # La corrección siempre se dibuja en una versión POSTERIOR a la de la
        # observación, nunca sobre el mismo documento donde se anotó.
        ultima = anotacion.version.proyecto.versiones.order_by('-numero_version').first()
        if not ultima or ultima.id == anotacion.version_id:
            return Response(
                {'detail': 'Sube una nueva versión del documento antes de subsanar '
                           'esta observación.',
                 'code': 'FALTA_VERSION_NUEVA'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = SubsanarSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            rect_keys = ('pagina', 'x', 'y', 'ancho', 'alto')
            if all(k in data for k in rect_keys):
                nota = NotaComentario.objects.create(
                    pagina=data['pagina'],
                    x=data['x'],
                    y=data['y'],
                    ancho=data['ancho'],
                    alto=data['alto'],
                    comentario=data['comentario'],
                )
                anotacion.nota_correccion = nota
                anotacion.version_correccion = ultima
            anotacion.accion_realizada = data['comentario'][:255]
            anotacion.estado = EstadoAnotacion.SUBSANADA
            anotacion.subsanada_el = timezone.now()
            anotacion.save()
            AnotacionEvento.objects.create(
                anotacion=anotacion,
                autor=request.user,
                tipo=TipoEvento.SUBSANACION,
                texto=data['comentario'],
            )
        registrar(request.user, 'SUBSANAR', 'anotacion',
                  f'Observación {anotacion.codigo_display} subsanada',
                  entidad_id=anotacion.id, proyecto=anotacion.version.proyecto)

        notify(
            anotacion.autor,
            f"{request.user.nombre} subsanó la observación "
            f"{anotacion.codigo_display} de "
            f"\"{anotacion.version.proyecto.titulo}\".",
            titulo='Observación subsanada',
            categoria=CategoriaNotificacion.OBSERVACION,
            link=f"/revision/{ultima.id}",
            emisor=request.user,
        )

        return Response(AnotacionSerializer(anotacion).data)


class AprobarView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        anotacion = get_anotacion_visible(request, pk)
        if not anotacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if anotacion.autor_id != request.user.id:
            return Response(
                {'detail': 'Solo el autor de la observación puede aprobarla.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if anotacion.estado not in (EstadoAnotacion.SUBSANADA, EstadoAnotacion.APELADA):
            return Response(
                {'detail': 'Solo se pueden aprobar observaciones subsanadas o apeladas.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = FeedbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            anotacion.estado = EstadoAnotacion.APROBADA
            anotacion.corregido_el = timezone.now()
            anotacion.save()
            AnotacionEvento.objects.create(
                anotacion=anotacion,
                autor=request.user,
                tipo=TipoEvento.APROBACION,
                texto=serializer.validated_data.get('feedback', ''),
            )
        registrar(request.user, 'APROBAR', 'anotacion',
                  f'Corrección de {anotacion.codigo_display} aprobada',
                  entidad_id=anotacion.id, proyecto=anotacion.version.proyecto)

        notify(
            anotacion.version.proyecto.estudiante,
            f"{request.user.nombre} aprobó la corrección de "
            f"{anotacion.codigo_display}.",
            titulo='Corrección aprobada',
            categoria=CategoriaNotificacion.OBSERVACION,
            link=f"/revision/{anotacion.version_id}",
            emisor=request.user,
        )

        return Response(AnotacionSerializer(anotacion).data)


class ReobservarView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        anotacion = get_anotacion_visible(request, pk)
        if not anotacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if anotacion.autor_id != request.user.id:
            return Response(
                {'detail': 'Solo el autor de la observación puede reobservarla.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if anotacion.estado not in (EstadoAnotacion.SUBSANADA, EstadoAnotacion.APELADA):
            return Response(
                {'detail': 'Solo se pueden reobservar observaciones subsanadas o apeladas.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = FeedbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            anotacion.estado = EstadoAnotacion.PENDIENTE
            anotacion.subsanada_el = None
            anotacion.veces_reobservada += 1
            anotacion.save()
            AnotacionEvento.objects.create(
                anotacion=anotacion,
                autor=request.user,
                tipo=TipoEvento.REOBSERVACION,
                texto=serializer.validated_data.get('feedback', ''),
            )
        registrar(request.user, 'REOBSERVAR', 'anotacion',
                  f'Observación {anotacion.codigo_display} reabierta',
                  entidad_id=anotacion.id, proyecto=anotacion.version.proyecto)

        notify(
            anotacion.version.proyecto.estudiante,
            f"{request.user.nombre} volvió a observar "
            f"{anotacion.codigo_display}: la corrección no fue suficiente.",
            titulo='Observación reabierta',
            categoria=CategoriaNotificacion.OBSERVACION,
            prioridad=Prioridad.ALTA,
            link=f"/revision/{anotacion.version_id}",
            emisor=request.user,
        )

        if anotacion.veces_reobservada >= REOBSERVACIONES_PARA_ALERTA:
            comite = Usuario.objects.filter(rol__in=ADMIN_ROLES, is_active=True)
            notify_many(
                comite,
                f"La observación {anotacion.codigo_display} de "
                f"\"{anotacion.version.proyecto.titulo}\" fue reobservada "
                f"{anotacion.veces_reobservada} veces sin resolverse.",
                titulo='Alerta: reobservación repetida',
                categoria=CategoriaNotificacion.OBSERVACION,
                prioridad=Prioridad.ALTA,
                link=f"/revision/{anotacion.version_id}",
                emisor=request.user,
            )

        return Response(AnotacionSerializer(anotacion).data)


class ApelarView(APIView):
    """El tutor del estudiante apela una observación con un comentario, sin
    dibujar ni subir nueva versión. Válida también para versiones antiguas.
    El estudiante nunca puede apelar (solo su tutor puede)."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        anotacion = get_anotacion_visible(request, pk)
        if not anotacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        es_tutor = TutorTribunal.objects.filter(
            estudiante=anotacion.version.proyecto.estudiante,
            docente=request.user,
            relacion='TUTOR',
            is_active=True,
        ).exists()
        if not es_tutor:
            return Response(
                {'detail': 'Solo el tutor del estudiante puede apelar.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if anotacion.estado == EstadoAnotacion.APROBADA:
            return Response(
                {'detail': 'La observación ya fue aprobada.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        texto = (request.data.get('texto') or '').strip()
        if not texto:
            return Response(
                {'detail': 'La apelación requiere un comentario.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            anotacion.accion_realizada = texto[:255]
            anotacion.estado = EstadoAnotacion.APELADA
            anotacion.subsanada_el = timezone.now()
            anotacion.save()
            AnotacionEvento.objects.create(
                anotacion=anotacion,
                autor=request.user,
                tipo=TipoEvento.APELACION,
                texto=texto,
            )
        registrar(request.user, 'APELAR', 'anotacion',
                  f'Observación {anotacion.codigo_display} apelada',
                  entidad_id=anotacion.id, proyecto=anotacion.version.proyecto)

        notify(
            anotacion.autor,
            f"{request.user.nombre} apeló la observación "
            f"{anotacion.codigo_display} de "
            f"\"{anotacion.version.proyecto.titulo}\".",
            titulo='Observación apelada',
            categoria=CategoriaNotificacion.OBSERVACION,
            link=f"/revision/{anotacion.version_id}",
            emisor=request.user,
        )

        return Response(AnotacionSerializer(anotacion).data)


class AprobarMasivoView(APIView):
    """Aprueba en lote observaciones propias en estado SUBSANADA o APELADA."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        ids = request.data.get('ids') or []
        if not isinstance(ids, list) or not ids:
            return Response(
                {'detail': 'Se requiere una lista de ids.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        anotaciones = list(
            Anotacion.objects.select_related('version__proyecto__estudiante', 'autor')
            .filter(pk__in=ids)
        )
        if len(anotaciones) != len(set(ids)):
            return Response(
                {'detail': 'Alguna observación no existe.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for anotacion in anotaciones:
            if anotacion.autor_id != request.user.id:
                return Response(
                    {'detail': f'{anotacion.codigo_display}: solo el autor puede aprobarla.'},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if anotacion.estado not in (EstadoAnotacion.SUBSANADA, EstadoAnotacion.APELADA):
                return Response(
                    {'detail': f'{anotacion.codigo_display}: no está subsanada ni apelada.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        with transaction.atomic():
            ahora = timezone.now()
            for anotacion in anotaciones:
                anotacion.estado = EstadoAnotacion.APROBADA
                anotacion.corregido_el = ahora
                anotacion.save(update_fields=['estado', 'corregido_el'])
                AnotacionEvento.objects.create(
                    anotacion=anotacion,
                    autor=request.user,
                    tipo=TipoEvento.APROBACION,
                    texto='Aprobación masiva',
                )

        for anotacion in anotaciones:
            registrar(request.user, 'APROBAR', 'anotacion',
                      f'Corrección de {anotacion.codigo_display} aprobada (masivo)',
                      entidad_id=anotacion.id, proyecto=anotacion.version.proyecto)

        estudiantes = {a.version.proyecto.estudiante for a in anotaciones}
        for estudiante in estudiantes:
            codigos = ', '.join(
                a.codigo_display for a in anotaciones
                if a.version.proyecto.estudiante_id == estudiante.id
            )
            notify(
                estudiante,
                f"{request.user.nombre} aprobó las correcciones: {codigos}.",
                titulo='Correcciones aprobadas',
                categoria=CategoriaNotificacion.OBSERVACION,
                emisor=request.user,
            )

        return Response({'aprobadas': len(anotaciones)})


class HistorialView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        anotacion = get_anotacion_visible(request, pk)
        if not anotacion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        eventos = anotacion.eventos.select_related('autor').all()
        return Response(AnotacionEventoSerializer(eventos, many=True).data)
