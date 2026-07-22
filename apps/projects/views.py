import logging
import re

import requests as http_requests

from django.db import transaction
from django.db.models import Max, Prefetch, Q
from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import registrar
from apps.notifications.models import CategoriaNotificacion, Prioridad
from apps.notifications.services import notify, notify_many, revisores_de
from apps.projects.models import (
    Defensa,
    DecisionRol,
    ETAPAS_ORDEN,
    EstadoAprobacion,
    EstadoDefensa,
    EstadoEntregaFormulario,
    EstadoMatriz,
    EstadoProyecto,
    EstadoRevision,
    EstadoVersion,
    EtapaProyecto,
    Formulario,
    FormularioEntrega,
    MatrizConsistencia,
    ProyectoGrado,
    NOTA_MINIMA_APROBACION,
    ResultadoDefensa,
    RolEntregaFormulario,
    TipoDefensa,
    TipoFormulario,
    Version,
    VersionRevision,
    is_direct_pdf_url,
)
from apps.projects.serializers import (
    DefensaSerializer,
    FormularioEntregaSerializer,
    FormularioSerializer,
    MatrizConsistenciaInputSerializer,
    MatrizConsistenciaSerializer,
    ProyectoGradoSerializer,
    ProyectoGradoUpdateSerializer,
    VersionCreateSerializer,
    VersionSerializer,
)
from apps.relationships.models import TutorTribunal
from apps.projects.services import crear_formulario, personas_del_proyecto
from apps.users.models import Rol
from apps.users.permissions import (
    ADMIN_ROLES,
    DOCENTE_ROLES,
    IsAuthenticated,
    es_revisor_de,
    puede_ver_proyecto,
)


logger = logging.getLogger(__name__)


def crear_revisiones_para(version):
    """Crea una VersionRevision PENDIENTE por cada tutor/tribunal activo del estudiante."""
    relaciones = TutorTribunal.objects.filter(
        estudiante=version.proyecto.estudiante, is_active=True
    ).select_related('docente')
    VersionRevision.objects.bulk_create(
        [
            VersionRevision(
                version=version, revisor=r.docente, rol_revision=r.relacion
            )
            for r in relaciones
        ],
        ignore_conflicts=True,
    )


def recalcular_estado_version(version):
    """Estado agregado: observada si alguno observa, aprobada si TODOS aprueban."""
    revisiones = list(version.revisiones.all())
    if not revisiones:
        return
    if any(r.estado == EstadoRevision.OBSERVADO for r in revisiones):
        nuevo = EstadoVersion.OBSERVADO
    elif all(r.estado == EstadoRevision.APROBADO for r in revisiones):
        nuevo = EstadoVersion.APROBADO
    else:
        nuevo = EstadoVersion.EN_REVISION
    if version.estado != nuevo:
        version.estado = nuevo
        version.save(update_fields=['estado'])


def get_active_project(user):
    return (
        ProyectoGrado.objects.filter(estudiante=user)
        .exclude(estado=EstadoProyecto.CONCLUIDO)
        .order_by('-created_at')
        .first()
    )


def proyectos_para(user):
    """Queryset de proyectos visibles según el rol del usuario."""
    qs = ProyectoGrado.objects.select_related('estudiante', 'defensa').prefetch_related(
        Prefetch(
            'versiones',
            queryset=Version.objects.prefetch_related('anotaciones'),
        ),
        Prefetch(
            'estudiante__tutores_asignados',
            queryset=TutorTribunal.objects.filter(is_active=True).select_related(
                'docente'
            ),
            to_attr='_tutores_prefetch',
        ),
    )
    if user.rol == Rol.ESTUDIANTE:
        return qs.filter(estudiante=user)
    if user.rol in ADMIN_ROLES:
        return qs
    if user.rol in DOCENTE_ROLES:
        return qs.filter(
            Q(estudiante__tutores_asignados__docente=user,
              estudiante__tutores_asignados__is_active=True)
            | Q(estudiante__materias_inscritas__materia__docente_a_cargo=user)
        ).distinct()
    return qs.none()


class ProjectsPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 200


class ProyectoGradoListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = proyectos_para(request.user).order_by('-updated_at')

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(titulo__icontains=search)
                | Q(estudiante__nombre__icontains=search)
                | Q(estudiante__email__icontains=search)
            )
        etapa = request.query_params.get('etapa')
        if etapa:
            qs = qs.filter(etapa=etapa)
        estado_aprobacion = request.query_params.get('estado_aprobacion')
        if estado_aprobacion:
            qs = qs.filter(estado_aprobacion=estado_aprobacion)
        elif request.query_params.get('include_rechazados') != '1':
            qs = qs.exclude(estado_aprobacion=EstadoAprobacion.RECHAZADO)
        # Proyectos donde soy tutor o tribunal (secciones Tutorados/Tribunados)
        como = request.query_params.get('como')
        if como in ('tutor', 'tribunal'):
            qs = qs.filter(
                estudiante__tutores_asignados__docente=request.user,
                estudiante__tutores_asignados__relacion=como.upper(),
                estudiante__tutores_asignados__is_active=True,
            ).distinct()
        tutor = request.query_params.get('tutor')
        if tutor:
            qs = qs.filter(
                estudiante__tutores_asignados__docente_id=tutor,
                estudiante__tutores_asignados__is_active=True,
            )

        # Filtro por estado de revisión (columna kanban) — derivado de la última versión
        estado = request.query_params.get('estado')
        if estado:
            proyectos = [
                p for p in qs
                if ProyectoGradoSerializer().get_estado_revision(p) == estado
            ]
        else:
            proyectos = list(qs)

        paginator = ProjectsPagination()
        page = paginator.paginate_queryset(proyectos, request)
        serializer = ProyectoGradoSerializer(page, many=True, context={'request': request})
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        if request.user.rol != Rol.ESTUDIANTE:
            return Response(
                {'detail': 'Solo los estudiantes pueden registrar proyectos.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        matrices_data = request.data.get('matrices')
        if not isinstance(matrices_data, list) or len(matrices_data) != 3:
            return Response(
                {'detail': 'Debes registrar exactamente 3 matrices de consistencia '
                           '(Tema, Problemática y Objetivos).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = MatrizConsistenciaInputSerializer(data=matrices_data, many=True)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            vigente = ProyectoGrado.objects.filter(
                estudiante=request.user,
                estado_aprobacion__in=[EstadoAprobacion.PENDIENTE, EstadoAprobacion.APROBADO],
            ).exclude(estado=EstadoProyecto.CONCLUIDO).exists()
            if vigente:
                return Response(
                    {'detail': 'Ya tienes un proyecto vigente con matrices en curso.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            project = ProyectoGrado.objects.create(
                estudiante=request.user,
                estado=EstadoProyecto.EN_REVISION,
            )
            MatrizConsistencia.objects.bulk_create([
                MatrizConsistencia(proyecto=project, orden=i, **data)
                for i, data in enumerate(serializer.validated_data, start=1)
            ])
        registrar(request.user, 'CREAR', 'proyecto',
                  'Perfil registrado con 3 matrices de consistencia',
                  entidad_id=project.id, proyecto=project)

        return Response(
            ProyectoGradoSerializer(project, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


def validar_transicion_etapa(user, project, nueva_etapa):
    """Devuelve un mensaje de error si la transición no está permitida."""
    if nueva_etapa not in EtapaProyecto.values:
        return 'Etapa inválida.'
    idx_actual = ETAPAS_ORDEN.index(project.etapa)
    idx_nueva = ETAPAS_ORDEN.index(nueva_etapa)
    es_admin = user.rol in ADMIN_ROLES
    if idx_nueva < idx_actual and not es_admin:
        return 'Solo la Dirección puede retroceder la etapa de un proyecto.'
    if idx_nueva > idx_actual + 1:
        return (
            f'No se puede saltar de {project.get_etapa_display()} a '
            f'{nueva_etapa}: las etapas avanzan de una en una.'
        )
    if (
        idx_nueva > idx_actual
        and nueva_etapa == EtapaProyecto.DEFENSA
        and not project.versiones.filter(estado=EstadoVersion.APROBADO).exists()
    ):
        return 'Para pasar a DEFENSA el proyecto necesita al menos una versión aprobada.'
    return None


class ProyectoGradoDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_object(self, request, pk):
        project = proyectos_para(request.user).filter(pk=pk).first()
        return project

    def get(self, request, pk):
        project = self.get_object(request, pk)
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(ProyectoGradoSerializer(project, context={'request': request}).data)

    def patch(self, request, pk):
        project = self.get_object(request, pk)
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        es_dueno = project.estudiante_id == request.user.id
        if not es_dueno and not es_revisor_de(request.user, project):
            return Response(status=status.HTTP_403_FORBIDDEN)
        # El estudiante solo puede cambiar la descripción (el título lo fija
        # la matriz de consistencia aprobada, ver MatrizAprobarView)
        if es_dueno and request.user.rol == Rol.ESTUDIANTE:
            data = {
                k: v for k, v in request.data.items()
                if k in ('descripcion',)
            }
        else:
            data = request.data

        nueva_etapa = data.get('etapa')
        if nueva_etapa and nueva_etapa != project.etapa:
            error = validar_transicion_etapa(request.user, project, nueva_etapa)
            if error:
                return Response({'etapa': [error]}, status=status.HTTP_400_BAD_REQUEST)

        serializer = ProyectoGradoUpdateSerializer(project, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(ProyectoGradoSerializer(project, context={'request': request}).data)


def _es_docente_de_materia_del_estudiante(user, project):
    """True si el usuario es docente_a_cargo de alguna materia donde está inscrito el estudiante."""
    return project.estudiante.materias_inscritas.filter(
        materia__docente_a_cargo=user
    ).exists()


def _get_matriz(request, pk, matriz_id):
    """Devuelve (project, matriz) o (None, None) si no existe/no se puede ver."""
    project = ProyectoGrado.objects.select_related('estudiante').filter(pk=pk).first()
    if not project or not puede_ver_proyecto(request.user, project):
        return None, None
    matriz = project.matrices.filter(pk=matriz_id).first()
    return project, matriz


def _permiso_decision(request, project, matriz):
    """Valida quién puede votar y si la matriz sigue editable. Devuelve
    (es_docente, es_comite, rol_label) o un Response de error."""
    es_docente = (
        request.user.rol == Rol.DOCENTE
        and _es_docente_de_materia_del_estudiante(request.user, project)
    )
    # El Comité de Evaluación decide como bloque: cualquier miembro activo
    # de ADMIN_ROLES (Director/DTC/Comité) cuenta como decisión del comité.
    es_comite = request.user.rol in ADMIN_ROLES
    if not es_docente and not es_comite:
        return Response(
            {'detail': 'Solo el docente de la materia o el Comité de Evaluación '
                       'pueden decidir sobre esta matriz.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    # `motivo_rechazo` (a diferencia de los motivos por rol) solo se llena cuando
    # el estudiante elige otra matriz entre varias aprobadas: esta quedó
    # descartada por esa elección y ya no está en revisión (evita que un voto
    # posterior la "resucite" a APROBADA pisando la elección del estudiante).
    if matriz.motivo_rechazo:
        return Response(
            {'detail': 'El proyecto ya tiene otro tema elegido; esta matriz ya no está en revisión.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    # Una vez que esta matriz quedó elegida y el proyecto avanzó de etapa, la
    # decisión que la sostiene queda fija (ya se generaron pasos derivados).
    if matriz.elegida and project.etapa != EtapaProyecto.PROPUESTA:
        return Response(
            {'detail': 'Esta matriz ya no se puede editar: el proyecto avanzó de etapa.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    rol_label = 'docente' if es_docente else 'comité de evaluación'
    return es_docente, es_comite, rol_label


def _post_decision(request, project, matriz, decision, rol_label):
    """Efectos tras una votación: fija el proyecto o notifica según corresponda."""
    if decision == DecisionRol.APROBADO:
        if matriz.estado == EstadoMatriz.APROBADA:
            ya_hay_elegida = project.matrices.filter(elegida=True).exclude(pk=matriz.pk).exists()
            if not ya_hay_elegida:
                matriz.elegida = True
                matriz.save(update_fields=['elegida'])
                project.titulo = matriz.tema
                project.estado_aprobacion = EstadoAprobacion.APROBADO
                project.etapa = EtapaProyecto.ANTEPROYECTO
                project.estado = EstadoProyecto.EN_CURSO
                project.save(update_fields=['titulo', 'estado_aprobacion', 'etapa', 'estado', 'updated_at'])
                notify(
                    project.estudiante,
                    f'Tu tema "{matriz.tema}" fue aprobado por docente y comité. '
                    f'Ya puedes subir tu primer documento.',
                    titulo='Tema aprobado',
                    categoria=CategoriaNotificacion.SISTEMA,
                    link=f'/proyectos/{project.id}',
                    emisor=request.user,
                )
            else:
                notify(
                    project.estudiante,
                    f'Tu matriz "{matriz.tema}" también fue aprobada por docente y comité. '
                    f'Puedes elegirla como alternativa a tu tema actual.',
                    titulo='Matriz alternativa aprobada',
                    categoria=CategoriaNotificacion.SISTEMA,
                    link=f'/proyectos/{project.id}',
                    emisor=request.user,
                )
        else:
            notify(
                project.estudiante,
                f'Tu matriz "{matriz.tema}" fue aprobada por {rol_label}, '
                f'falta la otra aprobación.',
                titulo='Matriz aprobada parcialmente',
                categoria=CategoriaNotificacion.SISTEMA,
                link=f'/proyectos/{project.id}',
                emisor=request.user,
            )
    else:
        motivo = matriz.motivo_rechazo_docente or matriz.motivo_rechazo_comite
        notify(
            project.estudiante,
            f'Tu matriz "{matriz.tema}" fue rechazada por {rol_label}.'
            + (f' Motivo: {motivo}' if motivo else ''),
            titulo='Matriz rechazada',
            categoria=CategoriaNotificacion.SISTEMA,
            link=f'/proyectos/{project.id}',
            emisor=request.user,
        )


class MatrizAprobarView(APIView):
    """El docente de la materia y el Comité de Evaluación aprueban una matriz
    de forma independiente; cuando ambos aprobaron, esa matriz fija el título
    oficial del proyecto y este avanza a ANTEPROYECTO (o queda disponible para
    que el estudiante elija, si el proyecto ya tiene otra matriz elegida)."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk, matriz_id):
        project, matriz = _get_matriz(request, pk, matriz_id)
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not matriz:
            return Response(status=status.HTTP_404_NOT_FOUND)

        resultado = _permiso_decision(request, project, matriz)
        if isinstance(resultado, Response):
            return resultado
        es_docente, es_comite, rol_label = resultado

        campos = ['updated_at']
        if es_docente:
            matriz.decision_docente = DecisionRol.APROBADO
            matriz.motivo_rechazo_docente = ''
            campos += ['decision_docente', 'motivo_rechazo_docente']
        if es_comite:
            matriz.decision_comite = DecisionRol.APROBADO
            matriz.motivo_rechazo_comite = ''
            campos += ['decision_comite', 'motivo_rechazo_comite']
        matriz.recalcular_estado()
        campos.append('estado')
        matriz.save(update_fields=campos)

        registrar(
            request.user, 'APROBAR', 'matriz',
            f'Matriz {matriz.orden} ("{matriz.tema}") aprobada por {rol_label}',
            entidad_id=matriz.id, proyecto=project,
        )
        _post_decision(request, project, matriz, DecisionRol.APROBADO, rol_label)

        return Response(ProyectoGradoSerializer(project, context={'request': request}).data)


class MatrizRechazarView(APIView):
    """El docente o el Comité de Evaluación rechazan una matriz con motivo,
    para que el estudiante la corrija y la vuelva a presentar."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk, matriz_id):
        project, matriz = _get_matriz(request, pk, matriz_id)
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not matriz:
            return Response(status=status.HTTP_404_NOT_FOUND)

        resultado = _permiso_decision(request, project, matriz)
        if isinstance(resultado, Response):
            return resultado
        es_docente, es_comite, rol_label = resultado

        motivo = (request.data.get('motivo') or '').strip()
        campos = ['updated_at']
        if es_docente:
            matriz.decision_docente = DecisionRol.RECHAZADO
            matriz.motivo_rechazo_docente = motivo
            campos += ['decision_docente', 'motivo_rechazo_docente']
        if es_comite:
            matriz.decision_comite = DecisionRol.RECHAZADO
            matriz.motivo_rechazo_comite = motivo
            campos += ['decision_comite', 'motivo_rechazo_comite']
        matriz.recalcular_estado()
        campos.append('estado')
        matriz.save(update_fields=campos)

        registrar(
            request.user, 'RECHAZAR', 'matriz',
            f'Matriz {matriz.orden} ("{matriz.tema}") rechazada por {rol_label}',
            entidad_id=matriz.id, proyecto=project,
        )
        _post_decision(request, project, matriz, DecisionRol.RECHAZADO, rol_label)

        return Response(ProyectoGradoSerializer(project, context={'request': request}).data)


class MatrizSeleccionarView(APIView):
    """El estudiante elige, entre varias matrices con doble aprobación, cuál
    alimenta su proyecto; las demás quedan rechazadas automáticamente."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk, matriz_id):
        project = ProyectoGrado.objects.filter(pk=pk, estudiante=request.user).first()
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        matriz = project.matrices.filter(pk=matriz_id).first()
        if not matriz:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if matriz.estado != EstadoMatriz.APROBADA:
            return Response(
                {'detail': 'Solo puedes elegir una matriz con doble aprobación.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # La etapa avanza a ANTEPROYECTO en el mismo instante en que la primera
        # matriz queda elegida, así que no sirve como bloqueo aquí (siempre
        # habría avanzado ya). Se usa en cambio si el estudiante ya subió algún
        # documento: ahí sí cambiar de tema sería destructivo.
        if project.versiones.exists():
            return Response(
                {'detail': 'Ya no puedes cambiar de tema: ya subiste documentos del proyecto.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            matriz.elegida = True
            matriz.save(update_fields=['elegida'])
            project.titulo = matriz.tema
            project.estado_aprobacion = EstadoAprobacion.APROBADO
            project.etapa = EtapaProyecto.ANTEPROYECTO
            project.estado = EstadoProyecto.EN_CURSO
            project.save(update_fields=['titulo', 'estado_aprobacion', 'etapa', 'estado', 'updated_at'])
            otras = project.matrices.filter(
                Q(estado=EstadoMatriz.APROBADA) | Q(elegida=True)
            ).exclude(pk=matriz.pk)
            for otra in otras:
                otra.estado = EstadoMatriz.RECHAZADA
                otra.motivo_rechazo = 'No seleccionada por el estudiante.'
                otra.elegida = False
                otra.save(update_fields=['estado', 'motivo_rechazo', 'elegida', 'updated_at'])

        registrar(
            request.user, 'SELECCIONAR', 'matriz',
            f'Estudiante eligió la matriz {matriz.orden} ("{matriz.tema}") entre varias aprobadas',
            entidad_id=matriz.id, proyecto=project,
        )

        return Response(ProyectoGradoSerializer(project, context={'request': request}).data)


class MatrizDetailView(APIView):
    """El estudiante corrige una matriz rechazada y la vuelve a poner en revisión."""

    permission_classes = [IsAuthenticated]

    def patch(self, request, pk, matriz_id):
        project = ProyectoGrado.objects.filter(pk=pk, estudiante=request.user).first()
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        matriz = project.matrices.filter(pk=matriz_id).first()
        if not matriz:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if matriz.estado != EstadoMatriz.RECHAZADA:
            return Response(
                {'detail': 'Solo puedes editar una matriz rechazada.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = MatrizConsistenciaInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        for field, value in serializer.validated_data.items():
            setattr(matriz, field, value)
        matriz.estado = EstadoMatriz.PENDIENTE
        matriz.decision_docente = DecisionRol.PENDIENTE
        matriz.motivo_rechazo_docente = ''
        matriz.decision_comite = DecisionRol.PENDIENTE
        matriz.motivo_rechazo_comite = ''
        matriz.motivo_rechazo = ''
        matriz.save()

        registrar(request.user, 'EDITAR', 'matriz',
                  f'Matriz {matriz.orden} corregida y reenviada',
                  entidad_id=matriz.id, proyecto=project)

        return Response(ProyectoGradoSerializer(project, context={'request': request}).data)


class ProyectoGradoActiveView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.rol != Rol.ESTUDIANTE:
            return Response(
                {'detail': 'Solo los estudiantes pueden consultar su proyecto activo.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Un proyecto CONCLUIDO se sigue mostrando (en modo lectura en el
        # frontend): solo se excluye para dejar registrar uno nuevo si hace falta.
        project = proyectos_para(request.user).order_by('-created_at').first()
        return Response({
            'project': ProyectoGradoSerializer(project, context={'request': request}).data if project else None,
        })


class VersionListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        project = ProyectoGrado.objects.filter(pk=pk).first()
        if not project or not puede_ver_proyecto(request.user, project):
            return Response(status=status.HTTP_404_NOT_FOUND)
        versiones = project.versiones.prefetch_related(
            'anotaciones', 'revisiones__revisor'
        ).all()
        return Response(VersionSerializer(versiones, many=True).data)

    def post(self, request, pk):
        project = ProyectoGrado.objects.filter(pk=pk).first()
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if project.estudiante_id != request.user.id:
            return Response(
                {'detail': 'Solo el estudiante dueño puede subir versiones.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if project.estado == EstadoProyecto.CONCLUIDO:
            return Response(
                {'detail': 'El proyecto ya está concluido: no se pueden subir más versiones.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = VersionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            ultimo = project.versiones.aggregate(n=Max('numero_version'))['n'] or 0
            version = Version.objects.create(
                proyecto=project,
                numero_version=ultimo + 1,
                url_pdf=serializer.validated_data['url_pdf'],
                nombre_archivo=serializer.validated_data.get('nombre_archivo', ''),
                estado=EstadoVersion.EN_REVISION,
            )
            project.estado = EstadoProyecto.EN_REVISION
            project.save(update_fields=['estado', 'updated_at'])
            crear_revisiones_para(version)
        registrar(request.user, 'SUBIR_VERSION', 'version',
                  f'V{version.numero_version} de "{project.titulo}" subida',
                  entidad_id=version.id, proyecto=project)

        notify_many(
            revisores_de(project),
            f"{request.user.nombre} subió la versión V{version.numero_version} "
            f"de \"{project.titulo}\".",
            titulo='Nueva entrega',
            categoria=CategoriaNotificacion.ENTREGA,
            link=f"/revision/{version.id}",
            emisor=request.user,
        )

        return Response(
            VersionSerializer(version).data, status=status.HTTP_201_CREATED
        )


class VersionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        version = (
            Version.objects.select_related('proyecto__estudiante')
            .prefetch_related('anotaciones', 'revisiones__revisor')
            .filter(pk=pk)
            .first()
        )
        if not version or not puede_ver_proyecto(request.user, version.proyecto):
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(VersionSerializer(version).data)

    def delete(self, request, pk):
        version = (
            Version.objects.select_related('proyecto__estudiante')
            .filter(pk=pk)
            .first()
        )
        if not version or not puede_ver_proyecto(request.user, version.proyecto):
            return Response(status=status.HTTP_404_NOT_FOUND)
        if version.proyecto.estudiante_id != request.user.id:
            return Response(
                {'detail': 'Solo el estudiante dueño puede eliminar sus versiones.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        ultima = version.proyecto.versiones.order_by('-numero_version').first()
        if ultima and version.id != ultima.id:
            return Response(
                {'detail': 'Solo puedes eliminar la última versión subida.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if version.estado != EstadoVersion.EN_REVISION:
            return Response(
                {'detail': 'No puedes eliminar una versión que ya fue revisada.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if version.anotaciones.exists():
            return Response(
                {'detail': 'No puedes eliminar una versión que ya tiene observaciones.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        logger.info(
            'Versión V%s del proyecto %s eliminada por %s',
            version.numero_version, version.proyecto_id, request.user.email,
        )
        version.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class VersionReviewView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        version = (
            Version.objects.select_related('proyecto__estudiante')
            .filter(pk=pk)
            .first()
        )
        if not version:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not es_revisor_de(request.user, version.proyecto):
            return Response(
                {'detail': 'No tienes permisos para revisar esta versión.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        accion = request.data.get('accion')
        if accion not in ('APROBAR', 'OBSERVAR'):
            return Response(
                {'detail': "La acción debe ser 'APROBAR' u 'OBSERVAR'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        estado_revision = (
            EstadoRevision.APROBADO if accion == 'APROBAR' else EstadoRevision.OBSERVADO
        )

        relacion = TutorTribunal.objects.filter(
            estudiante=version.proyecto.estudiante,
            docente=request.user,
            is_active=True,
        ).first()

        if relacion:
            # Revisión por revisor: la versión se aprueba solo cuando el tutor
            # y TODOS los tribunales aprueban; se observa si cualquiera observa.
            revision, _ = VersionRevision.objects.get_or_create(
                version=version,
                revisor=request.user,
                defaults={'rol_revision': relacion.relacion},
            )
            revision.estado = estado_revision
            revision.save(update_fields=['estado', 'actualizado_el'])
            recalcular_estado_version(version)
        elif request.user.rol in ADMIN_ROLES:
            # La Dirección puede fijar el estado directamente
            version.estado = (
                EstadoVersion.APROBADO if accion == 'APROBAR' else EstadoVersion.OBSERVADO
            )
            version.save(update_fields=['estado'])
        else:
            return Response(
                {'detail': 'La revisión de documentos es exclusiva del tutor y los tribunales asignados.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        version.refresh_from_db()
        registrar(request.user, accion, 'version',
                  f'V{version.numero_version} de "{version.proyecto.titulo}": registró {accion}',
                  entidad_id=version.id, proyecto=version.proyecto)
        logger.info(
            'Versión %s del proyecto %s: %s registró %s (estado agregado: %s)',
            version.numero_version, version.proyecto_id,
            request.user.email, accion, version.estado,
        )

        notify(
            version.proyecto.estudiante,
            f"Tu versión V{version.numero_version} de "
            f"\"{version.proyecto.titulo}\" fue "
            f"{'aprobada' if accion == 'APROBAR' else 'observada'} por "
            f"{request.user.nombre}.",
            titulo='Versión aprobada' if accion == 'APROBAR' else 'Versión observada',
            categoria=CategoriaNotificacion.OBSERVACION,
            prioridad=Prioridad.ALTA,
            link=f"/revision/{version.id}",
            emisor=request.user,
        )

        return Response(VersionSerializer(version).data)


DRIVE_DOWNLOAD_URL = 'https://drive.usercontent.google.com/download'
MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB
DRIVE_TIMEOUT = 30
# Las páginas intermedias de confirmación de Drive pesan unos pocos KB.
INTERSTITIAL_MAX_BYTES = 1024 * 1024
# UA de navegador: Drive entrega contenido distinto (o páginas de bot) ante UAs raros.
BROWSER_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/124.0 Safari/537.36'
)
_HIDDEN_INPUT_RE = re.compile(
    r'<input[^>]*\btype="hidden"[^>]*\bname="([^"]+)"[^>]*\bvalue="([^"]*)"',
    re.IGNORECASE,
)
_FORM_ACTION_RE = re.compile(r'<form[^>]*\baction="([^"]+)"', re.IGNORECASE)


class _ProxyError(Exception):
    """Error con mensaje listo para el usuario y código HTTP asociado."""

    def __init__(self, detail, status_code=status.HTTP_422_UNPROCESSABLE_ENTITY):
        super().__init__(detail)
        self.detail = detail
        self.status = status_code


class VersionPdfProxyView(APIView):
    """Descarga el PDF desde Google Drive y lo sirve al frontend (evita CORS).

    Maneja la pantalla intermedia de advertencia antivirus que Drive muestra para
    archivos grandes (extrae el token de confirmación y reintenta), y devuelve
    mensajes de error específicos según la causa real del fallo.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        version = (
            Version.objects.select_related('proyecto__estudiante')
            .filter(pk=pk)
            .first()
        )
        if not version or not puede_ver_proyecto(request.user, version.proyecto):
            return Response(status=status.HTTP_404_NOT_FOUND)

        file_id = version.drive_file_id
        if not file_id and not is_direct_pdf_url(version.url_pdf):
            return Response(
                {'detail': 'El link de Google Drive de esta versión no es válido.'},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        session = http_requests.Session()
        session.headers.update({'User-Agent': BROWSER_USER_AGENT})
        try:
            upstream, iterator, first_chunk = self._open_pdf_stream(
                session, version, file_id
            )
        except _ProxyError as err:
            session.close()
            return Response({'detail': err.detail}, status=err.status)
        except http_requests.Timeout:
            session.close()
            return Response(
                {'detail': 'Google Drive tardó demasiado en responder. '
                           'Intenta de nuevo en unos minutos.'},
                status=status.HTTP_504_GATEWAY_TIMEOUT,
            )
        except http_requests.ConnectionError:
            session.close()
            return Response(
                {'detail': 'No se pudo conectar con Google Drive. '
                           'Revisa la conexión del servidor.'},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except http_requests.RequestException:
            session.close()
            logger.exception('Error descargando el PDF de la versión %s', version.id)
            return Response(
                {'detail': 'No se pudo descargar el documento desde Google Drive.'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        def stream():
            total = len(first_chunk)
            try:
                yield first_chunk
                for chunk in iterator:
                    total += len(chunk)
                    if total > MAX_PDF_BYTES:
                        logger.warning(
                            'PDF de la versión %s supera 50MB sin declararlo; '
                            'stream cortado', version.id,
                        )
                        return
                    yield chunk
            finally:
                upstream.close()
                session.close()

        response = StreamingHttpResponse(stream(), content_type='application/pdf')
        response['Content-Disposition'] = (
            f'inline; filename="{version.nombre_archivo or f"version_{version.id}.pdf"}"'
        )
        response['Cache-Control'] = 'private, max-age=3600'
        return response

    # -- helpers de descarga ------------------------------------------------

    def _open_pdf_stream(self, session, version, file_id):
        """Devuelve (upstream, iterator, first_chunk) listos para retransmitir.

        Lanza _ProxyError (mensaje específico) si Drive no entrega un PDF.
        """
        if file_id:
            upstream = session.get(
                DRIVE_DOWNLOAD_URL,
                params={'id': file_id, 'export': 'download'},
                stream=True,
                timeout=DRIVE_TIMEOUT,
            )
        else:
            upstream = session.get(
                version.url_pdf, stream=True, timeout=DRIVE_TIMEOUT
            )

        upstream, iterator, first_chunk = self._peek(upstream)
        if first_chunk.startswith(b'%PDF'):
            return upstream, iterator, first_chunk

        # Para archivos grandes, Drive responde una página HTML de confirmación
        # antivirus en vez de los bytes; extraemos el token y reintentamos.
        if file_id and self._looks_like_html(upstream, first_chunk):
            html = self._read_text(iterator, first_chunk)
            upstream.close()
            params = self._extract_confirm_params(html)
            if not params:
                raise _ProxyError(
                    'Google Drive no entregó el PDF: el archivo puede ser privado '
                    'o requerir inicio de sesión. Compártelo como «Cualquier '
                    'persona con el enlace».'
                )
            action = params.pop('_action', DRIVE_DOWNLOAD_URL)
            upstream = session.get(
                action, params=params, stream=True, timeout=DRIVE_TIMEOUT
            )
            upstream, iterator, first_chunk = self._peek(upstream)
            if first_chunk.startswith(b'%PDF'):
                return upstream, iterator, first_chunk
            upstream.close()
            raise _ProxyError(
                'El enlace de Google Drive no entregó un PDF tras la confirmación. '
                'Verifica que apunte a un archivo PDF público.'
            )

        upstream.close()
        raise _ProxyError(
            'El archivo no es un PDF accesible. Verifica que el link sea público '
            'y apunte a un PDF.'
        )

    @staticmethod
    def _peek(upstream):
        """Valida status/tamaño y extrae el primer chunk del cuerpo."""
        if upstream.status_code != 200:
            upstream.close()
            raise _ProxyError(
                'Google Drive rechazó la descarga. Verifica que el archivo esté '
                'compartido como «Cualquier persona con el enlace».'
            )

        declared = upstream.headers.get('Content-Length')
        if declared and declared.isdigit() and int(declared) > MAX_PDF_BYTES:
            upstream.close()
            raise _ProxyError(
                'El documento supera el límite de 50 MB. Sube una versión más '
                'liviana.'
            )

        iterator = upstream.iter_content(chunk_size=64 * 1024)
        try:
            first_chunk = next(iterator)
        except StopIteration:
            first_chunk = b''
        return upstream, iterator, first_chunk

    @staticmethod
    def _looks_like_html(upstream, first_chunk):
        ctype = upstream.headers.get('Content-Type', '').lower()
        if 'text/html' in ctype:
            return True
        head = first_chunk.lstrip()[:512].lower()
        return head.startswith(b'<!doctype html') or head.startswith(b'<html')

    @staticmethod
    def _read_text(iterator, first_chunk):
        """Acumula el cuerpo (HTML pequeño) sin reventar memoria."""
        buf = bytearray(first_chunk)
        for chunk in iterator:
            buf.extend(chunk)
            if len(buf) > INTERSTITIAL_MAX_BYTES:
                break
        return buf.decode('utf-8', errors='replace')

    @staticmethod
    def _extract_confirm_params(html):
        """Extrae los campos del formulario de descarga de la página intermedia."""
        params = {name: value for name, value in _HIDDEN_INPUT_RE.findall(html)}
        if not params:
            return None
        action_match = _FORM_ACTION_RE.search(html)
        action = action_match.group(1) if action_match else DRIVE_DOWNLOAD_URL
        params['_action'] = action.replace('&amp;', '&')
        return params


class DefensaView(APIView):
    """Programación y registro del resultado de la defensa de un proyecto."""

    permission_classes = [IsAuthenticated]

    def _get_project(self, request, pk):
        project = ProyectoGrado.objects.filter(pk=pk).first()
        if not project or not puede_ver_proyecto(request.user, project):
            return None
        return project

    def get(self, request, pk):
        project = self._get_project(request, pk)
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        defensa = Defensa.objects.filter(proyecto=project).first()
        if not defensa:
            return Response(None)
        return Response(DefensaSerializer(defensa, context={'request': request}).data)

    def post(self, request, pk):
        project = self._get_project(request, pk)
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if request.user.rol not in ADMIN_ROLES:
            return Response(
                {'detail': 'Solo la Dirección puede programar defensas.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if Defensa.objects.filter(proyecto=project).exists():
            return Response(
                {'detail': 'Este proyecto ya tiene una defensa. Edítala en lugar de crear otra.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not project.versiones.filter(estado=EstadoVersion.APROBADO).exists():
            return Response(
                {'detail': 'Para programar la defensa el proyecto necesita al menos '
                           'una versión aprobada.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        tipo_defensa = request.data.get('tipo_defensa', TipoDefensa.INTERNA)
        if tipo_defensa == TipoDefensa.INTERNA:
            f3 = project.formularios.prefetch_related('entregas').filter(tipo='F3').first()
            f3_completo = bool(f3) and f3.entregas.exists() and all(
                e.estado == 'ENTREGADO' for e in f3.entregas.all()
            )
            if not f3_completo:
                return Response(
                    {'detail': 'La defensa interna se habilita recién cuando el '
                               'formulario F3 está completo.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        serializer = DefensaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        defensa = serializer.save(proyecto=project, creado_por=request.user)

        if project.etapa != EtapaProyecto.DEFENSA:
            project.etapa = EtapaProyecto.DEFENSA
            project.save(update_fields=['etapa', 'updated_at'])

        from apps.schedules.models import Cronograma

        fecha_evento = timezone.localtime(defensa.fecha_hora).date()
        evento = Cronograma.objects.create(
            tipo='DEFENSA',
            descripcion=f'DEFENSA - {project.titulo}'[:255],
            fecha_inicio=fecha_evento,
            fecha_fin=fecha_evento,
            semestre=1,
            creado_por=request.user,
        )
        evento.usuarios.set(personas_del_proyecto(project))
        defensa.evento_cronograma = evento
        defensa.save(update_fields=['evento_cronograma'])

        tribunal = [
            rel.docente
            for rel in project.estudiante.tutores_asignados.filter(
                relacion='TRIBUNAL', is_active=True
            ).select_related('docente')
        ]
        fecha = timezone.localtime(defensa.fecha_hora).strftime('%d/%m/%Y %H:%M')
        notify_many(
            [project.estudiante, *tribunal],
            f'La defensa de "{project.titulo}" fue programada para el {fecha}'
            + (f' en {defensa.lugar}.' if defensa.lugar else '.'),
            titulo='Defensa programada',
            categoria=CategoriaNotificacion.RECORDATORIO,
            prioridad=Prioridad.ALTA,
            link=f'/proyectos/{project.id}',
            emisor=request.user,
        )
        logger.info('Defensa programada para el proyecto %s por %s', project.id, request.user.email)
        return Response(
            DefensaSerializer(defensa, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    def patch(self, request, pk):
        project = self._get_project(request, pk)
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if request.user.rol not in ADMIN_ROLES:
            return Response(
                {'detail': 'Solo la Dirección puede actualizar la defensa.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        defensa = Defensa.objects.filter(proyecto=project).first()
        if not defensa:
            return Response(
                {'detail': 'Este proyecto aún no tiene una defensa programada.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # El resultado ya no se elige a mano: se deriva de la calificación
        # (>=51 aprobado) al marcar la defensa como realizada.
        data = {k: v for k, v in request.data.items() if k != 'resultado'}
        serializer = DefensaSerializer(defensa, data=data, partial=True)
        serializer.is_valid(raise_exception=True)

        nuevo_estado = serializer.validated_data.get('estado', defensa.estado)
        if nuevo_estado == EstadoDefensa.REALIZADA:
            calificacion = serializer.validated_data.get('calificacion', defensa.calificacion)
            if calificacion is None:
                return Response(
                    {'detail': 'Para marcar la defensa como realizada debes registrar '
                               'la calificación.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            serializer.validated_data['resultado'] = (
                ResultadoDefensa.APROBADO if calificacion >= NOTA_MINIMA_APROBACION
                else ResultadoDefensa.REPROBADO
            )

        defensa = serializer.save()

        if defensa.evento_cronograma_id:
            evento = defensa.evento_cronograma
            fecha_evento = timezone.localtime(defensa.fecha_hora).date()
            if evento.fecha_inicio != fecha_evento or evento.fecha_fin != fecha_evento:
                evento.fecha_inicio = fecha_evento
                evento.fecha_fin = fecha_evento
                evento.save(update_fields=['fecha_inicio', 'fecha_fin', 'updated_at'])

        if defensa.estado == EstadoDefensa.REALIZADA:
            aprobada = defensa.resultado == ResultadoDefensa.APROBADO
            if aprobada and defensa.tipo_defensa == TipoDefensa.PUBLICA and project.estado != EstadoProyecto.CONCLUIDO:
                project.estado = EstadoProyecto.CONCLUIDO
                project.etapa = EtapaProyecto.DEFENSA
                project.save(update_fields=['estado', 'etapa', 'updated_at'])
            notify(
                project.estudiante,
                f'Tu defensa de "{project.titulo}" fue registrada: '
                f'{defensa.get_resultado_display()}.',
                titulo='Resultado de defensa',
                categoria=CategoriaNotificacion.SISTEMA,
                prioridad=Prioridad.ALTA,
                link=f'/proyectos/{project.id}',
                emisor=request.user,
            )
            logger.info(
                'Defensa del proyecto %s registrada como %s (%s) por %s',
                project.id, defensa.resultado, defensa.calificacion, request.user.email,
            )

        return Response(DefensaSerializer(defensa, context={'request': request}).data)


class FormularioListCreateView(APIView):
    """F1-F4: checkpoints fijos por proyecto, creados por el docente de la
    materia (o la Dirección) cuando corresponde. Cada participante entrega
    solo un link (nunca un archivo)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        proyecto_id = request.query_params.get('proyecto')
        if not proyecto_id:
            return Response(
                {'detail': 'Falta el parámetro proyecto.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        project = ProyectoGrado.objects.filter(pk=proyecto_id).first()
        if not project or not puede_ver_proyecto(request.user, project):
            return Response(status=status.HTTP_404_NOT_FOUND)
        formularios = project.formularios.prefetch_related('entregas').all()
        return Response(FormularioSerializer(formularios, many=True).data)

    def post(self, request):
        tipo = request.data.get('tipo')
        if tipo not in TipoFormulario.values:
            return Response(
                {'detail': 'Tipo de formulario inválido.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        project = (
            ProyectoGrado.objects.select_related('estudiante')
            .filter(pk=request.data.get('proyecto'))
            .first()
        )
        if not project:
            return Response(status=status.HTTP_404_NOT_FOUND)
        es_docente = (
            request.user.rol == Rol.DOCENTE
            and _es_docente_de_materia_del_estudiante(request.user, project)
        )
        if not es_docente and request.user.rol not in ADMIN_ROLES:
            return Response(
                {'detail': 'Solo el docente de la materia o la Dirección pueden '
                           'habilitar este formulario.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if Formulario.objects.filter(proyecto=project, tipo=tipo).exists():
            return Response(
                {'detail': f'El formulario {tipo} ya fue creado para este proyecto.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        formulario = crear_formulario(project, tipo, request.user)

        return Response(
            FormularioSerializer(formulario).data, status=status.HTTP_201_CREATED
        )


class FormularioEntregaDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, pk):
        entrega = (
            FormularioEntrega.objects.select_related(
                'formulario__proyecto__estudiante', 'usuario',
            )
            .filter(pk=pk)
            .first()
        )
        if not entrega:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not entrega.formulario.activo:
            return Response(
                {'detail': 'Este formulario fue deshabilitado: su actividad fue eliminada del cronograma.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        project = entrega.formulario.proyecto
        es_propio = entrega.usuario_id == request.user.id
        es_gestor = request.user.rol in ADMIN_ROLES or (
            request.user.rol == Rol.DOCENTE
            and _es_docente_de_materia_del_estudiante(request.user, project)
        )
        if not es_propio and not es_gestor:
            return Response(status=status.HTTP_403_FORBIDDEN)

        campos = []
        if 'link_url' in request.data:
            entrega.link_url = (request.data.get('link_url') or '').strip()
            entrega.estado = (
                EstadoEntregaFormulario.ENTREGADO if entrega.link_url
                else EstadoEntregaFormulario.PENDIENTE
            )
            entrega.entregado_el = timezone.now() if entrega.link_url else None
            campos += ['link_url', 'estado', 'entregado_el']
        if 'nombre_archivo' in request.data:
            entrega.nombre_archivo = (request.data.get('nombre_archivo') or '').strip()
            campos.append('nombre_archivo')
        # Nota/acta: solo tiene sentido en F3/F4, y solo la llena quien gestiona.
        if entrega.formulario.tipo in ('F3', 'F4') and es_gestor:
            if 'nota' in request.data:
                entrega.nota = request.data.get('nota')
                campos.append('nota')
            if 'acta_url' in request.data:
                entrega.acta_url = (request.data.get('acta_url') or '').strip()
                campos.append('acta_url')

        if not campos:
            return Response(
                {'detail': 'No hay nada para actualizar.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        entrega.save(update_fields=campos)

        registrar(request.user, 'ENTREGAR', 'formulario_entrega',
                  f'{entrega.rol} entregó {entrega.formulario.tipo} de "{project.titulo}"',
                  entidad_id=entrega.id, proyecto=project)

        return Response(FormularioEntregaSerializer(entrega).data)


class MatrizCorreccionesExportView(APIView):
    """Exporta a PDF la matriz de correcciones (anotaciones) de un proyecto."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from apps.annotations.models import Anotacion
        from apps.reports.exports import _pdf_response

        project = ProyectoGrado.objects.filter(pk=pk).first()
        if not project or not puede_ver_proyecto(request.user, project):
            return Response(status=status.HTTP_404_NOT_FOUND)

        anotaciones = (
            Anotacion.objects.filter(version__proyecto=project)
            .select_related('autor', 'version')
            .order_by('version__numero_version', 'codigo')
        )
        filas = [
            [
                f"V{a.version.numero_version}",
                a.codigo_display,
                a.autor.nombre,
                a.nota_observacion.comentario if a.nota_observacion else '',
                a.accion_realizada or '—',
                a.estado,
                a.veces_reobservada,
            ]
            for a in anotaciones
        ]
        columnas = [
            ('Versión', 'version', 10),
            ('Código', 'codigo', 12),
            ('Revisor', 'revisor', 25),
            ('Observación', 'observacion', 45),
            ('Corrección', 'correccion', 45),
            ('Estado', 'estado', 15),
            ('Reobs.', 'reobs', 8),
        ]
        return _pdf_response(
            filas, columnas=columnas,
            titulo_doc=f'AcademicFlow — Matriz de correcciones: {project.titulo}',
            prefijo='matriz_correcciones',
        )
