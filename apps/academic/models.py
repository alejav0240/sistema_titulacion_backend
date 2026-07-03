from django.db import models
from apps.users.models import Usuario


class GestionSemestre(models.TextChoices):
    I = 'I'
    II = 'II'


class Materia(models.Model):
    nombre = models.CharField(max_length=255)
    semestre = models.IntegerField()
    docente_a_cargo = models.ForeignKey(
        Usuario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='materias_impartidas'
    )
    grupo = models.CharField(max_length=255)
    gestion_semestre = models.CharField(
        max_length=2, choices=GestionSemestre.choices, default=GestionSemestre.I
    )
    gestion_anio = models.PositiveIntegerField(default=2026)

    class Meta:
        db_table = 'materia'
        verbose_name_plural = 'Materias'

    @property
    def nombre_completo(self):
        return f"{self.nombre} {self.gestion_semestre} - {self.gestion_anio}"

    def save(self, *args, **kwargs):
        self.nombre = self.nombre.strip().upper()
        self.grupo = self.grupo.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nombre} - {self.grupo}"


class Grupo(models.Model):
    nombre = models.CharField(max_length=100)
    descripcion = models.TextField(blank=True)
    materias = models.ManyToManyField(Materia, blank=True, related_name='grupos')

    class Meta:
        db_table = 'grupo'
        verbose_name_plural = 'Grupos'

    def save(self, *args, **kwargs):
        self.nombre = self.nombre.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.nombre


class EstudiantesMateria(models.Model):
    materia = models.ForeignKey(
        Materia,
        on_delete=models.CASCADE,
        related_name='estudiantes'
    )
    estudiante = models.ForeignKey(
        Usuario,
        on_delete=models.CASCADE,
        related_name='materias_inscritas'
    )

    class Meta:
        db_table = 'estudiantes_materia'
        unique_together = ('materia', 'estudiante')

    def __str__(self):
        return f"{self.estudiante.nombre} en {self.materia.nombre}"