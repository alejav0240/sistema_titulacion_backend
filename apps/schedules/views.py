import csv
from datetime import datetime
from io import TextIOWrapper

from django.db.models import Q
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.academic.models import Grupo
from apps.schedules.models import Cronograma, PlantillaActividad, TipoActividad
from apps.schedules.serializers import (
    CronogramaSerializer,
    PlantillaActividadSerializer,
    TipoActividadSerializer,
)
from apps.audit.services import registrar
from apps.users.models import Rol
from apps.users.permissions import ADMIN_ROLES, IsAuthenticated

# TUTOR y TRIBUNAL son solo lectura en el cronograma
CREADORES = set(ADMIN_ROLES) | {Rol.DOCENTE}

ROL_A_PUBLICO = {
    Rol.ESTUDIANTE: 'ESTUDIANTES',
    Rol.DOCENTE: 'DOCENTES',
    Rol.TUTOR: 'TUTORES',
    Rol.TRIBUNAL: 'TRIBUNALES',
}


def grupos_de(user):
    """IDs de grupos a los que pertenece el usuario vía sus materias."""
    if user.rol == Rol.ESTUDIANTE:
        return set(
            Grupo.objects.filter(
                materias__estudiantes__estudiante=user
            ).values_list('id', flat=True)
        )
    return set(
        Grupo.objects.filter(
            materias__docente_a_cargo=user
        ).values_list('id', flat=True)
    )


def cronogramas_para(user):
    """Visible si: el usuario lo creó, o está en sus `usuarios` puntuales
    (manda sobre publicos/grupos), o (sin públicos O su rol está) Y (sin
    grupos O pertenece a alguno)."""
    qs = Cronograma.objects.select_related('creado_por').prefetch_related('grupos', 'usuarios')
    if user.rol in ADMIN_ROLES:
        return qs

    publico = ROL_A_PUBLICO.get(user.rol)
    mis_grupos = grupos_de(user)
    # Si el evento tiene usuarios puntuales asignados, la visibilidad por
    # rol/grupo queda anulada para todos los que no estén ahí (usuarios manda).
    visibilidad_normal = Q(usuarios__isnull=True)
    visibilidad_normal &= (Q(publicos=[]) | Q(publicos__contains=publico)) if publico else Q(publicos=[])
    visibilidad_normal &= Q(grupos__isnull=True) | Q(grupos__in=mis_grupos)

    qs = qs.filter(
        Q(creado_por=user) | Q(usuarios=user) | visibilidad_normal
    ).distinct()
    return qs


class CronogramaListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = cronogramas_para(request.user)
        desde = request.query_params.get('from')
        if desde:
            qs = qs.filter(fecha_fin__gte=desde)
        hasta = request.query_params.get('to')
        if hasta:
            qs = qs.filter(fecha_inicio__lte=hasta)
        semestre = request.query_params.get('semestre')
        if semestre:
            qs = qs.filter(semestre=semestre)
        tipo = request.query_params.get('tipo')
        if tipo:
            qs = qs.filter(tipo=tipo.strip().upper())
        return Response(CronogramaSerializer(qs, many=True).data)

    def post(self, request):
        if request.user.rol not in CREADORES:
            return Response(
                {'detail': 'Sin permisos para crear eventos del cronograma.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = CronogramaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        evento = serializer.save(creado_por=request.user)
        registrar(request.user, 'CREAR', 'cronograma',
                  f'Actividad "{evento.descripcion}" creada', entidad_id=evento.id)
        return Response(CronogramaSerializer(evento).data, status=status.HTTP_201_CREATED)


class CronogramaDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _check_permission(self, request, evento):
        if request.user.rol in ADMIN_ROLES:
            return True
        return (
            request.user.rol in CREADORES
            and evento.creado_por_id == request.user.id
        )

    def patch(self, request, pk):
        evento = Cronograma.objects.filter(pk=pk).first()
        if not evento:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not self._check_permission(request, evento):
            return Response(status=status.HTTP_403_FORBIDDEN)
        serializer = CronogramaSerializer(evento, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        registrar(request.user, 'EDITAR', 'cronograma',
                  f'Actividad "{evento.descripcion}" editada', entidad_id=evento.id)
        return Response(serializer.data)

    def delete(self, request, pk):
        evento = Cronograma.objects.filter(pk=pk).first()
        if not evento:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not self._check_permission(request, evento):
            return Response(status=status.HTTP_403_FORBIDDEN)

        from apps.projects.models import Formulario
        # Los formularios que esta actividad habilitó dependen netamente de que
        # ella exista: si se borra por error, quedan deshabilitados en su vista
        # en vez de seguir pidiéndose como si nada.
        Formulario.objects.filter(actividad_cronograma=evento).update(activo=False)

        registrar(request.user, 'ELIMINAR', 'cronograma',
                  f'Actividad "{evento.descripcion}" eliminada', entidad_id=evento.id)
        evento.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PlantillaActividadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        plantillas = PlantillaActividad.objects.all()
        return Response(PlantillaActividadSerializer(plantillas, many=True).data)

    def post(self, request):
        serializer = PlantillaActividadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plantilla, _ = PlantillaActividad.objects.get_or_create(
            nombre=serializer.validated_data['nombre'].strip().upper()
        )
        return Response(PlantillaActividadSerializer(plantilla).data, status=status.HTTP_201_CREATED)


class TipoActividadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        tipos = TipoActividad.objects.all()
        return Response(TipoActividadSerializer(tipos, many=True).data)

    def post(self, request):
        serializer = TipoActividadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tipo, _ = TipoActividad.objects.get_or_create(
            nombre=serializer.validated_data['nombre'].strip().upper()
        )
        return Response(TipoActividadSerializer(tipo).data, status=status.HTTP_201_CREATED)


class CronogramaImportView(APIView):
    """CSV: descripcion,tipo,grupos,publicos,fechainicio,fechafin
    grupos/publicos separados por | o ; (vacíos = todos)."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.rol not in CREADORES:
            return Response(status=status.HTTP_403_FORBIDDEN)
        if 'file' not in request.FILES:
            return Response(
                {'detail': 'Se requiere un archivo CSV.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        resultados = {'creados': 0, 'errors': []}
        decoded = TextIOWrapper(request.FILES['file'], encoding='utf-8')
        reader = csv.DictReader(decoded)
        for i, row in enumerate(reader, start=2):
            descripcion = (row.get('descripcion') or '').strip().upper()
            tipo = (row.get('tipo') or '').strip().upper()
            grupos_raw = (row.get('grupos') or row.get('grupo') or '').strip()
            publicos_raw = (row.get('publicos') or row.get('publico') or '').strip()
            fecha_inicio = (row.get('fechainicio') or '').strip()
            fecha_fin = (row.get('fechafin') or '').strip() or fecha_inicio

            if not descripcion or not tipo or not fecha_inicio:
                resultados['errors'].append(
                    {'row': i, 'error': 'descripcion, tipo o fechainicio faltantes'}
                )
                continue
            try:
                inicio = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
                fin = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
            except ValueError:
                resultados['errors'].append(
                    {'row': i, 'error': 'Fechas inválidas (use YYYY-MM-DD)'}
                )
                continue
            if fin < inicio:
                resultados['errors'].append({'row': i, 'error': 'fechafin anterior a fechainicio'})
                continue

            publicos = [
                p.strip().upper()
                for p in publicos_raw.replace(';', '|').split('|')
                if p.strip()
            ]
            invalidos = [p for p in publicos if p not in ('ESTUDIANTES', 'DOCENTES', 'TUTORES', 'TRIBUNALES')]
            if invalidos:
                resultados['errors'].append(
                    {'row': i, 'error': f'Públicos inválidos: {", ".join(invalidos)}'}
                )
                continue

            nombres_grupos = [
                g.strip().upper()
                for g in grupos_raw.replace(';', '|').split('|')
                if g.strip()
            ]
            grupos, faltantes = [], []
            for nombre in nombres_grupos:
                grupo = Grupo.objects.filter(nombre=nombre).first()
                if grupo:
                    grupos.append(grupo)
                else:
                    faltantes.append(nombre)
            if faltantes:
                resultados['errors'].append(
                    {'row': i, 'error': f'Grupos no encontrados: {", ".join(faltantes)}'}
                )
                continue

            TipoActividad.objects.get_or_create(nombre=tipo)
            PlantillaActividad.objects.get_or_create(nombre=descripcion)
            evento = Cronograma.objects.create(
                descripcion=descripcion,
                tipo=tipo,
                publicos=publicos,
                fecha_inicio=inicio,
                fecha_fin=fin,
                semestre=1,
                creado_por=request.user,
            )
            evento.grupos.set(grupos)
            resultados['creados'] += 1
        if resultados['creados']:
            registrar(request.user, 'IMPORTAR', 'cronograma',
                      f"{resultados['creados']} actividades importadas por CSV")
        return Response(resultados)
