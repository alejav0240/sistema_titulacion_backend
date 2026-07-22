from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.notifications.models import CategoriaNotificacion, Prioridad
from apps.notifications.services import notify_many
from apps.schedules.models import Cronograma
from apps.schedules.views import ROL_A_PUBLICO, grupos_de
from apps.users.models import Usuario

# Se alerta a estos días de la fecha fin; correr el comando 1x/día (vía cron
# del sistema operativo, no hay scheduler en el proyecto) evita duplicados,
# ya que cada umbral solo calza un día del año por evento.
UMBRALES_DIAS = (3, 1, 0)


class Command(BaseCommand):
    help = (
        'Envía recordatorios de cronograma (tiempos de corrección, presentaciones, '
        'defensas) a quienes correspondan según públicos/grupos del evento. '
        'Pensado para ejecutarse una vez al día vía cron externo.'
    )

    def handle(self, *args, **options):
        hoy = timezone.localdate()
        eventos = Cronograma.objects.filter(
            fecha_fin__gte=hoy, fecha_fin__lte=hoy + timedelta(days=max(UMBRALES_DIAS)),
        ).prefetch_related('grupos')

        total = 0
        for evento in eventos:
            dias_restantes = (evento.fecha_fin - hoy).days
            if dias_restantes not in UMBRALES_DIAS:
                continue
            destinatarios = self._destinatarios(evento)
            if not destinatarios:
                continue
            mensaje = (
                f'"{evento.descripcion}" vence hoy.' if dias_restantes == 0
                else f'"{evento.descripcion}" vence en {dias_restantes} día(s) '
                     f'({evento.fecha_fin}).'
            )
            notify_many(
                destinatarios, mensaje,
                titulo='Recordatorio de cronograma',
                categoria=CategoriaNotificacion.RECORDATORIO,
                prioridad=Prioridad.ALTA if dias_restantes <= 1 else Prioridad.MEDIA,
                link='/cronograma',
            )
            total += len(destinatarios)

        self.stdout.write(self.style.SUCCESS(f'{total} recordatorios enviados.'))

    def _destinatarios(self, evento):
        grupos_evento = set(evento.grupos.values_list('id', flat=True))
        destinatarios = []
        for user in Usuario.objects.filter(is_active=True):
            publico = ROL_A_PUBLICO.get(user.rol)
            if evento.publicos and publico not in evento.publicos:
                continue
            if grupos_evento and not (grupos_de(user) & grupos_evento):
                continue
            destinatarios.append(user)
        return destinatarios
