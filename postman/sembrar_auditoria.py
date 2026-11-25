"""Siembra eventos conocidos en el Elasticsearch de prueba para la colección de Postman.

    AUDITORIA_PREFIJO_INDICE=postman-ms09 ELASTICSEARCH_URL=http://localhost:9201 \
      python manage.py shell < postman/sembrar_auditoria.py

Es idempotente: los eventos tienen eventId fijo y el registro no duplica.
"""

from auditoria.almacen import AlmacenAuditoria
from auditoria.consumidor import Consumidor
from auditoria.registro import Registrador
from auditoria.tests.apoyo import CanalFalso, Metodo, cuerpo, sobre

ANA = '11111111-1111-4111-8111-111111111111'
ORDEN = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
EVENTOS = [
    sobre('UsuarioRegistrado', 0, '00000000-0000-4000-8000-000000000001', productor='ms01', usuarioId=ANA,
          correo='ana@ejemplo.com', nombre='Ana', telefono='+573000000000', contrasena='Secreta12345',
          identificacion={'tipoDocumento': 'CC', 'numeroDocumento': '1012345678'}),
    sobre('MercadoCerrado', 1, '00000000-0000-4000-8000-000000000002', productor='ms02', mercadoCodigo='NASDAQ'),
    sobre('OrdenCreada', 2, '00000000-0000-4000-8000-000000000003', ordenId=ORDEN, usuarioId=ANA, ticker='AAPL',
          lado='COMPRA', tipoOrden='MARKET', cantidad='5', mercadoCodigo='NASDAQ', encolada=True),
    sobre('OrdenEstadoCambiado', 2, '00000000-0000-4000-8000-000000000004', ordenId=ORDEN, usuarioId=ANA,
          ticker='AAPL', estadoAnterior=None, estadoNuevo='PENDIENTE', actor='USUARIO'),
    sobre('MercadoAbierto', 3, '00000000-0000-4000-8000-000000000005', productor='ms02', mercadoCodigo='NASDAQ'),
    sobre('OrdenEjecutada', 4, '00000000-0000-4000-8000-000000000006', productor='ms05', ordenId=ORDEN,
          usuarioId=ANA, ticker='AAPL', precioEjecucion='229.40', cantidadEjecutada='5'),
]

almacen = AlmacenAuditoria.desde_settings()
almacen.preparar()
consumidor = Consumidor(Registrador(almacen), espera_error=0)
for i, evento in enumerate(EVENTOS):
    consumidor.procesar(CanalFalso(), Metodo(i), None, cuerpo(evento))
almacen.cliente.indices.refresh(index=almacen.patron)
print(f'{len(EVENTOS)} eventos sembrados en {almacen.patron}')
