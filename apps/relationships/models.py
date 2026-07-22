from django.db import models
from apps.users.models import Usuario


class TipoRelacion(models.TextChoices):
    TUTOR = 'TUTOR'
    TRIBUNAL = 'TRIBUNAL'
    # Pareja de docentes (uno metodológico, uno de proyecto) para asignar juntos
    # como tribunal. Ambos extremos (estudiante/docente) son docentes en este caso.
    TUPLA_EVALUACION = 'TUPLA_EVALUACION'


class TutorTribunal(models.Model):
    estudiante = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name='tutores_asignados'
    )
    docente = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name='estudiantes_tutorados'
    )
    relacion = models.CharField(
        max_length=20,
        choices=TipoRelacion.choices
    )

    is_active = models.BooleanField(default=True)

    # Trámites internos de designación (ver checkboxes en /proyectos/{id}); no
    # se guarda ningún documento, solo el estado del trámite.
    aval_enviado = models.BooleanField(default=False)
    carta_firmada = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tutor_tribunales'
        unique_together = ('estudiante', 'docente', 'relacion')

    def __str__(self):
        return f"{self.docente.nombre} es {self.relacion} de {self.estudiante.nombre}"