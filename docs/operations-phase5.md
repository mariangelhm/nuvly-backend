# Fase 5: validación operativa

Actualización: 2026-11-25. **En curso; no certificada ni cerrada.** La configuración local declara development y usa nuvly_dev. La API remota de Render responde y declara production; no se identificó un staging confirmado. Los ensayos de escritura se ejecutaron únicamente en tres bases nuevas con prefijo nuvly_validation_, con datos sintéticos.

## Avance verificado el 25 de noviembre

- Mongo real: TLS verificado; el índice compuesto de paginación ya existe en la base configurada. No se ejecutó la migración contra datos de la aplicación.
- Base nueva `nuvly_validation_20261125_security01`: 300 fixtures, paginación y proyección correctas, índice compuesto en el plan ganador, ocho escrituras CAS con un guardado y siete conflictos, lectura posterior correcta. [Reporte](qa/phase5-mongo-20261125.json).
- Bases nuevas `nuvly_validation_20261125_recovery01` y `nuvly_validation_20261125_restore01`: migración repetible de índices legacy sintéticos, creación/publicación/edición de una web por los servicios reales, aislamiento del propietario, rechazo de escritura desactualizada y restauración de una versión anterior. [Reporte](qa/phase5-recovery-20261125.json).
- Se confirmó una escritura real y luego se inyectó pérdida de su respuesta mediante AutoReconnect. La relectura del proyecto y su snapshot público fueron coherentes. Es una inyección de fallo, no una partición de red real.
- Exportación BSON y restauración de las fixtures en otra base nueva: hashes de todos los documentos e índices coincidentes y lectura pública restaurada correcta. Exportación más restauración: 6.645 segundos en este conjunto pequeño y sin escrituras concurrentes. Los BSON y su manifiesto quedan en `.test-temp/recovery-20261125-01`; las bases sintéticas se conservan. Esto no mide RPO/RTO de producción ni sustituye backups consistentes, automatizados y externos.
- API de Render: health 200/ready por HTTPS, acceso anónimo a `/api/auth/me` rechazado con 401 y preflight de origen no confiable rechazado con 400. Tras un timeout inicial respondió al reintento. **Faltan X-Content-Type-Options y Referrer-Policy en las respuestas revisadas, y Cache-Control: no-store en `/api/auth/me`.** El endpoint `/api/payments/providers` devuelve 422, mientras el código local define una respuesta pública sin parámetros. Es evidencia de divergencia observable; falta identificar el artefacto desplegado y comprobar el proxy. [Reporte](qa/phase5-remote-20261125.json).
- Backend: 475 pruebas offline aprobadas; Ruff, formato y mypy aprobados. Frontend: lint, formato, tipos, pruebas unitarias y 103 regresiones aprobadas; build de producción aprobado. El primer build encontró una restricción de lectura del sandbox; su repetición autorizada fuera del sandbox terminó correctamente.

Repetición desde el backend, con nombres y directorio de artefactos nuevos:

```powershell
.\.venv\Scripts\python.exe scripts/validate_recovery.py --source nuvly_validation_20261125_recovery02 --target nuvly_validation_20261125_restore02 --artifacts .test-temp/recovery-20261125-02 --output docs/qa/phase5-recovery-next.json
```

El ejecutor rechaza producción, pagos reales, destinos iguales o bases existentes. No borra bases ni fixtures. La condición pagada del proyecto es sintética: no se contactó al banco ni se envió correo. Las ocho pruebas nuevas cubren el rechazo de destinos inseguros antes de cualquier escritura.

**Bloqueo operativo actual:** Render y MongoDB Atlas están disponibles como plugins pero no instalados/conectados. No hay staging ni cuentas de prueba confirmados. El host de acceso a pestañas del navegador no está disponible; la revisión automática rechazó leer la única ventana de Chrome por contener una página ajena a esta tarea. Se requiere conectar el hosting o proporcionar una pestaña de Render dedicada para revisar despliegue, proxy, volúmenes, logs y backups. Siguen pendientes las cookies en navegador con dominios finales, el formulario de Webpay UAT y su conciliación, el reinicio/reemplazo de la instancia, la recuperación de Mongo/assets del entorno y un timeout real de red. No se modificaron cuentas, pagos, proyectos ni despliegues de la aplicación.

## Evidencia previa del 24 de noviembre

### Aviso Upload2Shell recibido el 25 de noviembre

Render notificó CVE-2026-125396: procesamiento de archivos maliciosos mediante Ghostscript. Su aviso indica que el runtime nativo incorpora el parche y exige un despliegue exitoso posterior al 20 de noviembre de 2026, 20:00 UTC (17:00 de Santiago). No se ha comprobado el historial de despliegues del servicio ni su versión de Ghostscript. Docker o una copia incluida por la aplicación requieren actualizar su propia instalación antes del despliegue. Fuente: [aviso de Render](https://render.com/docs/advisory-upload2shell).

La revisión local no encontró invocaciones de Ghostscript/ImageMagick en app/scripts ni un Dockerfile o render.yaml en la raíz del backend. Las imágenes se procesan con Pillow y los PDFs se generan con ReportLab. Esto no prueba qué herramientas incluye el sistema remoto. La aplicación ya rechaza tipos de subida distintos de PNG/JPEG/WebP; se añadió `formats=[expected]` a ambas aperturas de Pillow para impedir que un archivo con MIME falso alcance otros decodificadores. Las pruebas usan EPS benigno y comprueban que no se llama al decodificador EPS ni a Ghostscript, además de aceptar imágenes válidas de los tres tipos. Calidad y 481 pruebas offline aprobadas. Cambio local pendiente de despliegue; no sustituye actualizar Ghostscript en el host. La prueba no ejecuta el exploit ni acredita ausencia de incidentes previos.

## Evidencia obtenida

| Comprobación | Resultado observado |
| --- | --- |
| Mongo real, configuración local | Conexión y ping con TLS, certificados y hostname verificados: aprobado. |
| Auditoría de contratos de datos | 89 documentos revisados, 0 problemas detectados por las reglas del auditor. |
| Índice de paginación customer_websites | No se encontró el 24; el preflight del 25 confirma que ya existe. No se creó ni modificó desde esta revisión. |
| API y frontend configurados localmente | No respondieron; los intentos terminaron con ConnectionError. |
| Identidad de staging | Pendiente de confirmar; APP_ENV=development. |
| HTTPS y cookies de staging | Las URLs configuradas son HTTP local; no validan el comportamiento Secure/SameSite de un despliegue HTTPS. |
| Almacenamiento durable | No está declarado en esta configuración. El reinicio/reemplazo y la restauración siguen pendientes. |
| Configuración de pagos | Integración configurada y producción deshabilitada; esto no equivale a probar el formulario bancario. |

Los reportes sin credenciales ni contenido de clientes están en [preflight local](qa/phase5-local-preflight.json) y [auditoría agregada](qa/phase5-data-audit.json). La auditoría revisó 4 templates web, 42 webs de cliente, 8 planes, 29 componentes, 5 pagos y 1 descuento. No se modificaron datos de Mongo, cuentas, pagos, imágenes ni despliegues.

La auditoría cubre las reglas definidas en scripts/audit_data_contracts.py; no es una validación universal de todos los datos, un backup consistente ni una prueba del recorrido de edición en la API.

## Herramientas preparadas y verificadas

### Preflight de solo lectura

Desde el backend:

```powershell
.\.venv\Scripts\python.exe scripts/validate_staging.py --output docs/qa/phase5-local-preflight.json
```

Lee por defecto la configuración del archivo .env del backend, independientemente del directorio de invocación. Las variables de entorno siguen teniendo precedencia. `--env-file <ruta>` permite elegir un archivo de staging sin modificar .env.

El preflight comprueba configuración, conexión TLS a Mongo, índice de listado y respuestas HTTP. No crea índices ni arranca servicios. Los mensajes internos, URIs y cuerpos de error HTTP no se guardan. phaseComplete permanece false: un ping y un flag de configuración no certifican toda esta fase. Una declaración MEDIA_STORAGE_DURABLE=true también requiere evidencia real de reinicio y restauración.

### Ensayo de Mongo con base nueva aislada

Preparado y **ejecutado el 25 contra una base nueva aislada de fixtures**; el resultado está en la actualización anterior. El comando siguiente ilustra una repetición con configuración explícita de staging:

```powershell
.\.venv\Scripts\python.exe scripts/validate_staging.py --env-file .env.staging --exercise-database nuvly_validation_20261124_run01 --output docs/qa/phase5-mongo-isolated.json
```

`.env.staging` es un ejemplo de destino pendiente de configurar, no un archivo existente ni un entorno ya validado.

El modo de ensayo exige ambiente development/test/staging/uat, pagos de integración sin producción y una base nueva con prefijo nuvly_validation_. Rechaza la base configurada de la aplicación y cualquier destino ya existente. Reserva una colección de control y no elimina bases ni fixtures automáticamente.

El ensayo crea 300 proyectos sintéticos de dos propietarios y sus índices en la base nueva. Ejecuta el pipeline real de paginación, comprueba orden/conteo/aislamiento/proyección, consulta explain con executionStats y exige el índice compuesto en el plan ganador. Después ejecuta ocho escrituras CAS simultáneas mediante DomainRepository: debe guardar exactamente una y devolver siete conflictos. Verifica también la lectura posterior a la escritura.

El resultado mide estas operaciones en Mongo real; no simula un timeout de red real, no prueba un snapshot publicado, no demuestra rendimiento a escala y no valida infraestructura de backups. Las fixtures se conservan para revisión; su eliminación queda como acción separada del operador.

### Auditoría agregada de datos existentes

```powershell
.\.venv\Scripts\python.exe scripts/audit_data_contracts.py --summary
```

Solo imprime conteos por colección y códigos de incidencias. El modo histórico sin --summary sigue disponible para ubicar problemas por identificador, sin imprimir contenido editorial ni datos de contacto.

## Condiciones para cerrar la fase

1. Confirmar URLs de API/frontend, configuración y cuenta(s) de prueba del entorno elegido, más la versión de código desplegada. Las declaraciones APP_ENV y el nombre de la base no demuestran por sí solos que un cluster sea staging.
2. Revisar los índices y aplicar la migración prevista únicamente al destino confirmado, después del respaldo correspondiente. La auditoría de datos sin problemas no sustituye la revisión de duplicados e índices. No se ejecutó scripts/migrate_security_indexes.py en esta fase.
3. Ejecutar el ensayo aislado de Mongo y el recorrido real API/navegador: login, sesiones cliente/equipo, expiración/logout, aislamiento de propietarios, carga de imagen, guardar/recargar, conflicto de edición, preview y publicación.
4. Probar Webpay en UAT: aprobación, rechazo, cancelación, timeout, reintentos y retorno repetido, con una sola publicación y recibo; verificar coherencia con el portal de integración. No activar cobros productivos como parte de estas pruebas.
5. Subir un asset ficticio, reiniciar/reemplazar la instancia y comprobar URL/checksum. Restaurar Mongo/assets en un destino aislado y registrar RPO/RTO medidos. Conservar evidencia y un procedimiento de rollback verificable.
6. Verificar reconciliación de snapshots tras un resultado de transporte incierto y revisar logs del entorno sin exposición de secretos. Confirmar CI y artefacto desplegado antes de promover una versión.

Render y MongoDB Atlas tienen integraciones disponibles, aún sin instalación/conexión confirmada. También se puede continuar con una configuración de staging proporcionada por el operador. El acceso de lectura a Mongo ya comprobado no proporciona control del hosting, los volúmenes ni los respaldos.

## Verificación del código añadido

Lint y formato de app/scripts/tests aprobados; mypy estricto de los ocho módulos de contratos aprobado; **467 pruebas offline aprobadas sin advertencias**. Los 13 casos nuevos verifican guardas de aislamiento/producción, rechazo de bases existentes, redacción de errores, separación entre TLS y permisos de índices, interpretación del plan ganador y resumen de auditoría sin identificadores. Estas pruebas protegen las herramientas; no sustituyen su ejecución en el entorno real.

El ensayo aislado con la configuración local ya se ejecutó. Para cerrar la fase falta identificar y acceder al staging/despliegue final, verificar la divergencia observada y completar las pruebas operativas indicadas arriba.
