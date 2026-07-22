import csv
import logging
import secrets
from io import TextIOWrapper

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Count, Q
from django.template.loader import render_to_string
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.academic.models import EstudiantesMateria, Grupo, Materia
from apps.audit.services import registrar
from apps.academic.serializers import GrupoSerializer, InscripcionSerializer, MateriaSerializer
from apps.users.models import Rol, Usuario
from apps.users.permissions import (
    ADMIN_ROLES,
    IsAuthenticated,
    IsDirectorOrDTC,
)

logger = logging.getLogger(__name__)


def materias_para(user):
    qs = Materia.objects.select_related('docente_a_cargo').annotate(
        num_estudiantes=Count('estudiantes', distinct=True),
    )
    if user.rol in ADMIN_ROLES:
        return qs
    if user.rol == Rol.ESTUDIANTE:
        return qs.filter(estudiantes__estudiante=user)
    return qs.filter(docente_a_cargo=user)


def _con_progreso(materias):
    from apps.projects.models import Version

    materia_ids = [m.id for m in materias]
    if not materia_ids:
        return materias

    # 1 query: materia → estudiantes
    inscripciones = EstudiantesMateria.objects.filter(
        materia_id__in=materia_ids
    ).values('materia_id', 'estudiante_id')

    materia_to_students: dict[int, set[int]] = {}
    all_student_ids: set[int] = set()
    for i in inscripciones:
        materia_to_students.setdefault(i['materia_id'], set()).add(i['estudiante_id'])
        all_student_ids.add(i['estudiante_id'])

    # 1 query: versiones agregadas por estudiante
    stats_qs = (
        Version.objects.filter(proyecto__estudiante_id__in=all_student_ids)
        .values('proyecto__estudiante_id')
        .annotate(
            total=Count('id'),
            aprobadas=Count('id', filter=Q(estado='APROBADO')),
        )
    ) if all_student_ids else []

    student_stats = {s['proyecto__estudiante_id']: s for s in stats_qs}

    for materia in materias:
        sids = materia_to_students.get(materia.id, set())
        materia._total_versiones = sum(student_stats.get(s, {}).get('total', 0) for s in sids)
        materia._versiones_aprobadas = sum(student_stats.get(s, {}).get('aprobadas', 0) for s in sids)

    return materias


class MateriaListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = materias_para(request.user)
        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(nombre__icontains=search) | Q(grupo__icontains=search)
            )
        semestre = request.query_params.get('semestre')
        if semestre:
            qs = qs.filter(semestre=semestre)
        gestion_anio = request.query_params.get('gestion_anio')
        if gestion_anio:
            qs = qs.filter(gestion_anio=gestion_anio)
        gestion_semestre = request.query_params.get('gestion_semestre')
        if gestion_semestre:
            qs = qs.filter(gestion_semestre=gestion_semestre)
        materias = _con_progreso(list(qs))
        return Response(MateriaSerializer(materias, many=True).data)

    def post(self, request):
        if request.user.rol != Rol.DIRECTOR:
            return Response(
                {'detail': 'Solo el Director puede crear materias.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = MateriaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        materia = serializer.save()
        registrar(request.user, 'CREAR', 'materia',
                  f'Materia "{materia.nombre}" creada', entidad_id=materia.id, materia=materia)
        materia.num_estudiantes = 0
        return Response(
            MateriaSerializer(materia).data, status=status.HTTP_201_CREATED
        )


class MateriaDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        materia = materias_para(request.user).filter(pk=pk).first()
        if not materia:
            return Response(status=status.HTTP_404_NOT_FOUND)
        _con_progreso([materia])
        return Response(MateriaSerializer(materia).data)

    def patch(self, request, pk):
        if request.user.rol != Rol.DIRECTOR:
            return Response(
                {'detail': 'Solo el Director puede editar materias.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        materia = Materia.objects.filter(pk=pk).first()
        if not materia:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = MateriaSerializer(materia, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        registrar(request.user, 'EDITAR', 'materia',
                  f'Materia "{materia.nombre}" editada', entidad_id=materia.id, materia=materia)
        return Response(serializer.data)

    def delete(self, request, pk):
        if request.user.rol != Rol.DIRECTOR:
            return Response(
                {'detail': 'Solo el Director puede eliminar materias.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        materia = Materia.objects.filter(pk=pk).first()
        if not materia:
            return Response(status=status.HTTP_404_NOT_FOUND)
        registrar(request.user, 'ELIMINAR', 'materia',
                  f'Materia "{materia.nombre}" eliminada', entidad_id=materia.id)
        materia.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MateriaEstudiantesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from django.db.models import Prefetch
        from apps.projects.models import ProyectoGrado

        materia = materias_para(request.user).filter(pk=pk).first()
        if not materia:
            return Response(status=status.HTTP_404_NOT_FOUND)
        inscripciones = materia.estudiantes.select_related('estudiante').prefetch_related(
            Prefetch(
                'estudiante__proyectos',
                queryset=ProyectoGrado.objects.exclude(estado='CONCLUIDO')
                .order_by('-created_at')
                .prefetch_related('matrices', 'formularios__entregas'),
                to_attr='_proyectos_prefetch',
            )
        )
        return Response(InscripcionSerializer(inscripciones, many=True).data)

    def post(self, request, pk):
        if request.user.rol not in ADMIN_ROLES:
            return Response(status=status.HTTP_403_FORBIDDEN)
        materia = Materia.objects.filter(pk=pk).first()
        if not materia:
            return Response(status=status.HTTP_404_NOT_FOUND)

        # Inscripción masiva por CSV (columna email)
        if 'file' in request.FILES:
            return self._importar_csv(request, materia)

        serializer = InscripcionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        estudiante = serializer.validated_data['estudiante']
        inscripcion, created = EstudiantesMateria.objects.get_or_create(
            materia=materia, estudiante=estudiante
        )
        if created:
            registrar(request.user, 'ASIGNAR', 'materia',
                      f'{estudiante.nombre} inscrito en "{materia.nombre}"',
                      entidad_id=materia.id, materia=materia)
        return Response(
            InscripcionSerializer(inscripcion).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def _importar_csv(self, request, materia):
        resultados = {'inscritos': [], 'creados': [], 'errors': []}
        decoded = TextIOWrapper(request.FILES['file'], encoding='utf-8')
        reader = csv.DictReader(decoded)
        for i, row in enumerate(reader, start=2):
            email = (row.get('email') or '').strip()
            nombre = (row.get('nombre') or '').strip()
            # Tolerar columnas invertidas: el email siempre lleva '@'
            if '@' not in email and '@' in nombre:
                email, nombre = nombre, email
            if not email or '@' not in email:
                resultados['errors'].append({'row': i, 'error': 'Email faltante o inválido'})
                continue
            estudiante, user_created = Usuario.objects.get_or_create(
                email=email,
                defaults={'nombre': nombre or email, 'rol': Rol.ESTUDIANTE, 'is_active': True},
            )
            if user_created:
                password = secrets.token_urlsafe(12)
                estudiante.set_password(password)
                estudiante.save(update_fields=['password'])
                try:
                    html = render_to_string('emails/welcome.html', {
                        'nombre': estudiante.nombre,
                        'email': email,
                        'password': password,
                    })
                    send_mail(
                        subject='Bienvenido/a al Sistema de Titulación',
                        message='',
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[email],
                        html_message=html,
                    )
                except Exception:
                    logger.exception('No se pudo enviar email de bienvenida a %s', email)
                resultados['creados'].append(email)
            EstudiantesMateria.objects.get_or_create(materia=materia, estudiante=estudiante)
            resultados['inscritos'].append(email)
        if resultados['inscritos']:
            registrar(request.user, 'IMPORTAR', 'materia',
                      f"{len(resultados['inscritos'])} estudiantes inscritos por CSV en \"{materia.nombre}\"",
                      entidad_id=materia.id, materia=materia)
        return Response(resultados)


class MateriaEstudiantesRemoveView(APIView):
    """Desinscripción masiva de estudiantes de una materia."""

    permission_classes = [IsDirectorOrDTC]

    def post(self, request, pk):
        ids = request.data.get('inscripcion_ids') or []
        if not isinstance(ids, list) or not ids:
            return Response(
                {'detail': 'Se requiere una lista de inscripcion_ids.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        eliminadas, _ = EstudiantesMateria.objects.filter(
            materia_id=pk, pk__in=ids
        ).delete()
        registrar(request.user, 'REMOVER', 'materia',
                  f'{eliminadas} estudiantes removidos de la materia', entidad_id=pk)
        return Response({'eliminadas': eliminadas})


class MateriaImportView(APIView):
    """Importación masiva de materias.
    CSV: nombremateria,grupo,semestre,semestregestion,aniogestion,emaildocente(opcional)"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.rol != Rol.DIRECTOR:
            return Response(
                {'detail': 'Solo el Director puede importar materias.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if 'file' not in request.FILES:
            return Response(
                {'detail': 'Se requiere un archivo CSV.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        resultados = {'creadas': [], 'errors': []}
        decoded = TextIOWrapper(request.FILES['file'], encoding='utf-8')
        reader = csv.DictReader(decoded)
        for i, row in enumerate(reader, start=2):
            nombre = (row.get('nombremateria') or row.get('nombre') or '').strip().upper()
            grupo = (row.get('grupo') or '').strip().upper()
            semestre = (row.get('semestre') or '').strip()
            gestion_sem = (row.get('semestregestion') or 'I').strip().upper()
            gestion_anio = (row.get('aniogestion') or '').strip()
            email_docente = (row.get('emaildocente') or '').strip()

            if not nombre or not grupo or not semestre.isdigit():
                resultados['errors'].append(
                    {'row': i, 'error': 'nombremateria, grupo o semestre inválidos'}
                )
                continue
            if gestion_sem not in ('I', 'II'):
                resultados['errors'].append(
                    {'row': i, 'error': f'semestregestion inválido: {gestion_sem} (use I o II)'}
                )
                continue
            if not gestion_anio.isdigit():
                resultados['errors'].append({'row': i, 'error': 'aniogestion inválido'})
                continue

            docente = None
            if email_docente:
                docente = Usuario.objects.filter(email=email_docente).first()
                if not docente:
                    resultados['errors'].append(
                        {'row': i, 'error': f'Docente no encontrado: {email_docente}'}
                    )
                    continue

            materia, created = Materia.objects.get_or_create(
                nombre=nombre,
                grupo=grupo,
                gestion_semestre=gestion_sem,
                gestion_anio=int(gestion_anio),
                defaults={'semestre': int(semestre), 'docente_a_cargo': docente},
            )
            if created:
                resultados['creadas'].append(f'{nombre} {gestion_sem} - {gestion_anio}')
            else:
                resultados['errors'].append({'row': i, 'error': f'Ya existe: {nombre}'})
        if resultados['creadas']:
            registrar(request.user, 'IMPORTAR', 'materia',
                      f"{len(resultados['creadas'])} materias importadas por CSV")
        return Response(resultados)


class GrupoImportView(APIView):
    """Importación masiva de grupos.
    CSV: nombregrupo,materias,descripcion(opcional) — materias separadas por | o ;"""

    permission_classes = [IsDirectorOrDTC]

    def post(self, request):
        if 'file' not in request.FILES:
            return Response(
                {'detail': 'Se requiere un archivo CSV.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        resultados = {'creados': [], 'errors': []}
        decoded = TextIOWrapper(request.FILES['file'], encoding='utf-8')
        reader = csv.DictReader(decoded)
        for i, row in enumerate(reader, start=2):
            nombre = (row.get('nombregrupo') or row.get('nombre') or '').strip().upper()
            materias_raw = (row.get('materias') or '').strip()
            descripcion = (row.get('descripcion') or '').strip()

            if not nombre:
                resultados['errors'].append({'row': i, 'error': 'nombregrupo faltante'})
                continue

            nombres_materias = [
                m.strip().upper()
                for m in materias_raw.replace(';', '|').split('|')
                if m.strip()
            ]
            materias, faltantes = [], []
            for nombre_materia in nombres_materias:
                materia = Materia.objects.filter(nombre=nombre_materia).first()
                if materia:
                    materias.append(materia)
                else:
                    faltantes.append(nombre_materia)
            if faltantes:
                resultados['errors'].append(
                    {'row': i, 'error': f'Materias no encontradas: {", ".join(faltantes)}'}
                )
                continue

            grupo, created = Grupo.objects.get_or_create(
                nombre=nombre, defaults={'descripcion': descripcion}
            )
            grupo.materias.set(materias)
            if created:
                resultados['creados'].append(nombre)
            else:
                resultados['errors'].append(
                    {'row': i, 'error': f'El grupo ya existía (materias actualizadas): {nombre}'}
                )
        if resultados['creados']:
            registrar(request.user, 'IMPORTAR', 'grupo',
                      f"{len(resultados['creados'])} grupos importados por CSV")
        return Response(resultados)


class GrupoListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        grupos = Grupo.objects.prefetch_related('materias').all()
        return Response(GrupoSerializer(grupos, many=True).data)

    def post(self, request):
        if request.user.rol not in ADMIN_ROLES:
            return Response(status=status.HTTP_403_FORBIDDEN)
        serializer = GrupoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        grupo = serializer.save()
        registrar(request.user, 'CREAR', 'grupo',
                  f'Grupo "{grupo.nombre}" creado', entidad_id=grupo.id)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class GrupoDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _get(self, pk):
        return Grupo.objects.prefetch_related('materias').filter(pk=pk).first()

    def get(self, request, pk):
        grupo = self._get(pk)
        if not grupo:
            return Response(status=status.HTTP_404_NOT_FOUND)
        return Response(GrupoSerializer(grupo).data)

    def patch(self, request, pk):
        if request.user.rol not in ADMIN_ROLES:
            return Response(status=status.HTTP_403_FORBIDDEN)
        grupo = self._get(pk)
        if not grupo:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = GrupoSerializer(grupo, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, pk):
        if request.user.rol not in ADMIN_ROLES:
            return Response(status=status.HTTP_403_FORBIDDEN)
        grupo = self._get(pk)
        if not grupo:
            return Response(status=status.HTTP_404_NOT_FOUND)
        registrar(request.user, 'ELIMINAR', 'grupo',
                  f'Grupo "{grupo.nombre}" eliminado', entidad_id=grupo.id)
        grupo.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class InscripcionDetailView(APIView):
    permission_classes = [IsDirectorOrDTC]

    def delete(self, request, pk, inscripcion_id):
        inscripcion = EstudiantesMateria.objects.filter(
            pk=inscripcion_id, materia_id=pk
        ).first()
        if not inscripcion:
            return Response(status=status.HTTP_404_NOT_FOUND)
        inscripcion.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
