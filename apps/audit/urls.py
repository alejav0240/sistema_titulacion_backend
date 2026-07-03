from django.urls import path

from apps.audit.views import LogActividadView

urlpatterns = [
    path('logs/', LogActividadView.as_view(), name='logs'),
]
