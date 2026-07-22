from django.urls import path

from apps.relationships.views import (
    AsignarTuplaView,
    CuposSugeridosView,
    TutorTribunalDetailView,
    TutorTribunalListCreateView,
)

urlpatterns = [
    path('relationships/', TutorTribunalListCreateView.as_view(), name='relationships'),
    path('relationships/<int:pk>/', TutorTribunalDetailView.as_view(), name='relationship_detail'),
    path('relationships/asignar-tupla/', AsignarTuplaView.as_view(), name='relationship_asignar_tupla'),
    path('relationships/cupos-sugeridos/', CuposSugeridosView.as_view(), name='relationship_cupos_sugeridos'),
]
