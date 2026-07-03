from django.contrib import admin
from .models import Cronograma, PlantillaActividad, TipoActividad


@admin.register(Cronograma)
class CronogramaAdmin(admin.ModelAdmin):
    list_display = ('descripcion', 'tipo', 'fecha_inicio', 'fecha_fin', 'semestre')
    list_filter = ('tipo', 'semestre', 'fecha_inicio')
    search_fields = ('descripcion',)


admin.site.register(PlantillaActividad)
admin.site.register(TipoActividad)
