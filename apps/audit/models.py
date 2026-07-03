from django.db import models


class LogActividad(models.Model):
    actor = models.ForeignKey(
        'users.Usuario',
        on_delete=models.SET_NULL,
        null=True,
        related_name='logs_actividad',
    )
    accion = models.CharField(max_length=30)
    entidad = models.CharField(max_length=30)
    entidad_id = models.PositiveIntegerField(null=True, blank=True)
    descripcion = models.CharField(max_length=255)
    # FKs opcionales para el filtrado de visibilidad por rol
    proyecto = models.ForeignKey(
        'projects.ProyectoGrado',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='logs',
    )
    materia = models.ForeignKey(
        'academic.Materia',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='logs',
    )
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'log_actividad'
        ordering = ['-creado_el']
        verbose_name_plural = 'Logs de actividad'

    def __str__(self):
        return f"{self.accion} {self.entidad} — {self.descripcion[:50]}"
