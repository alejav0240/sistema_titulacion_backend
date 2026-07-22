from rest_framework import serializers

from apps.relationships.models import TipoRelacion, TutorTribunal
from apps.users.models import Rol, Usuario
from apps.users.permissions import DOCENTE_ROLES


class TutorTribunalSerializer(serializers.ModelSerializer):
    estudiante_nombre = serializers.CharField(source='estudiante.nombre', read_only=True)
    docente_nombre = serializers.CharField(source='docente.nombre', read_only=True)

    class Meta:
        model = TutorTribunal
        fields = [
            'id', 'estudiante', 'estudiante_nombre', 'docente', 'docente_nombre',
            'relacion', 'is_active', 'aval_enviado', 'carta_firmada', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']
        # DRF genera automáticamente un UniqueTogetherValidator sobre
        # (estudiante, docente, relacion) que ignora is_active y bloquea con 400
        # la reactivación de una relación previamente removida. _asignar_relacion
        # ya hace su propio lookup exacto y reactiva/reutiliza la fila existente,
        # así que ese validador es redundante y más estricto que la lógica real.
        validators = []

    def validate(self, attrs):
        estudiante = attrs.get('estudiante')
        docente = attrs.get('docente')
        relacion = attrs.get('relacion')

        if relacion == TipoRelacion.TUPLA_EVALUACION:
            # Tupla de evaluación: ambos extremos son docentes (el campo
            # "estudiante" se reutiliza como el segundo docente de la pareja).
            if estudiante and estudiante.rol not in DOCENTE_ROLES:
                raise serializers.ValidationError(
                    {'estudiante': 'Una tupla de evaluación solo puede armarse entre docentes.'}
                )
            if docente and docente.rol not in DOCENTE_ROLES:
                raise serializers.ValidationError(
                    {'docente': 'Una tupla de evaluación solo puede armarse entre docentes.'}
                )
            return attrs

        if estudiante and estudiante.rol != Rol.ESTUDIANTE:
            raise serializers.ValidationError(
                {'estudiante': 'El usuario seleccionado no es un estudiante.'}
            )
        if docente and docente.rol == Rol.ESTUDIANTE:
            raise serializers.ValidationError(
                {'docente': 'El usuario seleccionado no puede revisar proyectos.'}
            )
        return attrs
