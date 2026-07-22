import logging
import secrets
from rest_framework import serializers
from apps.users.models import DocenteCupos, Usuario, Rol
from apps.users.permissions import ADMIN_ROLES
from django.template.loader import render_to_string
from django.core.mail import send_mail
from django.conf import settings

logger = logging.getLogger(__name__)

class UsuarioSerializer(serializers.ModelSerializer):
    roles_efectivos = serializers.SerializerMethodField()
    tutorados_activos = serializers.SerializerMethodField()
    tribunales_activos = serializers.SerializerMethodField()
    cupos_tutor = serializers.SerializerMethodField()
    cupos_tribunal = serializers.SerializerMethodField()
    nivel_tribunal = serializers.SerializerMethodField()
    fortaleza_docente = serializers.SerializerMethodField()

    class Meta:
        model = Usuario
        fields = [
            'id', 'email', 'nombre', 'rol', 'capacidades', 'roles_efectivos',
            'cupos_tutor', 'cupos_tribunal', 'tutorados_activos', 'tribunales_activos',
            'fortaleza_docente', 'nivel_tribunal',
            'is_active', 'is_staff', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'roles_efectivos', 'tutorados_activos', 'tribunales_activos', 'created_at', 'updated_at']

    def get_tutorados_activos(self, obj):
        return obj.estudiantes_tutorados.filter(is_active=True, relacion='TUTOR').count()

    def get_tribunales_activos(self, obj):
        return obj.estudiantes_tutorados.filter(is_active=True, relacion='TRIBUNAL').count()

    def get_cupos_tutor(self, obj):
        cupos = getattr(obj, 'cupos_docente', None)
        return cupos.cupos_tutor if cupos else 0

    def get_cupos_tribunal(self, obj):
        cupos = getattr(obj, 'cupos_docente', None)
        return cupos.cupos_tribunal if cupos else 0

    def get_nivel_tribunal(self, obj):
        cupos = getattr(obj, 'cupos_docente', None)
        fortaleza = cupos.fortaleza_docente if cupos else None
        if fortaleza is None:
            return None
        return 'Tribunal de Proyecto' if fortaleza >= 4 else 'Tribunal Metodológico'

    def get_fortaleza_docente(self, obj):
        """Solo Director/DTC/Comité ven el puntaje crudo; el resto solo ve nivel_tribunal."""
        request = self.context.get('request')
        if not (request and request.user.rol in ADMIN_ROLES):
            return None
        cupos = getattr(obj, 'cupos_docente', None)
        return cupos.fortaleza_docente if cupos else None

    def get_roles_efectivos(self, obj):
        """Rol principal + roles derivados de asignaciones activas."""
        roles = [obj.rol]
        if obj.rol == 'ESTUDIANTE':
            return roles
        relaciones = set(
            obj.estudiantes_tutorados.filter(is_active=True).values_list(
                'relacion', flat=True
            )
        )
        for relacion in ('TUTOR', 'TRIBUNAL'):
            if relacion in relaciones and relacion not in roles:
                roles.append(relacion)
        if obj.materias_impartidas.exists() and 'DOCENTE' not in roles:
            roles.append('DOCENTE')
        return roles

class UsuarioCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8, required=False)
    generated_password = serializers.CharField(read_only=True, default=None)
    email_enviado = serializers.BooleanField(read_only=True, default=False)
    sendEmail = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = Usuario
        fields = ['email', 'nombre', 'rol', 'capacidades', 'password', 'is_active', 'generated_password', 'email_enviado', 'sendEmail']

    def create(self, validated_data):
        send_email = validated_data.pop('sendEmail', False)
        password = validated_data.pop('password', None)
        auto_generate = password is None
        if auto_generate:
            password = secrets.token_urlsafe(16)
        user = Usuario(**validated_data)
        user.set_password(password)
        user.save()

        user.email_enviado = False
        if send_email:
            try:
                html = render_to_string('emails/welcome.html', {
                    'nombre': user.nombre,
                    'email': user.email,
                    'password': password,
                })
                send_mail(
                    subject='Bienvenido/a al Sistema de Titulación',
                    message='',
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    html_message=html,
                )
                user.email_enviado = True
            except Exception:
                logger.exception('No se pudo enviar el email de bienvenida a %s', user.email)

        # La contraseña solo viaja en la respuesta cuando el director debe
        # entregarla manualmente (no llegó por email).
        user.generated_password = password if (auto_generate and not user.email_enviado) else None
        return user


class UsuarioUpdateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8, required=False)
    cupos_tutor = serializers.IntegerField(required=False, min_value=0)
    cupos_tribunal = serializers.IntegerField(required=False, min_value=0)
    fortaleza_docente = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=5,
    )

    class Meta:
        model = Usuario
        fields = [
            'email', 'nombre', 'rol', 'capacidades', 'cupos_tutor', 'cupos_tribunal',
            'fortaleza_docente', 'is_active', 'password',
        ]
        extra_kwargs = {
            'email': {'required': False},
            'nombre': {'required': False},
            'rol': {'required': False},
            'capacidades': {'required': False},
            'is_active': {'required': False},
        }

    def validate(self, attrs):
        if self.instance:
            from apps.relationships.models import TutorTribunal

            for campo, tipo in (('cupos_tutor', 'TUTOR'), ('cupos_tribunal', 'TRIBUNAL')):
                nuevo_cupo = attrs.get(campo)
                if nuevo_cupo is None:
                    continue
                activos = TutorTribunal.objects.filter(
                    docente=self.instance, relacion=tipo, is_active=True
                ).count()
                if nuevo_cupo < activos:
                    raise serializers.ValidationError({
                        campo: f'No se puede bajar de {activos}: ya tiene {activos} '
                               f'{"tutorados" if tipo == "TUTOR" else "tribunales"} asignados.'
                    })
        return attrs

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        if password:
            instance.set_password(password)
        cupos_data = {
            campo: validated_data.pop(campo)
            for campo in ('cupos_tutor', 'cupos_tribunal', 'fortaleza_docente')
            if campo in validated_data
        }
        instance = super().update(instance, validated_data)
        if cupos_data:
            DocenteCupos.objects.update_or_create(docente=instance, defaults=cupos_data)
        return instance


class UsuarioImportSerializer(serializers.Serializer):
    file = serializers.FileField()

    def validate_file(self, value):
        if not value.name.endswith('.csv'):
            raise serializers.ValidationError('Solo se permiten archivos CSV')
        return value

    def process_csv(self, file):
        import csv
        from io import TextIOWrapper

        results = {'created': [], 'errors': []}
        decoded = TextIOWrapper(file, encoding='utf-8')
        reader = csv.DictReader(decoded)

        for i, row in enumerate(reader, start=2):
            try:
                email = row.get('email', '').strip()
                nombre = row.get('nombre', '').strip()
                # CSV de docentes: nombre,email,cupostutor,cupostribunal (rol opcional)
                rol = row.get('rol', '').strip().upper() or Rol.DOCENTE

                def _cupo(key):
                    valor = (row.get(key) or '0').strip()
                    return int(valor) if valor.isdigit() else 0

                fortaleza_raw = (row.get('fortalezadocente') or '').strip()
                fortaleza = None
                if fortaleza_raw:
                    if not fortaleza_raw.isdigit() or not (1 <= int(fortaleza_raw) <= 5):
                        results['errors'].append(
                            {'row': i, 'error': 'FortalezaDocente debe ser un número entre 1 y 5'}
                        )
                        continue
                    fortaleza = int(fortaleza_raw)

                if not email or not nombre:
                    results['errors'].append({'row': i, 'error': 'Campos obligatorios faltantes'})
                    continue

                if rol not in dict(Rol.choices):
                    results['errors'].append({'row': i, 'error': f'Rol invalido: {rol}'})
                    continue

                if Usuario.objects.filter(email=email).exists():
                    results['errors'].append({'row': i, 'error': f'Email ya existe: {email}'})
                    continue

                password = secrets.token_urlsafe(16)
                user = Usuario.objects.create(email=email, nombre=nombre, rol=rol)
                user.set_password(password)
                user.save()

                cupos_tutor_val = _cupo('cupostutor')
                cupos_tribunal_val = _cupo('cupostribunal')
                if cupos_tutor_val or cupos_tribunal_val or fortaleza is not None:
                    DocenteCupos.objects.create(
                        docente=user,
                        cupos_tutor=cupos_tutor_val,
                        cupos_tribunal=cupos_tribunal_val,
                        fortaleza_docente=fortaleza,
                    )

                email_enviado = False
                try:
                    html = render_to_string('emails/welcome.html', {
                        'nombre': nombre,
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
                    email_enviado = True
                except Exception:
                    logger.exception('No se pudo enviar el email de bienvenida a %s', email)

                fila = {
                    'email': email,
                    'nombre': nombre,
                    'rol': rol,
                    'email_enviado': email_enviado,
                }
                if not email_enviado:
                    fila['password'] = password
                results['created'].append(fila)
            except Exception as e:
                results['errors'].append({'row': i, 'error': str(e)})

        return results
