import re

from django.db import models
from apps.users.models import Usuario


class EstadoProyecto(models.TextChoices):
    EN_CURSO = 'EN CURSO'
    EN_REVISION = 'EN REVISION'
    CONCLUIDO = 'CONCLUIDO'


class EstadoAprobacion(models.TextChoices):
    PENDIENTE = 'PENDIENTE'
    APROBADO = 'APROBADO'
    RECHAZADO = 'RECHAZADO'


class EstadoMatriz(models.TextChoices):
    PENDIENTE = 'PENDIENTE'
    APROBADA = 'APROBADA'
    RECHAZADA = 'RECHAZADA'


class DecisionRol(models.TextChoices):
    PENDIENTE = 'PENDIENTE'
    APROBADO = 'APROBADO'
    RECHAZADO = 'RECHAZADO'


class RolRevision(models.TextChoices):
    TUTOR = 'TUTOR'
    TRIBUNAL = 'TRIBUNAL'


class EstadoRevision(models.TextChoices):
    PENDIENTE = 'PENDIENTE'
    APROBADO = 'APROBADO'
    OBSERVADO = 'OBSERVADO'


class EstadoVersion(models.TextChoices):
    APROBADO = 'APROBADO'
    EN_REVISION = 'EN REVISION'
    OBSERVADO = 'OBSERVADO'


class EtapaProyecto(models.TextChoices):
    PROPUESTA = 'PROPUESTA'
    ANTEPROYECTO = 'ANTEPROYECTO'
    DESARROLLO = 'DESARROLLO'
    REVISION = 'REVISION'
    DEFENSA = 'DEFENSA'


ETAPAS_ORDEN = [
    EtapaProyecto.PROPUESTA,
    EtapaProyecto.ANTEPROYECTO,
    EtapaProyecto.DESARROLLO,
    EtapaProyecto.REVISION,
    EtapaProyecto.DEFENSA,
]


class EstadoDefensa(models.TextChoices):
    PROGRAMADA = 'PROGRAMADA'
    REALIZADA = 'REALIZADA'
    CANCELADA = 'CANCELADA'


class ResultadoDefensa(models.TextChoices):
    APROBADO = 'APROBADO'
    APROBADO_CON_OBSERVACIONES = 'APROBADO_CON_OBSERVACIONES'
    REPROBADO = 'REPROBADO'


class TipoDefensa(models.TextChoices):
    # INTERNA: el proyecto continúa (defensa regular/interna, habilitada por F3).
    # PUBLICA: el proyecto concluye tras esta defensa.
    INTERNA = 'INTERNA'
    PUBLICA = 'PUBLICA'


NOTA_MINIMA_APROBACION = 51


DRIVE_ID_PATTERNS = [
    re.compile(r'/d/([-\w]{20,})'),
    re.compile(r'[?&]id=([-\w]{20,})'),
]


def extract_drive_file_id(url):
    for pattern in DRIVE_ID_PATTERNS:
        match = pattern.search(url or '')
        if match:
            return match.group(1)
    return None


def is_direct_pdf_url(url):
    url = (url or '').strip()
    return url.startswith(('http://', 'https://')) and url.lower().endswith('.pdf')


class ProyectoGrado(models.Model):
    # Se completa recién cuando una de las 3 matrices de consistencia es
    # aprobada por el docente y el Comité de Evaluación (ver MatrizConsistencia).
    titulo = models.CharField(max_length=255, blank=True, default='')
    descripcion = models.TextField(blank=True, default='')
    estudiante = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name='proyectos'
    )
    estado = models.CharField(
        max_length=20,
        choices=EstadoProyecto.choices,
        default=EstadoProyecto.EN_REVISION
    )
    etapa = models.CharField(
        max_length=20,
        choices=EtapaProyecto.choices,
        default=EtapaProyecto.PROPUESTA
    )
    estado_aprobacion = models.CharField(
        max_length=20,
        choices=EstadoAprobacion.choices,
        default=EstadoAprobacion.PENDIENTE,
    )
    motivo_rechazo = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'Proyecto de grado'
        verbose_name = 'Proyecto de Grado'
        verbose_name_plural = 'Proyectos de Grado'

    def __str__(self):
        return self.titulo or f"Proyecto {self.pk}"


class MatrizConsistencia(models.Model):
    """Una de las 3 propuestas de Tema/Problemática/Objetivos que el estudiante
    presenta al iniciar el perfil. El proyecto queda con título oficial recién
    cuando una matriz es aprobada tanto por el docente como por el Comité."""

    proyecto = models.ForeignKey(
        ProyectoGrado,
        on_delete=models.CASCADE,
        related_name='matrices',
    )
    orden = models.PositiveSmallIntegerField()
    tema = models.CharField(max_length=255)
    problematica = models.TextField()
    objetivos = models.TextField()
    estado = models.CharField(
        max_length=20,
        choices=EstadoMatriz.choices,
        default=EstadoMatriz.PENDIENTE,
    )
    decision_docente = models.CharField(
        max_length=20, choices=DecisionRol.choices, default=DecisionRol.PENDIENTE,
    )
    motivo_rechazo_docente = models.TextField(blank=True, default='')
    decision_comite = models.CharField(
        max_length=20, choices=DecisionRol.choices, default=DecisionRol.PENDIENTE,
    )
    motivo_rechazo_comite = models.TextField(blank=True, default='')
    # Motivo de rechazo de SISTEMA (no de un rol): se usa únicamente cuando el
    # estudiante elige otra matriz entre varias con doble aprobación (ver
    # MatrizSeleccionarView) y esta queda descartada sin que nadie la rechazara.
    motivo_rechazo = models.TextField(blank=True, default='')
    # Marca cuál matriz es la que efectivamente alimenta al proyecto (título/etapa).
    elegida = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'matrices_consistencia'
        unique_together = ('proyecto', 'orden')
        ordering = ['orden']

    def __str__(self):
        return f"Matriz {self.orden} de {self.proyecto_id}: {self.tema}"

    def recalcular_estado(self):
        """Deriva `estado` a partir de las decisiones de cada rol."""
        if self.decision_docente == DecisionRol.RECHAZADO or self.decision_comite == DecisionRol.RECHAZADO:
            self.estado = EstadoMatriz.RECHAZADA
        elif self.decision_docente == DecisionRol.APROBADO and self.decision_comite == DecisionRol.APROBADO:
            self.estado = EstadoMatriz.APROBADA
        else:
            self.estado = EstadoMatriz.PENDIENTE


class Version(models.Model):
    proyecto = models.ForeignKey(
        ProyectoGrado,
        on_delete=models.CASCADE,
        related_name='versiones'
    )
    numero_version = models.IntegerField()
    url_pdf = models.CharField(max_length=255)
    nombre_archivo = models.CharField(max_length=255, blank=True)
    estado = models.CharField(
        max_length=20,
        choices=EstadoVersion.choices,
        default=EstadoVersion.EN_REVISION
    )
    revisada_por = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='versiones_revisadas',
    )
    revisada_el = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'versiones'
        unique_together = ('proyecto', 'numero_version')
        ordering = ['-numero_version']

    @property
    def drive_file_id(self):
        return extract_drive_file_id(self.url_pdf)

    def __str__(self):
        return f"{self.proyecto.titulo} - Version {self.numero_version}"


class VersionRevision(models.Model):
    version = models.ForeignKey(
        Version,
        on_delete=models.CASCADE,
        related_name='revisiones',
    )
    revisor = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name='revisiones_asignadas',
    )
    rol_revision = models.CharField(max_length=10, choices=RolRevision.choices)
    estado = models.CharField(
        max_length=10,
        choices=EstadoRevision.choices,
        default=EstadoRevision.PENDIENTE,
    )
    actualizado_el = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'version_revision'
        unique_together = ('version', 'revisor')

    def __str__(self):
        return f"{self.revisor.nombre} ({self.rol_revision}) → V{self.version.numero_version}: {self.estado}"


class Defensa(models.Model):
    proyecto = models.OneToOneField(
        ProyectoGrado,
        on_delete=models.CASCADE,
        related_name='defensa',
    )
    fecha_hora = models.DateTimeField()
    lugar = models.CharField(max_length=255, blank=True, default='')
    tipo_defensa = models.CharField(
        max_length=10,
        choices=TipoDefensa.choices,
        default=TipoDefensa.INTERNA,
    )
    estado = models.CharField(
        max_length=20,
        choices=EstadoDefensa.choices,
        default=EstadoDefensa.PROGRAMADA,
    )
    calificacion = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    resultado = models.CharField(
        max_length=30, choices=ResultadoDefensa.choices, blank=True, default=''
    )
    acta_url = models.URLField(blank=True, default='')
    observaciones = models.TextField(blank=True, default='')
    creado_por = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        related_name='defensas_programadas',
    )
    # Evento de Cronograma asociado (visible para docente/estudiante/tutor/
    # tribunales de este proyecto); se actualiza en vez de recrearse al reprogramar.
    evento_cronograma = models.OneToOneField(
        'schedules.Cronograma',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='defensa',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'defensas'
        verbose_name = 'Defensa'
        verbose_name_plural = 'Defensas'

    def __str__(self):
        return f"Defensa de {self.proyecto.titulo} ({self.estado})"


class TipoFormulario(models.TextChoices):
    F1 = 'F1'
    F2 = 'F2'
    F3 = 'F3'
    F4 = 'F4'


class RolEntregaFormulario(models.TextChoices):
    ESTUDIANTE = 'ESTUDIANTE'
    TUTOR = 'TUTOR'
    TRIBUNAL1 = 'TRIBUNAL1'
    TRIBUNAL2 = 'TRIBUNAL2'


class EstadoEntregaFormulario(models.TextChoices):
    PENDIENTE = 'PENDIENTE'
    ENTREGADO = 'ENTREGADO'


class Formulario(models.Model):
    """Checkpoint fijo del sistema (F1-F4). F3 completo habilita la defensa
    interna; F4 completo + defensa aprobada habilita el documento final.
    No se sube ningún archivo: cada participante entrega solo un link (MS
    Forms/Teams)."""

    proyecto = models.ForeignKey(
        ProyectoGrado,
        on_delete=models.CASCADE,
        related_name='formularios',
    )
    tipo = models.CharField(max_length=2, choices=TipoFormulario.choices)
    # Link de la carpeta (OneDrive/Teams) que el docente adjuntó al habilitar
    # este formulario desde la actividad de Cronograma. Se muestra como paso 1
    # del modal de entrega ("sube aquí tu formulario llenado").
    carpeta_url = models.URLField(blank=True, default='')
    creado_por = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        related_name='formularios_creados',
    )
    activo = models.BooleanField(default=True)
    # Actividad de Cronograma que lo creó (si vino de "habilitar por grupo"); al
    # borrarse esa actividad, este formulario queda deshabilitado (activo=False)
    # en vez de quedar huérfano pidiéndose igual.
    actividad_cronograma = models.ForeignKey(
        'schedules.Cronograma',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='formularios_habilitados',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'formularios'
        unique_together = ('proyecto', 'tipo')
        ordering = ['tipo']

    def __str__(self):
        return f"{self.tipo} de {self.proyecto_id}"


class FormularioEntrega(models.Model):
    formulario = models.ForeignKey(
        Formulario,
        on_delete=models.CASCADE,
        related_name='entregas',
    )
    rol = models.CharField(max_length=20, choices=RolEntregaFormulario.choices)
    usuario = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='entregas_formulario',
    )
    link_url = models.URLField(blank=True, default='')
    nombre_archivo = models.CharField(max_length=255, blank=True, default='')
    estado = models.CharField(
        max_length=20,
        choices=EstadoEntregaFormulario.choices,
        default=EstadoEntregaFormulario.PENDIENTE,
    )
    # Solo F3/F4 llevan acta con nota (la llena el docente/tribunal correspondiente).
    nota = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    acta_url = models.URLField(blank=True, default='')
    entregado_el = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'formulario_entregas'
        unique_together = ('formulario', 'rol')
        ordering = ['rol']

    def __str__(self):
        return f"{self.rol} — {self.formulario}"
