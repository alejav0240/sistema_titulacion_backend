from django.db import models

# Públicos válidos para un evento; lista vacía = todos los públicos
PUBLICOS = ['ESTUDIANTES', 'DOCENTES', 'TUTORES', 'TRIBUNALES']


class PlantillaActividad(models.Model):
    nombre = models.CharField(max_length=255, unique=True)

    class Meta:
        db_table = 'plantilla_actividad'
        ordering = ['nombre']

    def save(self, *args, **kwargs):
        self.nombre = self.nombre.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nombre


class TipoActividad(models.Model):
    nombre = models.CharField(max_length=100, unique=True)

    class Meta:
        db_table = 'tipo_actividad'
        ordering = ['nombre']

    def save(self, *args, **kwargs):
        self.nombre = self.nombre.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nombre


class Cronograma(models.Model):
    # Lista de públicos objetivo (subset de PUBLICOS); vacía = todos
    publicos = models.JSONField(default=list, blank=True)
    tipo = models.CharField(max_length=100)
    # Solo aplica cuando tipo == 'FORMULARIO': link a la carpeta (OneDrive/Teams)
    # donde el docente centraliza la documentación de esa actividad.
    carpeta_url = models.URLField(blank=True, default='')
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField()
    # Si se definió por días de duración (en vez de fecha fin explícita), se
    # guarda acá para poder mostrar el modo original al editar el evento.
    dias_duracion = models.PositiveIntegerField(null=True, blank=True)
    descripcion = models.CharField(max_length=255)
    semestre = models.IntegerField()
    creado_por = models.ForeignKey(
        'users.Usuario',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='eventos_cronograma',
    )
    # Grupos objetivo; sin grupos = evento para todos los grupos
    grupos = models.ManyToManyField(
        'academic.Grupo',
        blank=True,
        related_name='eventos_cronograma',
    )
    # Usuarios puntuales objetivo (ej. las personas exactas de un proyecto en una
    # defensa); si tiene valores, prevalece sobre publicos/grupos para ese evento.
    usuarios = models.ManyToManyField(
        'users.Usuario',
        blank=True,
        related_name='eventos_cronograma_directos',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'cronograma'
        ordering = ['fecha_inicio']

    def save(self, *args, **kwargs):
        self.tipo = self.tipo.strip().upper()
        self.descripcion = self.descripcion.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.descripcion} ({self.fecha_inicio} - {self.fecha_fin})"
