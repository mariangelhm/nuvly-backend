# Almacenamiento de imágenes

Para Google Cloud Run, la [guía de despliegue](google-cloud.md) configura un bucket privado montado con Cloud Storage FUSE en `/var/data/nuvly-media`. El manifiesto incluye los permisos de UID/GID del contenedor. No se necesita hacer público el bucket ni descargar claves de cuenta de servicio.

Los uploads aceptan JPG/PNG/WebP autenticados, con límites de cuerpo, archivo y
dimensiones. Nuevos SVG se rechazan; los SVG antiguos servidos por la API llevan
CSP sandbox. Las URLs públicas mantienen `/static/uploads/{scope}/{filename}`.

Desarrollo conserva `static/uploads`. Producción, staging y UAT requieren un volumen persistente
montado y estas variables, administradas en el entorno de despliegue:

```dotenv
MEDIA_STORAGE_ROOT=/var/data/nuvly-media
MEDIA_STORAGE_DURABLE=true
MEDIA_STORAGE_BACKEND=gcsfuse
```

El flag declara una garantía del operador, no crea un disco ni demuestra que sea
durable. La aplicación rechaza arrancar en esos entornos sin ruta absoluta y esta
declaración. En modo gcsfuse desplegado también comprueba que la raíz sea un punto
de montaje; rechaza carpetas efímeras sin montar. El volumen debe estar respaldado y accesible a la instancia; varias
instancias requieren almacenamiento compartido, no discos locales independientes.

`filesystem` continúa como valor local predeterminado. `gcsfuse` selecciona el
montaje privado de Google Cloud Storage, con la misma interfaz de archivos y las
mismas URLs de API. El bucket se autentica mediante la identidad runtime de
Cloud Run; no se usan archivos JSON de credenciales. `storage.py` concentra la
escritura inmutable y conserva originales/variantes previos. Mongo marca el
recurso disponible solo después de cerrar todos sus archivos. Un rename de FUSE
no se considera una transacción ni un bloqueo distribuido. La configuración
declara el proveedor; verificar el montaje y su persistencia reales en 11B.

Migración autorizada: detener escrituras, respaldar uploads y metadata, copiar el
contenido de `static/uploads` al volumen manteniendo rutas/filenames, comparar
conteos y SHA-256, configurar el montaje y verificar URLs antiguas antes de reabrir
escrituras. No se modifican URLs ni documentos por cambiar la ubicación física.
Conservar el respaldo para rollback; no borrar el origen durante la validación.

Antes de lanzar: subir una imagen ficticia, reiniciar/reemplazar la instancia y
confirmar la misma URL y checksum; restaurar una copia en staging aislado y comprobar
assets y metadata. Registrar fecha, responsable, ubicación del backup, RPO/RTO
medidos y evidencia. Estas pruebas reales de infraestructura están pendientes;
las pruebas unitarias solo simulan dos directorios de aplicación y el mismo volumen.

## Biblioteca multimedia

Las URLs antiguas se conservan. Las cargas nuevas usan un identificador estable
`/api/media/assets/{id}/content`; no se migran archivos existentes. Se mantienen
`media_assets` y el volumen configurado. Los nuevos originales y variantes viven
en `_private/{id}` y nunca se sirven por el montaje estático. No configurar un
proxy o bucket público que exponga ese directorio directamente.

`GET /api/media/assets` admite `q`, `kind` (`all`, `image`, `document`), `sort`
(`date`, `name`, `size`), `limit` (máximo 100) y `skip`. Devuelve límites efectivos
y descriptores, sin rutas físicas. `POST assets/resolve` resuelve hasta 100 IDs
autorizados. Las consultas privadas requieren sesión. Los previews firmados
duran una hora; el editor los renueva al recuperar foco y cada 45 minutos. Las
escrituras y snapshots conservan URLs canónicas, sin firmas temporales.

Los uploads existentes admiten JPEG, PNG y WebP estáticos y ahora PDF. Se mantiene
el máximo configurable por archivo y 20 archivos por petición. `upload-batch`
conserva por defecto la validación completa previa; `partial=true` devuelve
`assets` y `errors` asociados por `clientKey` y conserva éxitos parciales. Los
clientes envían lotes secuenciales. Un hash del original permite reutilizar un
recurso idéntico del mismo propietario sin volver a procesarlo; nunca se deduplica
entre propietarios. Los nombres no identifican recursos.

Pillow corrige orientación, elimina EXIF y conserva proporción/transparencia,
sin ampliar imágenes: WebP de hasta 1920 px para presentación, 320 px para la
biblioteca y 960 px intermedio solo cuando reduce una imagen mayor. Variantes
con bytes idénticos reutilizan el mismo archivo físico. El original se conserva
privado y sin sobrescritura. Las miniaturas antiguas usan un marcador hasta
abrir explícitamente el recurso; las consultas no reprocesan archivos.

Los PDF se inspeccionan con pypdf 7, límites de tamaño, páginas, objetos y
descompresión. Se rechazan formularios, cifrado, JavaScript, acciones activas y
adjuntos. Se entregan como descarga con `nosniff` y CSP sandbox. Esta inspección
no equivale a antivirus ni a reconstrucción/sanitización completa del PDF. No
se habilita almacenamiento de vídeo ni SVG nuevos; los vídeos siguen por enlace.

`PATCH assets/{id}` renombra o cambia `defaultAlt`; `expectedUpdatedAt` protege
contra cambios concurrentes. Cada utilización conserva `alt` y `decorative`
independientes (en la colección o `settings.mediaPresentation`); los encuadres
y estilos existentes se conservan. El negocio dispone de `logoPresentation` y
cada sucursal de `imagePresentation`, incluidos en su revisión publicada.

`GET assets/{id}/usage` consulta perfiles, borradores, páginas vinculadas,
invitaciones, templates y snapshots. Los documentos usan manifiestos aditivos
`mediaAssetIds`; las raíces mantienen `publishedMediaAssetIds` independientes
del borrador. El acceso público solo se habilita para variantes de recursos
referenciados por publicaciones activas; el original sigue siendo privado. Las
instancias conservan acceso autorizado a recursos del sistema ya utilizados
aunque luego se retire el template del catálogo.

`DELETE assets/{id}` con `expectedUpdatedAt` retira lógicamente recursos sin
dependencias comprobadas. Si hay uso o incertidumbre, se rechaza. No elimina
físicamente archivos ni libera espacio: así una asociación concurrente nunca
destruye contenido. Volver a cargar bytes idénticos recupera el recurso propio.
Los recursos sin referencias permanecen disponibles por decisión del cliente;
no hay limpieza periódica ni eliminación masiva. Los estados `processing` y
`failed` permiten identificar cargas incompletas. No borrar manualmente esos
archivos ni sus variantes sin comprobar todas las referencias y conservar un
respaldo. Una interrupción durante procesamiento puede requerir revisión del
registro antes de reintentar; no se ejecutan recuperaciones destructivas.

Los permisos, persistencia del volumen, restauración y funcionamiento con varias
instancias deben probarse en staging autorizado antes de producción. Estas
pruebas locales no sustituyen la validación real de MongoDB y almacenamiento.
