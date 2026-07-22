from django.db.models import Q
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.models import LogActividad
from apps.users.models import Rol
from apps.users.permissions import ADMIN_ROLES, IsAuthenticated


def logs_para(user):
    qs = LogActividad.objects.select_related('actor', 'proyecto', 'materia')
    if user.rol in ADMIN_ROLES:
        return qs
    if user.rol == Rol.ESTUDIANTE:
        return qs.filter(Q(proyecto__estudiante=user) | Q(actor=user)).distinct()
    # Docentes/tutores/tribunales: logs de sus proyectos asignados,
    # sus materias a cargo, o acciones propias
    return qs.filter(
        Q(
            proyecto__estudiante__tutores_asignados__docente=user,
            proyecto__estudiante__tutores_asignados__is_active=True,
        )
        | Q(materia__docente_a_cargo=user)
        | Q(proyecto__estudiante__materias_inscritas__materia__docente_a_cargo=user)
        | Q(actor=user)
    ).distinct()


class LogActividadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = logs_para(request.user)
        entidad = request.query_params.get('entidad')
        if entidad:
            qs = qs.filter(entidad=entidad)
        proyecto = request.query_params.get('proyecto')
        if proyecto:
            qs = qs.filter(proyecto_id=proyecto)
        try:
            limit = min(int(request.query_params.get('limit', 20)), 100)
        except ValueError:
            limit = 20
        data = [
            {
                'id': log.id,
                'actor': log.actor.nombre if log.actor else 'Sistema',
                'accion': log.accion,
                'entidad': log.entidad,
                'descripcion': log.descripcion,
                'creado_el': log.creado_el,
            }
            for log in qs[:limit]
        ]
        return Response(data)
