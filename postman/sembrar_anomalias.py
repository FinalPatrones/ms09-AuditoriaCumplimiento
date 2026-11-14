"""Siembra una ráfaga de órdenes para la colección de Postman (S6-07, AUD-173).

    python manage.py shell < postman/sembrar_anomalias.py

Diez OrdenCreada del mismo usuario en un minuto pasan por el detector igual que si
llegaran por /soporte: queda una anomalía RAFAGA_ORDENES y una restricción automática.
"""

import uuid
from datetime import UTC, datetime, timedelta

from auditoria.evento import leer_evento
from auditoria.tests.apoyo import cuerpo
from cumplimiento import deteccion

USUARIO = '55555555-5555-4555-8555-555555555555'
INICIO = datetime.now(UTC).replace(microsecond=0)
nuevas = []
for i in range(10):
    nuevas += deteccion.procesar(leer_evento(cuerpo({
        'eventId': str(uuid.uuid4()), 'tipo': 'OrdenCreada', 'version': 1, 'productor': 'ms04',
        'ocurridoEn': (INICIO + timedelta(seconds=6 * i)).isoformat(), 'usuarioId': USUARIO,
        'ordenId': str(uuid.uuid4()), 'ticker': 'AAPL', 'montoEstimado': '230.00',
    })))
print(f'{len(nuevas)} anomalía(s) nueva(s) para {USUARIO}')
