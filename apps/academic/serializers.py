from rest_framework import serializers

from apps.academic.models import EstudiantesMateria, Grupo, Materia
from apps.users.models import Rol, Usuario


class MateriaSerializer(serializers.ModelSerializer):
    docente_nombre = serializers.CharField(
        source='docente_a_cargo.nombre', read_only=True, default=None
    )
    num_estudiantes = serializers.IntegerField(read_only=True, default=0)
    progreso = serializers.SerializerMethodField()
    codigo = serializers.SerializerMethodField()

    nombre_completo = serializers.CharField(read_only=True)

    class Meta:
        model = Materia
        fields = [
            'id', 'codigo', 'nombre', 'nombre_completo', 'semestre', 'grupo',
            'gestion_semestre', 'gestion_anio', 'docente_a_cargo',
            'docente_nombre', 'num_estudiantes', 'progreso',
        ]
        read_only_fields = ['id']

    def get_codigo(self, obj):
        return f"INF-{400 + obj.id}"

    def get_progreso(self, obj):
        """% de versiones aprobadas entre los proyectos de los inscritos."""
        total = getattr(obj, '_total_versiones', None)
        aprobadas = getattr(obj, '_versiones_aprobadas', None)
        if total is None or not total:
            return 0
        return round(100 * aprobadas / total)


class GrupoSerializer(serializers.ModelSerializer):
    materias = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Materia.objects.all(), required=False
    )
    materias_nombres = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Grupo
        fields = ['id', 'nombre', 'descripcion', 'materias', 'materias_nombres']

    def get_materias_nombres(self, obj):
        return [{'id': m.id, 'nombre': m.nombre} for m in obj.materias.all()]

    def create(self, validated_data):
        materias = validated_data.pop('materias', [])
        grupo = Grupo.objects.create(**validated_data)
        grupo.materias.set(materias)
        return grupo

    def update(self, instance, validated_data):
        materias = validated_data.pop('materias', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if materias is not None:
            instance.materias.set(materias)
        return instance


class InscripcionSerializer(serializers.ModelSerializer):
    estudiante_nombre = serializers.CharField(source='estudiante.nombre', read_only=True)
    estudiante_email = serializers.CharField(source='estudiante.email', read_only=True)
    proyecto = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = EstudiantesMateria
        fields = ['id', 'materia', 'estudiante', 'estudiante_nombre', 'estudiante_email', 'proyecto']
        read_only_fields = ['id', 'materia']

    def get_proyecto(self, obj):
        """Proyecto más reciente no concluido del estudiante (para vistas de docente)."""
        proyectos = getattr(obj.estudiante, '_proyectos_prefetch', None)
        if proyectos is None:
            return None
        p = proyectos[0] if proyectos else None
        if not p:
            return None
        from apps.projects.serializers import FormularioSerializer, MatrizConsistenciaSerializer
        return {
            'id': p.id,
            'titulo': p.titulo,
            'etapa': p.etapa,
            'estado_aprobacion': p.estado_aprobacion,
            'motivo_rechazo': p.motivo_rechazo,
            'matrices': MatrizConsistenciaSerializer(p.matrices.all(), many=True).data,
            'formularios': FormularioSerializer(p.formularios.all(), many=True).data,
        }

    def validate_estudiante(self, value):
        if value.rol != Rol.ESTUDIANTE:
            raise serializers.ValidationError('El usuario no es un estudiante.')
        return value
