from django.urls import path

from apps.projects.views import (
    DefensaView,
    FormularioEntregaDetailView,
    FormularioListCreateView,
    MatrizAprobarView,
    MatrizCorreccionesExportView,
    MatrizDetailView,
    MatrizRechazarView,
    MatrizSeleccionarView,
    ProyectoGradoActiveView,
    ProyectoGradoDetailView,
    ProyectoGradoListCreateView,
    VersionDetailView,
    VersionListCreateView,
    VersionPdfProxyView,
    VersionReviewView,
)

urlpatterns = [
    path('projects/', ProyectoGradoListCreateView.as_view(), name='projects'),
    path('projects/active/', ProyectoGradoActiveView.as_view(), name='active_project'),
    path('projects/<int:pk>/', ProyectoGradoDetailView.as_view(), name='project_detail'),
    path('projects/<int:pk>/matrices/<int:matriz_id>/', MatrizDetailView.as_view(), name='matriz_detail'),
    path('projects/<int:pk>/matrices/<int:matriz_id>/aprobar/', MatrizAprobarView.as_view(), name='matriz_aprobar'),
    path('projects/<int:pk>/matrices/<int:matriz_id>/rechazar/', MatrizRechazarView.as_view(), name='matriz_rechazar'),
    path('projects/<int:pk>/matrices/<int:matriz_id>/seleccionar/', MatrizSeleccionarView.as_view(), name='matriz_seleccionar'),
    path('projects/<int:pk>/defensa/', DefensaView.as_view(), name='project_defensa'),
    path('projects/<int:pk>/matriz-correcciones/', MatrizCorreccionesExportView.as_view(), name='matriz_correcciones_export'),
    path('projects/<int:pk>/versions/', VersionListCreateView.as_view(), name='project_versions'),
    path('versions/<int:pk>/', VersionDetailView.as_view(), name='version_detail'),
    path('versions/<int:pk>/review/', VersionReviewView.as_view(), name='version_review'),
    path('versions/<int:pk>/pdf/', VersionPdfProxyView.as_view(), name='version_pdf'),
    path('formularios/', FormularioListCreateView.as_view(), name='formularios'),
    path('formularios/entregas/<int:pk>/', FormularioEntregaDetailView.as_view(), name='formulario_entrega_detail'),
]
