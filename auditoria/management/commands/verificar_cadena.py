"""Verifica la cadena de auditoría desde la consola (prueba de integridad, S5-03).

    python manage.py verificar_cadena

Sale con código 1 si la cadena está rota, para usarlo en scripts.
"""

from django.core.management.base import BaseCommand, CommandError

from ...almacen import AlmacenAuditoria
from ...cadena import verificar


class Command(BaseCommand):
    help = 'Recorre auditoria-* por secuencia y verifica el encadenamiento por hash.'

    def handle(self, *args, **_opciones):
        resultado = verificar(AlmacenAuditoria.desde_settings().recorrer())
        if resultado.integra:
            ultima = resultado.ultima
            self.stdout.write(self.style.SUCCESS(
                f'Cadena íntegra: {resultado.revisados} registros'
                + (f', último hash {ultima.hash}' if ultima else '')
            ))
            return
        ruptura = resultado.ruptura
        raise CommandError(
            f'Cadena rota en la secuencia {ruptura.secuencia} (evento {ruptura.event_id}): {ruptura.motivo}. '
            f'Registros revisados: {resultado.revisados}.'
        )
