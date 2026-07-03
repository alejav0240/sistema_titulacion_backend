from django.urls import path

from apps.academic.views import (
    GrupoDetailView,
    GrupoImportView,
    GrupoListCreateView,
    InscripcionDetailView,
    MateriaDetailView,
    MateriaEstudiantesRemoveView,
    MateriaEstudiantesView,
    MateriaImportView,
    MateriaListCreateView,
)

urlpatterns = [
    path('materias/', MateriaListCreateView.as_view(), name='materias'),
    path('materias/import/', MateriaImportView.as_view(), name='materias_import'),
    path('materias/<int:pk>/', MateriaDetailView.as_view(), name='materia_detail'),
    path('materias/<int:pk>/estudiantes/', MateriaEstudiantesView.as_view(), name='materia_estudiantes'),
    path(
        'materias/<int:pk>/estudiantes/remove/',
        MateriaEstudiantesRemoveView.as_view(),
        name='materia_estudiantes_remove',
    ),
    path(
        'materias/<int:pk>/estudiantes/<int:inscripcion_id>/',
        InscripcionDetailView.as_view(),
        name='materia_inscripcion',
    ),
    path('grupos/', GrupoListCreateView.as_view(), name='grupos'),
    path('grupos/import/', GrupoImportView.as_view(), name='grupos_import'),
    path('grupos/<int:pk>/', GrupoDetailView.as_view(), name='grupo_detail'),
]
