# Actividad del usuario investigado y reportes de auditoría (27-nov)

Pantallas UI-OFC-03 (`/cumplimiento/usuarios/:id`) y UI-OFC-05 (`/cumplimiento/reportes`) del FrontEnd. HU-51, HU-52, HU-53, RF-58, CU-35.

## Qué se decidió

- **Fuente de las métricas:** `actividad_operacion` (db01). El detector de anomalías ya guarda ahí cada orden creada, ejecución, cancelación del usuario, depósito y retiro. No se agrega un consumidor nuevo ni se consulta Elasticsearch para contar.
- **Promedio de la plataforma = por usuario con actividad en el mismo periodo.** Comparar contra todos los registrados diluiría la media con cuentas que nunca operan. La respuesta trae `usuariosActivos` para que se vea sobre cuántos se calcula.
- **Órdenes y su último estado** salen de la cadena (db06, `FiltroAuditoria` por usuario y periodo, máximo 500 eventos). Si Elasticsearch no responde, la ficha se entrega igual con `ordenes: null` y `trazaParcial: true`.
- **Órdenes detenidas:** ms04 rechaza las órdenes mientras el usuario está restringido (no las retiene). Por eso la ficha muestra las órdenes **sin terminar** (último estado no final) y no ofrece "reanudar o cancelar" al levantar. Si ms04 llega a retener órdenes, ahí se agrega.
- **Reportes guardados** (`reporte_auditoria`, migración 0004): el contenido se calcula una vez y se guarda con la huella SHA-256. Descargarlo otra vez entrega lo mismo. El historial dice quién lo generó (id y roles) y cuándo. No se publica un evento: ninguno de `/critico` lo espera y, con `mandatory`, un tipo sin binding bloquearía el outbox.
- **PDF sin dependencias** (`cumplimiento/pdf.py`): PDF 1.4 de texto (Helvetica, WinAnsi), páginas A4 y numeración. Evita agregar una librería con hashes al lock solo para texto en columnas. El CSV sigue el formato de ms10 (UTF-8 con BOM y `;`).
- Las rutas van en `auditoria/urls.py` (bajo `/auditoria/`, que inf01 ya publica), aunque el código está en `cumplimiento/`, que es la app con base de datos.

## Corrección durante el desarrollo

`pdf._partir` entraba en un bucle infinito con una palabra más larga que la línea: el corte encontraba el espacio de la sangría y nunca avanzaba. Ahora el espacio debe estar después de la sangría y, si no hay, se corta la palabra. Lo cubre `PdfTests.test_parte_lineas_largas_y_pagina`.

## Cómo se verificó

- `make calidad`: compileall, Ruff y Pylint 10/10; 216 pruebas (13 nuevas en `cumplimiento/tests/test_reportes.py`) y cobertura total del 99 % (`actividad.py`, `pdf.py` y `vistas_reportes.py` al 100 %; `reportes.py` al 99 %).
- ms09 en local (SQLite, `postman/sembrar_anomalias.py`), newman, carpeta "Ficha del usuario y reportes de auditoría": 9/9 aserciones.
- El PDF generado abre en `pdfinfo` y `pdftotext` con título, acentos y contenido.
