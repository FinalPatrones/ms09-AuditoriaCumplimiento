# Manual técnico — ms09: Auditoría y Cumplimiento

## 1. Descripción general

**ms09** conserva la auditoría de eventos de negocio de **Acciones UD** y gestiona controles de cumplimiento: restricciones operativas, anomalías, casos de fraude y reportes auditables. Integra una cadena de registros en Elasticsearch con datos operativos en PostgreSQL.

Permite consultar eventos y trazas de órdenes, verificar integridad, evaluar reglas parametrizables y registrar acciones de investigación. Publica decisiones para que ms01 cambie el estado de usuario y los demás componentes reciban avisos. La auditoría y la detección se ejecutan sobre los eventos recibidos; no sustituyen los libros transaccionales de trading.

## 2. Tecnologías y arquitectura interna

| Tecnología | Uso |
|---|---|
| Python 3.13 y Django 6.1.2 | Runtime Docker, API, ORM y migraciones |
| Gunicorn | HTTP WSGI, dos workers en imagen |
| Elasticsearch y cliente `>=9.5,<10` | Registro de auditoría e índices mensuales |
| PostgreSQL, psycopg, dj-database-url | Restricciones, actividad, anomalías, casos y outbox |
| Pika | Consumo `/soporte` y publicación `/critico` |
| httpx | Enriquecimiento opcional de identidad desde ms01 |
| hashlib SHA-256 | Encadenamiento y huellas |
| Ruff, Pylint, coverage | Calidad y cobertura |

[requirements.txt](requirements.txt) declara ejecución y [pyproject.toml](pyproject.toml) configura calidad.

| Ruta | Responsabilidad |
|---|---|
| [auditoria/cadena.py](auditoria/cadena.py) | JSON canónico, hash y verificación |
| [auditoria/registro.py](auditoria/registro.py), [auditoria/almacen.py](auditoria/almacen.py) | Escritura y lectura Elasticsearch |
| [auditoria/consumidor.py](auditoria/consumidor.py) | Recepción, confirmación y detección |
| [auditoria/views.py](auditoria/views.py), [auditoria/privacidad.py](auditoria/privacidad.py) | Consulta y sanitización |
| [cumplimiento/reglas.py](cumplimiento/reglas.py), [cumplimiento/deteccion.py](cumplimiento/deteccion.py) | Plugins de anomalía y evaluación |
| [cumplimiento/restricciones.py](cumplimiento/restricciones.py), [cumplimiento/casos.py](cumplimiento/casos.py) | Decisiones y seguimiento |
| [cumplimiento/reportes.py](cumplimiento/reportes.py), [cumplimiento/pdf.py](cumplimiento/pdf.py) | Reportes, huellas y exportación |
| [cumplimiento/models.py](cumplimiento/models.py), [cumplimiento/migrations](cumplimiento/migrations) | Persistencia operativa |
| [config](config), [postman](postman), [pruebas](pruebas) | Configuración e integración |

Los patrones principales son registro append-only, encadenamiento por hash, reglas registradas como plugins y outbox transaccional. El registrador supone **un único escritor** del índice, con prefetch uno; no debe escalarse horizontalmente ese consumidor sin rediseñar la coordinación de la cabeza.

```mermaid
flowchart LR
    Q[RabbitMQ /soporte] --> C[Consumidor único]
    C --> E[(Elasticsearch: cadena)]
    C --> D[Detector de anomalías]
    D --> P[(PostgreSQL cumplimiento)]
    U[API de cumplimiento] --> P
    U --> E
    U --> I[ms01: identidad opcional]
    P --> O[Publicador outbox]
    O --> R[RabbitMQ /critico]
    R --> M[ms01 y consumidores]
```

## 3. Configuración e instalación

| Variable | Predeterminado / uso |
|---|---|
| `DATABASE_URL` | SQLite local; PostgreSQL `bd_cumplimiento` en despliegue |
| `DJANGO_SECRET_KEY` | Suministrar secreto propio estable; no utilizar el valor de desarrollo |
| `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS` | `1`, `localhost,127.0.0.1`; producción con debug `0` |
| `ELASTICSEARCH_URL` | `http://localhost:9200` |
| `ELASTICSEARCH_USER`, `ELASTICSEARCH_PASSWORD` | Credenciales de acceso |
| `ELASTICSEARCH_TIMEOUT_SEGUNDOS` | `10` |
| `AUDITORIA_PREFIJO_INDICE` | `auditoria`; índices `auditoria-AAAA.MM` |
| `MS01_URL`, `MS01_TIMEOUT_SEGUNDOS` | `http://ms01:8080`, `3` |
| `RABBITMQ_URL_SOPORTE`, `RABBITMQ_URL_CRITICO` | URL completas; prioridad sobre partes |
| `RABBITMQ_SCHEME`, `RABBITMQ_HOST`, `RABBITMQ_PORT` | `amqp`, `localhost`, `5672` |
| `RABBITMQ_USER`, `RABBITMQ_PASSWORD`, `RABBITMQ_VHOST` | Usuario `ms09`, contraseña vacía, consumo `soporte` |
| `RABBITMQ_COLA`, `RABBITMQ_PREFETCH` | `ms09.eventos`, `1` |
| `RABBITMQ_EXCHANGE` | `acciones.eventos` |
| `MS09_OUTBOX_LOTE`, `MS09_OUTBOX_INTERVALO` | `100`, `1` segundo |
| `MS09_CEDULA_BUSQUEDA_MAXIMA` | `500`; límite de registros para búsqueda enriquecida |
| `FRAUDE_DIAS_REINCIDENCIA` | `7` |
| `MS09_MIGRAR` | Entrypoint migra solo con `1` |
| `LOG_LEVEL` | `INFO` |

Se requiere Python 3.13, base operativa y Elasticsearch compatible con cliente 9.x. El servicio usa HTTP 8000 y CD comprueba 8109 en el host. El bus requiere vhosts, exchange, cola `ms09.eventos`, binding de captura y DLQ preparados por infraestructura.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
$env:DJANGO_SECRET_KEY = $env:MS09_LOCAL_DJANGO_SECRET
python manage.py migrate
python manage.py runserver 127.0.0.1:8000

# En terminales con la misma base y entorno
python manage.py consumir_eventos
python manage.py publicar_outbox
```

Las migraciones Django preparan cumplimiento; la auditoría utiliza Elasticsearch y sus permisos/índices. Los secretos deben inyectarse por entorno seguro.

```powershell
docker build -t acciones-ud/ms09:local .
docker run -d --name ms09 -p 127.0.0.1:8109:8000 --env-file <archivo-env-seguro> -e MS09_MIGRAR=1 acciones-ud/ms09:local
docker run -d --name ms09-consumidor --env-file <archivo-env-seguro> acciones-ud/ms09:local python manage.py consumir_eventos
docker run -d --name ms09-publicador --env-file <archivo-env-seguro> acciones-ud/ms09:local python manage.py publicar_outbox
```

[Dockerfile](Dockerfile) utiliza Python 3.13 slim y UID 1001. [docker-entrypoint.sh](docker-entrypoint.sh) evita migraciones paralelas al habilitarlas solo en web. Configurar conexiones compartidas accesibles desde la red Docker.

## 4. Funcionamiento y persistencia

### Auditoría encadenada

Por cada evento se valida el sobre, se crea el documento Elasticsearch por identificador y se ejecutan los detectores antes del ack. El registro incluye secuencia, hash anterior y hash calculado:

```text
hash = SHA-256(JSON_canónico(registro sin hash ni hashAnterior) + hashAnterior)
GENESIS = 64 caracteres cero
```

El JSON canónico ordena claves, elimina espacios, usa UTF-8 y rechaza NaN. La cadena es global por secuencia aunque los registros residan en índices mensuales. El orden representa recepción del consumidor, no necesariamente el orden cronológico de producción.

Un duplicado de documento no se vuelve a insertar. Ante error ambiguo de escritura o duplicado, se descarta la cabeza en memoria y se relee desde Elasticsearch. El detector vuelve a ejecutarse durante reentrega y su actividad por `event_id` evita repetir el efecto SQL.

La verificación recorre desde génesis y detecta secuencia faltante/repetida, enlace roto, hash alterado o registro inválido. El encadenamiento detecta modificaciones respecto a la cadena consultada; su valor probatorio depende también de permisos, respaldo y custodia. No se implementa una firma externa independiente de la cabeza.

### Anomalías, restricciones y casos

El detector almacena actividad relevante de creación/ejecución/cancelación de órdenes y depósitos/retiros derivados de `SaldoActualizado`. Evalúa las reglas activas con ventanas relativas al instante del evento:

| Código | Finalidad |
|---|---|
| `RAFAGA_ORDENES` | Frecuencia excesiva de creación |
| `VOLUMEN_ATIPICO` | Volumen ejecutado comparado con comportamiento del usuario |
| `ORDEN_MONTO_ELEVADO` | Importe de orden sobre umbral |
| `CANCELACIONES_MASIVAS` | Patrón elevado de cancelación por usuario |
| `RETIRO_TRAS_DEPOSITO` | Patrón temporal de entrada/salida de fondos |

Los parámetros y activación se guardan sin cambiar código. Una anomalía conserva explicación, métricas, parámetros y ventana; evita repetir la misma regla dentro de la ventana aplicable. Puede abrir restricción automática y caso de fraude por reincidencia. Actividad, hallazgo y outbox se registran en una transacción SQL.

Las restricciones manuales/automáticas duran entre dos y veinticuatro horas y exigen motivo de cinco a trescientos caracteres. Al vencer **no se levantan automáticamente**: requieren la acción explícita. Una confirmación de fraude puede establecer una restricción sin vencimiento, convirtiendo una restricción existente sin abrir un intervalo activo intermedio.

Los casos registran estado, anomalías vinculadas, notas y acciones con actor. La junta consulta; los roles de gestión realizan actuaciones. Los reportes guardan una instantánea, periodo, autor y huella y permiten exportación JSON, CSV y PDF.

| Almacén | Contenido |
|---|---|
| Elasticsearch mensual | Evento auditado, secuencia y hashes |
| `restriccion`, `outbox` | Decisiones y mensajes por publicar |
| `regla_anomalia`, `actividad_operacion`, `anomalia` | Configuración, entrada deduplicada y hallazgos |
| `caso_fraude`, `accion_caso`, vínculos | Investigación y trazabilidad |
| `reporte_auditoria` | Instantánea de reporte y huella |

Elasticsearch y PostgreSQL no participan en una transacción distribuida: si auditoría se guarda y detección falla, el evento se reencola y el registro existente se deduplica antes de reintentar detección.

## 5. Comunicación e integraciones

| Métodos | Ruta | Función |
|---|---|---|
| GET | `/salud` | Estado básico del proceso |
| GET | `/auditoria/eventos` | Consulta filtrada |
| GET | `/auditoria/ordenes/{id}/traza` | Trazabilidad de orden |
| GET | `/auditoria/cadena/verificacion` | Verificar integridad |
| GET | `/auditoria/usuarios/{id}/actividad` | Actividad resumida |
| GET, POST | `/auditoria/reportes` | Consultar o generar reporte |
| GET | `/auditoria/reportes/{id}?formato=json\|csv\|pdf` | Descargar instantánea |
| GET | `/cumplimiento/usuarios/{id}/restriccion` | Estado de restricción |
| POST | `/cumplimiento/usuarios/{id}/restringir` | Aplicar restricción |
| POST | `/cumplimiento/usuarios/{id}/levantar-restriccion` | Levantar explícitamente |
| GET y gestión según vista | `/cumplimiento/alertas`, `/cumplimiento/alertas/{id}` | Hallazgos y revisión |
| GET, POST | `/cumplimiento/casos-fraude` | Listar o abrir caso |
| GET | `/cumplimiento/casos-fraude/{id}` | Detalle |
| POST | `/cumplimiento/casos-fraude/{id}/acciones` | Notas, estado o vinculación |
| GET | `/cumplimiento/usuarios/{id}/fraude` | Resultado de clasificación |
| GET / PUT según recurso | `/admin/reglas-anomalia`, `/admin/reglas-anomalia/{codigo}` | Catálogo y parámetros |

Las alternativas de formato representan valores de consulta. Referencias de detalle en [contratos.md](contratos.md) y vistas/URLs de cada aplicación.

Consume eventos de negocio por `ms09.eventos` en `/soporte`, con binding general configurado externamente; los eventos críticos llegan mediante Shovel. Publica `UsuarioRestringido`, `RestriccionLevantada`, `AnomaliaDetectada` y `CasoFraudeActualizado` desde outbox en `/critico`, exchange `acciones.eventos` y routing key por tipo. El sobre v1 identifica evento, productor e instante.

ms01 proporciona datos de identificación bajo demanda para consultas autorizadas. Es un enriquecimiento opcional; si falla, se mantiene la consulta sin cédula. ms01 aplica las decisiones de estado y revocación; otros consumidores registran y notifican sus efectos.

## 6. Seguridad y tolerancia a fallos

El gateway valida JWT y establece identidad/roles; las vistas confían en esas cabeceras. Auditoría y gestión de restricciones admiten ADMINISTRADOR y OFICIAL_CUMPLIMIENTO según sus decoradores. Las vistas de casos permiten lectura a JUNTA_DIRECTIVA y reservan gestión a los roles correspondientes. No exponer el puerto directo a clientes que puedan fabricar cabeceras.

La consulta sanitiza datos personales y secretos para ambos roles de auditoría; la cédula es el dato personal enriquecido permitido. No confundir sanitización de respuesta con borrado del documento almacenado. Algunas estructuras operativas, como casos, pueden conservar documento y requieren protección de almacenamiento.

Elasticsearch debe utilizar credenciales de mínimo privilegio con creación sin actualización/borrado. Configurar clave Django propia, debug desactivado y hosts explícitos. Las operaciones de negocio sin sesión de navegador tienen exenciones CSRF explícitas y dependen de identidad confiable del gateway; Django Admin mantiene su autenticación estándar.

El ack ocurre después de auditoría y detectores. Datos inválidos y rechazo permanente Elasticsearch van a DLQ; errores transitorios se reencolan. La publicación outbox usa confirmaciones y entrega al menos una vez; mantener deduplicación en consumidores. Nunca ejecutar varios escritores independientes de la cadena.

Las APIs de negocio utilizan JSON `error`/`mensaje` y errores de validación según la vista. Los estados distinguen identidad, permisos, datos inválidos, conflictos y fallos de dependencia. `/salud` devuelve JSON fijo y no comprueba integridad ni conectividad externa.

## 7. Pruebas, operación y mantenimiento

```powershell
python -m compileall -q config auditoria cumplimiento
python -m ruff check .
python -m pylint config auditoria cumplimiento --ignore=tests,migrations
python -m coverage run manage.py test
python -m coverage report
python manage.py verificar_cadena
```

[Makefile](Makefile) agrupa calidad con cobertura mínima del 80 %. Las pruebas con Elasticsearch real se habilitan mediante `ELASTICSEARCH_URL_PRUEBAS`; sin ella se omiten esos casos. Las colecciones [Postman](postman) requieren eventos de prueba sembrados y dependencias preparadas. No ejecutar siembra en la cadena de producción.

Supervisar proceso web, consumidor único, publicador, cola/DLQ, antigüedad de outbox y resultado de verificación. Los logs de consola se controlan con `LOG_LEVEL`; no añadir datos personales a errores de diagnóstico.

| Síntoma | Acción |
|---|---|
| Ruptura de cadena | Preservar índices y evidencias, localizar primera ruptura y contrastar respaldos; no recalcular para ocultarla |
| Eventos duplicados | Confirmar identidad de evento; la creación por ID debe deduplicar |
| Auditoría guardada sin anomalía | Revisar detector SQL y reentrega; no borrar el registro auditado |
| Restricción vencida sigue aplicando | Ejecutar levantamiento autorizado; no hay desbloqueo automático |
| Cédula no aparece | Revisar ms01 y alcance de búsqueda; auditoría continúa sin enriquecimiento |
| Estado de usuario no cambia | Revisar outbox crítico, bindings y consumo ms01 |
| Salud OK sin nuevos registros | Revisar consumidor y Elasticsearch, no solo HTTP |

Respaldar conjuntamente índices, cabeza observable y datos de cumplimiento, preservando secuencias e identidades. Programar verificaciones de integridad y controlar retención para no eliminar eslabones sin una política explícita de evidencia. Mantener un solo escritor y validar restauraciones antes de reanudar consumo. Los cambios de reglas deben conservar parámetros y motivos auditables.

Manual elaborado por inspección del código y configuración; no se ejecutaron instalaciones, migraciones ni pruebas.
