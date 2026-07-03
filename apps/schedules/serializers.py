from rest_framework import serializers

from apps.academic.models import Grupo
from apps.schedules.models import Cronograma, PUBLICOS, PlantillaActividad, TipoActividad


class PlantillaActividadSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlantillaActividad
        fields = ['id', 'nombre']


class TipoActividadSerializer(serializers.ModelSerializer):
    class Meta:
        model = TipoActividad
        fields = ['id', 'nombre']


class CronogramaSerializer(serializers.ModelSerializer):
    creado_por_id = serializers.IntegerField(source='creado_por.id', read_only=True, default=None)
    grupos = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Grupo.objects.all(), required=False
    )
    grupos_nombres = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Cronograma
        fields = [
            'id', 'publicos', 'tipo', 'fecha_inicio', 'fecha_fin',
            'descripcion', 'semestre', 'grupos', 'grupos_nombres',
            'creado_por_id', 'created_at',
        ]
        read_only_fields = ['id', 'created_at', 'creado_por_id']

    def get_grupos_nombres(self, obj):
        return [g.nombre for g in obj.grupos.all()]

    def validate_publicos(self, value):
        invalidos = [p for p in value if p not in PUBLICOS]
        if invalidos:
            raise serializers.ValidationError(
                f'Públicos inválidos: {", ".join(invalidos)}. Válidos: {", ".join(PUBLICOS)}.'
            )
        return value

    def validate_tipo(self, value):
        nombre = value.strip().upper()
        if not nombre:
            raise serializers.ValidationError('El tipo es obligatorio.')
        # get_or_create para alimentar el combobox y evitar duplicados
        TipoActividad.objects.get_or_create(nombre=nombre)
        return nombre

    def validate(self, attrs):
        inicio = attrs.get('fecha_inicio') or getattr(self.instance, 'fecha_inicio', None)
        fin = attrs.get('fecha_fin') or getattr(self.instance, 'fecha_fin', None)
        if inicio and fin and fin < inicio:
            raise serializers.ValidationError(
                {'fecha_fin': 'La fecha fin no puede ser anterior al inicio.'}
            )
        return attrs

    def create(self, validated_data):
        grupos = validated_data.pop('grupos', [])
        evento = Cronograma.objects.create(**validated_data)
        evento.grupos.set(grupos)
        # La descripción alimenta el combobox de plantillas
        PlantillaActividad.objects.get_or_create(nombre=evento.descripcion)
        return evento

    def update(self, instance, validated_data):
        grupos = validated_data.pop('grupos', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if grupos is not None:
            instance.grupos.set(grupos)
        PlantillaActividad.objects.get_or_create(nombre=instance.descripcion)
        return instance
