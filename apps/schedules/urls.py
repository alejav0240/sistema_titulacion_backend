from django.urls import path

from apps.schedules.views import (
    CronogramaDetailView,
    CronogramaImportView,
    CronogramaListCreateView,
    PlantillaActividadView,
    TipoActividadView,
)

urlpatterns = [
    path('schedules/', CronogramaListCreateView.as_view(), name='schedules'),
    path('schedules/plantillas/', PlantillaActividadView.as_view(), name='plantillas_actividad'),
    path('schedules/tipos/', TipoActividadView.as_view(), name='tipos_actividad'),
    path('schedules/import/', CronogramaImportView.as_view(), name='schedules_import'),
    path('schedules/<int:pk>/', CronogramaDetailView.as_view(), name='schedule_detail'),
]
