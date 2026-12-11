# Preparación y operación en Google Cloud

El punto 11A prepara código/configuración local. El punto 11B debe construir y
probar los contenedores y servicios reales antes de la salida comercial. Ninguno
de los comandos de generación de configuración crea proyectos, recursos o costos.
No ejecutar builds remotos, despliegues, migraciones o restauraciones sin autorización.

## Arquitectura y archivos

- Firebase Hosting sirve `dist/`; reenvía `/api` y `/static` al backend Cloud Run.
- Cloud Run ejecuta únicamente FastAPI, con MongoDB Atlas sobre Google Cloud y
  un bucket privado de Cloud Storage montado mediante FUSE.
- Secret Manager inyecta secretos; la identidad runtime accede al bucket sin claves JSON.
- Artifact Registry recibe la imagen backend. Cloud Logging recibe stdout JSON;
  Cloud Monitoring puede consultar los health checks cuando se configure en 11B.

`deploy/cloud-run.yaml.example` es el único manifiesto backend de referencia.
El frontend usa `firebase.json.example` y `scripts/firebase-config.mjs`. Los archivos
Nginx/Docker del frontend se conservan para las pruebas del proxy anterior; no
forman parte del destino Firebase ni requieren un segundo contenedor en Cloud Run.
Render no es el destino de producción. No se usa Firebase Auth ni Firestore.

## Separación de entornos

Desarrollo conserva `.env`, almacenamiento local y cookies `native`. Staging y
producción deben tener proyectos o recursos separados: servicio, sitio Hosting,
base Atlas, bucket, versiones de secretos y cuentas de servicio. Nunca apuntar un
staging a la base de desarrollo o producción. `APP_ENV` rechaza valores desconocidos;
los entornos desplegados exigen base explícita distinta de `nuvly_dev`, HTTPS y
CORS exacto. Las variables no prueban por sí mismas el aislamiento de los recursos.

`.env.staging.example` no contiene credenciales. Adaptar su configuración en el
entorno correspondiente; producción requiere `APP_ENV=production`, sus propios
recursos y pagos deshabilitados hasta la autorización comercial independiente.
No copiar secretos de producción para pruebas ni incluir secretos en `VITE_*`.
El frontend de producción utiliza `VITE_API_BASE_URL=/api`.

## Configuración de Firebase Hosting

Con los identificadores reales elegidos en 11B, generar localmente:

```powershell
node scripts/firebase-config.mjs --environment staging --service $cloudRunService --region $region --site $hostingSite
```

Para producción usar `--environment production` y sus identificadores distintos.
Se genera `firebase.<entorno>.generated.json` en la raíz frontend, excluido de Git.
El generador no sobrescribe archivos existentes ni ejecuta Firebase/gcloud. Pasar
posteriormente ese archivo mediante `--config` y el proyecto mediante `--project`
a la operación de publicación que se autorice; no hay proyecto predeterminado.

Las reglas preservan `/api` y `/static`, rutas SPA sin extensiones, recargas,
publicaciones e internas. Recursos `/assets` existentes se sirven estáticamente;
los inexistentes se envían a Cloud Run y conservan 404. Otras extensiones ausentes
usan el 404 de Hosting y no el HTML de Vue. Slugs/rutas válidos actuales no requieren
puntos. Los bundles JS/CSS con hash usan caché inmutable; HTML/rutas usan no-store.
Assets públicos sin hash tienen una hora de caché. Staging añade noindex global;
producción lo limita a editores, administración, cuenta, login y checkout. Los
headers de no indexación no sustituyen controles de acceso de la API.

Firebase solo reenvía la cookie `__session` hacia Cloud Run. Configurar
`AUTH_COOKIE_TRANSPORT=firebase`: un sobre HttpOnly/Secure transporta los tokens
opacos cliente e interno; cada token, permiso, expiración y revocación se verifican
en Mongo como antes. Cambiar de transporte requiere login nuevo. Cerrar una sesión
conserva la otra, sin prolongar su vigencia en el servidor. Desarrollo conserva las
cookies separadas. Las peticiones mantienen los headers de scope y protección de
origen; no se exponen tokens a JavaScript ni se depende de cookies de terceros.

Hosting limita las solicitudes dinámicas a 60 segundos. La región elegida debe
ser compatible con sus rewrites. No se usa pinTag: rollback de Hosting y rollback
de Cloud Run son operaciones independientes que deben coordinarse y probarse.
Fuentes: [rewrites/regiones/timeout](https://firebase.google.com/docs/hosting/cloud-run),
[cookies/caché](https://firebase.google.com/docs/hosting/manage-cache),
[reglas de Hosting](https://firebase.google.com/docs/hosting/full-config).

## Backend, secretos y almacenamiento

Copiar el manifiesto a `deploy/cloud-run.generated.yaml` y reemplazar:

| Marcador | Valor que debe suministrar el operador |
| --- | --- |
| `__SERVICE__`, `__APP_ENV__` | Servicio aislado y staging/production |
| `__SERVICE_ACCOUNT__` | Identidad runtime del entorno |
| `__BACKEND_IMAGE_DIGEST__` | Imagen inmutable de Artifact Registry |
| `__MONGODB_SECRET__`, `__MONGODB_SECRET_VERSION__` | Secreto del entorno y versión numérica |
| `__DATABASE_NAME__` | Base Atlas aislada, nunca la base local predeterminada |
| `__FRONTEND_ORIGIN__` | Origen HTTPS canónico de Hosting, en sus tres apariciones |
| `__MEDIA_BUCKET__` | Bucket privado del entorno, sin gs:// |

La identidad runtime necesita Secret Accessor sobre cada secreto utilizado y
Object User sobre el bucket montado. No usar claves permanentes descargadas ni
permisos administrativos de proyecto para la aplicación. Las identidades de build
y despliegue son independientes y sus permisos se asignarán en 11B. SMTP, Google
OAuth y pagos permanecen deshabilitados o en integración hasta configurarlos y
probarlos explícitamente; sus secretos privados también deben inyectarse por
Secret Manager. No incluir valores privados en manifiestos versionados.

El Dockerfile backend instala el lock con Python 3.14.5, usa UID/GID 10001,
escucha `0.0.0.0:$PORT` y usa exec para recibir SIGTERM. Uvicorn dispone de ocho
segundos para cierre ordenado; los ensayos reales de señales pertenecen a 11B.
El proxy solo se confía por defecto en loopback. `FORWARDED_ALLOW_IPS` permite
ajustarlo a la topología real autorizada; no configurar `*` sin comprobar el único
proxy de entrada y la imposibilidad de falsificar IP/esquema. Validar redirects,
HTTPS e identificación de cliente en 11B antes de habilitar tráfico comercial.
En entornos desplegados, PublicOriginMiddleware usa PUBLIC_BASE_URL para las URLs
y redirecciones de FastAPI, sin confiar en Host/X-Forwarded-Host ni inferir HTTP
desde la conexión interna. No modifica Origin ni la IP utilizada por antiabuso.

`/api/health/live` comprueba proceso sin Mongo; `/api/health` comprueba readiness
con arranque/índices/base de datos y devuelve 503 al fallar. Las probes no certifican
la durabilidad del volumen. El manifiesto propone concurrencia 8, máximo 3
instancias y timeout 60; son parámetros iniciales, no capacidad comercial medida.

`MEDIA_STORAGE_BACKEND=gcsfuse`, `MEDIA_STORAGE_ROOT=/var/data/nuvly-media` y
`MEDIA_STORAGE_DURABLE=true` reutilizan la interfaz de archivos existente. El
bucket permanece privado y los permisos de lectura pública/privada siguen en la
API. URLs permanentes y referencias Mongo no cambian; los enlaces firmados de
preview siguen siendo temporales y no se convierten en URLs de publicación.
El flag durable no crea un montaje; gcsfuse desplegado comprueba que la raíz sea un
punto de montaje y rechaza carpetas efímeras. Esto no prueba recuperación ni
permanencia después de reemplazar una instancia. No migrar archivos actuales todavía.
FUSE no equivale a POSIX completo ni aporta bloqueo distribuido; Mongo controla
el procesamiento y la publicación solo se habilita tras cerrar todos los archivos.
[Montajes y limitaciones](https://docs.cloud.google.com/run/docs/configuring/services/cloud-storage-volume-mounts).

## MongoDB y varias instancias

Un MongoClient reutilizable por proceso y protegido durante su inicialización
mantiene TLS válido, pool acotado, minPoolSize=0 y espera limitada. Variables:
`MONGODB_MAX_POOL_SIZE` (20), `MONGODB_WAIT_QUEUE_TIMEOUT_MS` (5000) y timeouts
`MONGODB_SERVER_SELECTION_TIMEOUT_MS`, `MONGODB_CONNECT_TIMEOUT_MS`,
`MONGODB_SOCKET_TIMEOUT_MS` (20000). El pool se aplica por servidor/proceso; sumar
instancias, conexiones de monitorización y despliegues solapados al presupuesto
real de Atlas. No interpretar 20 como un límite global del cluster.

Sesiones, tokens de recuperación, límites antiabuso, cuotas, pagos, leases de
correo, revisiones de edición y metadatos multimedia están persistidos en Mongo.
El lock de inicialización del cliente y el contexto de logs son locales porque no
contienen estado comercial. No hay tarea programada de limpieza ni worker en
memoria que deba sobrevivir a la instancia. Una carga interrumpida puede quedar
processing/failed y requerir revisión; no se borra ni recupera destructivamente.

El arranque crea índices necesarios, incluidos los únicos de id, sin eliminar
índices existentes. Revisar antes del despliegue duplicados, ids ausentes e índices
legacy incompatibles: readiness falla ante conflicto. No iniciar esta versión
contra la base actual para ensayar índices. Atlas debe permitir una ruta de red
segura; acceso por IP fija puede requerir egreso VPC/NAT autorizado en 11B. No
abrir el cluster indiscriminadamente ni desactivar validación TLS.

## Builds, observabilidad y recuperación

GitHub CI mantiene lint/formato/tipos/pruebas/build; también verifica los contratos
Hosting y conserva dist como artefacto. Cloud Build frontend construye dist y
prueba Hosting, sin publicar. Cloud Build backend construye y publica únicamente
la imagen, con etiqueta única; requiere CI aprobado previamente. Sus allowlists
excluyen env privados, uploads y dependencias locales. Ejecutar Cloud Build en el
futuro requiere autorización y recursos existentes; no hay promoción automática.

`LOG_FORMAT=json` emite severity, timestamp, mensaje saneado y requestId a stdout.
Las respuestas incluyen X-Request-ID y los logs usan rutas parametrizadas, sin
query strings, cuerpos ni identificadores privados. Los errores no registran
textos de excepción. Configurar en 11B acceso/retención/exclusiones de Cloud Logging,
request logs de plataforma y alertas de Monitoring sin inventar una retención legal.

Conservar artefactos, manifiestos efectivos, configuración y versiones de secretos
por release. Rollback frontend restaura dist/config de Hosting; rollback backend
redirige tráfico a una revisión compatible. Revertir código no restaura datos ni
objetos. Revisar schemaVersion, colecciones y referencias antes de revertir; no
forzar versiones incompatibles ni borrar respaldos legacy.

Los scripts validate_staging.py, validate_recovery.py y collection_recovery.py
preparan ensayos de persistencia/restauración con destinos aislados y conservan
fixtures. No constituyen un backup automático de producción. En 11B definir y
probar backup consistente de Atlas y protección/versionado/backup multimedia,
restaurar en destinos nuevos y comparar hashes, propietarios y referencias. Medir
RPO/RTO, retención y costos con los servicios realmente contratados.

Tras un despliegue autorizado usar scripts/smoke_deployment.py contra el origen
Hosting, con slugs de prueba opcionales. Solo hace lecturas HTTP y devuelve 1 ante
fallos; no valida login, guardado, upload, navegador, reinicio ni restore. Completar
esos recorridos con cuentas sintéticas en 11B. Docker/gcloud no están disponibles
localmente: no se ha certificado imagen, montaje, signals, IAM, publicación real,
reinicios, restauración, rollback, sandbox, Monitoring, planes ni costos.
