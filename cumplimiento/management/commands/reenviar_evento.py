"""Vuelve a publicar un evento del outbox con el mismo ``eventId`` (prueba del inbox).

    python manage.py reenviar_evento <eventId>

El publicador lo toma en el siguiente ciclo; ms01 debe registrarlo como REPETIDO y no
cambiar nada.
"""

import uuid

from django.core.management.base import BaseCommand, CommandError

from ...publicador import reenviar


class Command(BaseCommand):
    help = 'Deja pendiente otra vez un evento ya publicado (mismo eventId) para probar el inbox.'

    def add_arguments(self, parser):
        parser.add_argument('event_id')

    def handle(self, *args, **opciones):
        try:
            event_id = uuid.UUID(opciones['event_id'])
        except ValueError as exc:
            raise CommandError('eventId no es un UUID') from exc
        if not reenviar(event_id):
            raise CommandError(f'No hay un evento {event_id} en el outbox')
        self.stdout.write(f'Evento {event_id} pendiente otra vez; el publicador lo envía en el siguiente ciclo.')
