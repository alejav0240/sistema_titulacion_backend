from datetime import timedelta

from rest_framework import serializers

from apps.academic.models import Grupo
from apps.schedules.models import Cronograma, PUBLICOS, PlantillaActividad, TipoActividad
from apps.users.models import Usuario


class PlantillaActividadSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlantillaActividad
        fields = ['id', 'nombre']


class TipoActividadSerializer(serializers.ModelSerializer):
    class Meta:
        model = TipoActividad
        fields = ['id', 'nombre']


DESCRIPCION_A_TIPO_FORMULARIO = {
    'SUBIDA DE FORMULARIO 1': 'F1',
    'SUBIDA DE FORMULARIO 2': 'F2',
    'SUBIDA DE FORMULARIO 3': 'F3',
    'SUBIDA DE FORMULARIO 4': 'F4',
}


class CronogramaSerializer(serializers.ModelSerializer):
    creado_por_id = serializers.IntegerField(source='creado_por.id', read_only=True, default=None)
    grupos = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Grupo.objects.all(), required=False
    )
    grupos_nombres = serializers.SerializerMethodField(read_only=True)
    usuarios = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Usuario.objects.all(), required=False
    )

    class Meta:
        model = Cronograma
        fields = [
            'id', 'publicos', 'tipo', 'carpeta_url', 'fecha_inicio', 'fecha_fin',
            'dias_duracion', 'descripcion', 'semestre', 'grupos', 'grupos_nombres',
            'usuarios', 'creado_por_id', 'created_at',
        ]
        read_only_fields = ['id', 'created_at', 'creado_por_id']
        extra_kwargs = {'fecha_fin': {'required': False}}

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
        # El frontend manda el campo del modo elegido (fecha_fin o
        # dias_duracion) y explícitamente null en el otro, así queda claro
        # cuál modo está activo tanto al crear como al editar.
        dias = attrs.get('dias_duracion')
        if dias is not None:
            if not inicio:
                raise serializers.ValidationError(
                    {'dias_duracion': 'Falta la fecha de inicio para calcular la fecha fin.'}
                )
            attrs['fecha_fin'] = inicio + timedelta(days=dias)

        fin = attrs.get('fecha_fin') or getattr(self.instance, 'fecha_fin', None)
        if not fin:
            raise serializers.ValidationError(
                {'fecha_fin': 'Debes indicar la fecha fin o los días de duración.'}
            )
        if inicio and fin < inicio:
            raise serializers.ValidationError(
                {'fecha_fin': 'La fecha fin no puede ser anterior al inicio.'}
            )
        return attrs

    def create(self, validated_data):
        grupos = validated_data.pop('grupos', [])
        usuarios = validated_data.pop('usuarios', [])
        evento = Cronograma.objects.create(**validated_data)
        evento.grupos.set(grupos)
        evento.usuarios.set(usuarios)
        # La descripción alimenta el combobox de plantillas
        PlantillaActividad.objects.get_or_create(nombre=evento.descripcion)

        tipo_formulario = DESCRIPCION_A_TIPO_FORMULARIO.get(evento.descripcion)
        if evento.tipo == 'FORMULARIO' and tipo_formulario:
            from apps.projects.services import habilitar_formulario_para_grupos
            habilitar_formulario_para_grupos(
                tipo_formulario, list(evento.grupos.all()), evento.creado_por,
                carpeta_url=evento.carpeta_url, actividad_cronograma=evento,
                publicos=evento.publicos,
            )

        return evento

    def update(self, instance, validated_data):
        grupos = validated_data.pop('grupos', None)
        usuarios = validated_data.pop('usuarios', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if grupos is not None:
            instance.grupos.set(grupos)
        if usuarios is not None:
            instance.usuarios.set(usuarios)
        PlantillaActividad.objects.get_or_create(nombre=instance.descripcion)
        return instance
