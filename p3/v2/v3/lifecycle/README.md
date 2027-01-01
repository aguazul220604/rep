# Ciclo de vida de bundles en S3

Sustituye al scenario de `s3.py`. Todo vive en el proyecto `DSSADMINS3BACKUPCLEANUPMANAGEMENT`.

## Piezas

| Pieza | Dónde va en DSS | Qué hace |
|---|---|---|
| `lib/bundle_lifecycle/` | Libraries > `python/bundle_lifecycle/` | Lógica compartida (scenarios y webapp) |
| `scenarios/respaldo.py` | Scenario **RESPALDO**, paso Python | Sube bundles a S3 |
| `scenarios/aviso_depuracion.py` | Scenario **AVISO_DEPURACION**, paso 1 Python | Aviso y depuración |
| `scenarios/confirmar_aviso.py` | Scenario **AVISO_DEPURACION**, paso 3 Python | Confirma que el correo del aviso salió |
| `emails/` | Scenario **AVISO_DEPURACION**, pasos 2 y 4 Send message | Correos de aviso y de resultado |
| `tests/` | No se instala en DSS | Pruebas locales: `python -m unittest discover -s lifecycle/tests` |

## Servidores

| Host | Flujo | Scope en S3 | RESPALDO | AVISO_DEPURACION |
|---|---|---|---|---|
| AFU8 (PROD) | LEGACY | pool compartido `{PKEY}/project_bundles/` | ✅ | ✅ |
| JVPI (COB) | LEGACY | el mismo pool | ✅ | — (lo depura AFU8) |
| EILW (DKUF) | NEW | `dataiku/PROD-1/DKUF/` | ✅ | ✅ |
| COXA (DKUU) | NEW | `dataiku/UAT/DKUU/` | ✅ | ✅ |
| G004 (RISU) | NEW | `dataiku/UAT/RISU/` | ✅ | ✅ |
| TUZR (SEGU) | NEW | `dataiku/UAT/SEGU/` | ✅ | ✅ |

Un host que no esté en el mapa (`config.py`) no hace nada.
**EILW:** al instalar, desactivar el scenario viejo de `s3.py` (sigue activo, trimestral día 28).

## Scenarios

Nomenclatura: `NOMBRE_SCENARIO_EJEMPLO` (mayúsculas y guion bajo). El ID debe ser igual al nombre.

**RESPALDO**: trigger semanal, lunes 10:00 (America/Mexico_City). No a las 09:00: chocaría con AVISO_DEPURACION. Un solo paso Python.

**AVISO_DEPURACION**: trigger de lunes a viernes, 09:00 (America/Mexico_City).
1. Paso Python (`aviso_depuracion.py`).
2. Send message llamado **`ENVIAR_AVISO`**, con `emails/aviso.html`. Condición: `lc_enviar_aviso == "true"`. Marcar **Fail on send failure**.
3. Paso Python (`confirmar_aviso.py`). «If no prior step failed». Solo confirma si `ENVIAR_AVISO` terminó en SUCCESS; si no, falla y no se borra nada.
4. Send message con `emails/resultado.html`. Condición: `lc_enviar_resultado == "true"`. También con **Fail on send failure**.
   Adjunto: **File in folder**, carpeta `Backup_Lifecycle_State`, item `lifecycle/{scope}/reports/Reporte_Ultima_Depuracion.xlsx`
   (en TUZR, `lifecycle/UAT/SEGU/reports/...`). No usar «Folder contents»: envía toda la carpeta de estado.

El paso 1 reescribe ese Excel en cada depuración; su code env necesita `openpyxl`. Si no se puede generar, la depuración
queda guardada, el archivo anterior se quita y el paso 4 debe fallar por falta del adjunto. El CSV sigue en la webapp.

> Verificar en la versión de DSS la sintaxis exacta de la condición del paso
> ("Run this step" > "If condition satisfied").

Sin la confirmación del paso 3 no se borra nada: el siguiente día hábil se congela otra vez la lista y se
reenvía el aviso con un plazo nuevo. Si el paso 3 no se instala, el aviso se reenvía cada día hábil.

Ambos scenarios: *Run as* = `mx-dku-178435-runsce`. No es administrador, así que por sí solo no ve ni exporta todos los
proyectos. En el flujo NEW, RESPALDO los lista y exporta con una API key.

### API key de RESPALDO (flujo NEW)

Equivale a un administrador de DSS: requiere autorización, y quien ejecute código como `runsce` podría leerla. Usar una key
exclusiva y distinta en cada servidor. Nunca escribirla en el código ni en las variables del proyecto.

1. Crear la key con un usuario administrador, en *Administration > Security > Global API keys*:
   - Crear una key nueva, con una etiqueta que la identifique (p. ej. `RESPALDO`) y permisos de administrador.
   - Copiar el valor al crearla: según la configuración de DSS, puede no volver a mostrarse.
   - No sirve una key personal de `runsce` (*Profile & Settings > API keys*): tiene los mismos permisos que ese usuario.
2. Guardarla como secreto de `runsce`, desde un notebook con un usuario administrador:
   ```python
   import dataiku, getpass
   s = dataiku.api_client().get_user("mx-dku-178435-runsce").get_settings()
   s.add_secret("respaldo_api_key", getpass.getpass("API key: "))
   s.save()
   ```
3. Definir `LC_API_KEY_SECRET` = `respaldo_api_key` en las variables del proyecto.
4. Correr RESPALDO. El log debe decir «Proyectos visibles: N (API key)», con N igual al total de proyectos del servidor.

**Crear y guardar la key sin copiarla.** Este código sustituye los pasos 1 y 2. Se ejecuta una sola vez por servidor, en un
notebook con un usuario administrador (cada ejecución crea otra key). No imprimir `key.key`. Pendiente de probar en DSS.

```python
import dataiku
client = dataiku.api_client()
key = client.create_global_api_key(label="RESPALDO", description="Respaldo de bundles a S3", admin=True)
s = client.get_user("mx-dku-178435-runsce").get_settings()
s.add_secret("respaldo_api_key", key.key)
s.save()
```

**Leer una key que ya existe.** `client.list_global_api_keys()` devuelve las keys globales, pero solo a un administrador, y sin
el valor si DSS tiene activadas las *secure API keys*. `runsce` no puede usarlo, así que RESPALDO no puede obtener la key solo.

**Prueba rápida (temporal).** Para comprobar una key sin configurar el secreto, con `LC_API_KEY_SECRET` vacía, agregar al
inicio del paso Python de RESPALDO:

```python
import os
os.environ["DSS_HOST"] = "http://sd-4c64-tuzr.lac.nsroot.net:11000"  # el servidor donde se prueba
os.environ["DSS_API_KEY"] = "PEGA_AQUI_LA_KEY"
```

Borrar estas líneas al terminar: quien pueda ver el scenario puede leer la key. Probado en TUZR el 31 de diciembre de 2026
con *Run as* = `runsce`: se respaldaron 17 proyectos.

**Alternativa: variable de entorno `DSS_API_KEY`.** En lugar de los pasos 2 y 3, dejar `LC_API_KEY_SECRET` vacía y definir la
key en `DATADIR/bin/env-site.sh` (`export DSS_API_KEY="..."`), con lectura restringida, y reiniciar DSS. El log debe decir
«Proyectos visibles: N (API key de DSS_API_KEY)». Si dice «permisos del usuario de Run as», la variable no llegó al scenario
y solo se respaldó lo que ve `runsce`. La variable queda al alcance de cualquier código que DSS ejecute con ese entorno, no
solo de `runsce`. `DSS_HOST` es opcional: sin ella se usa `LC_DSS_URL` o `http://{hostname}:11000`.

Orden de uso: secreto, `DSS_API_KEY`, permisos de *Run as*.

Si `LC_API_KEY_SECRET` está definida y falta el secreto, RESPALDO falla y no respalda nada.
Para rotar la key: crear otra, repetir el paso 2, correr RESPALDO y borrar la anterior.

## Variables del proyecto (todas opcionales)

| Variable | Default | Uso |
|---|---|---|
| `LC_RETENCION_DIAS` | `180` | Antigüedad mínima para ser candidato |
| `LC_CICLO_MESES` | `3` | Cada cuántos meses hay aviso |
| `LC_CICLO_MES_INICIO` | `1` | Mes ancla (1 = ene/abr/jul/oct con ciclo de 3) |
| `LC_AVISO_REGLA` | `primer_martes` | `primer_dia_habil` o `primer_lunes` ... `primer_viernes` |
| `LC_VENTANA_DIAS_HABILES` | `2` | Días hábiles (lunes a viernes, sin considerar festivos) entre aviso y depuración automática |
| `LC_FOLDER` | `S3_Bundle_Backup_Path` | Carpeta de los respaldos (solo bundles) |
| `LC_STATE_FOLDER` | `Backup_Lifecycle_State` | Carpeta del estado (JSON y reportes). Hay que crearla; debe ser distinta de la anterior |
| `LC_WEBAPP_URL` | vacío | Liga para el correo. Vacía, se usa la de la webapp del proyecto (`Backup S3 Management`, o la única que haya) |
| `LC_API_KEY_SECRET` | vacío | **Nombre** del secreto de `runsce` con la API key de RESPALDO, no la key. Vacío, usa `DSS_API_KEY` del entorno y, si no existe, los permisos de *Run as* |
| `LC_DSS_URL` | vacío | URL de DSS para esa API key. Vacía, `http://{hostname}:11000` |
| `LC_MIGRAR_HISTORICAL` | `true` | `false` si `historical` está vacío o no hay nada que migrar |
| `LC_SCENARIO_RESPALDO` | `RESPALDO` | Id del scenario que lanza el botón "Ejecutar respaldo" |
| `LC_SCENARIO_DEPURACION` | `AVISO_DEPURACION` | Id del scenario que lanza el botón "Eliminación inmediata" |
| `LC_GRUPOS_DEPURACION` | `administrators` | Grupos de DSS que pueden usar "Eliminación inmediata", separados por coma. También permite conservar y liberar |
| `LC_GRUPOS_RESPALDO` | `administrators` | Grupos de DSS que pueden usar "Ejecutar respaldo", separados por coma. También permite conservar y liberar |

## Variables que publica AVISO_DEPURACION (para los correos)

`lc_accion`, `lc_ciclo`, `lc_plazo`, `lc_total_bundles`, `lc_total_proyectos`, `lc_total_mb`,
`lc_eliminados`, `lc_conservados`, `lc_errores`, `lc_reporte`, `lc_servidor`, `lc_usuario`.
`lc_servidor` es el nombre del servidor (`sd-4c64-tuzr`), no el nickname.

## Reglas

Un bundle se borra solo si: tiene más de `LC_RETENCION_DIAS`, no es el más reciente de su proyecto,
no está marcado "Conservar", estaba en la lista avisada, el envío del aviso se confirmó, no se liberó durante el ciclo en curso, y (NEW) el último respaldo de su proyecto no falló ni se hizo como exportación de proyecto (se revisa al avisar y al borrar).

Si el bundle de un proyecto no se puede generar (NEW), RESPALDO sube la exportación del proyecto con
el mismo nombre (`{fecha}.zip`), sin modificar el proyecto. No incluye datos ni modelos guardados. La webapp lo muestra con ⚠ y la causa.
Solo cuenta como error si también falla la exportación. Para restaurarla se importa como proyecto, no se activa como bundle.

Si `conserved.json`, `marks_*.json`, `cycle.json`, `deleted.json`, `backups.json` o `projects.json` existe pero no se puede leer, el scenario
falla sin borrar nada y la depuración se reintenta el siguiente día hábil.

## Estado (carpeta `LC_STATE_FOLDER`)

Vive en su propia carpeta administrada, en **HDFS** (`hdfs_work`), bajo `lifecycle/` sin guion bajo inicial, porque HDFS oculta las rutas que empiezan con `_`; la de respaldos solo guarda bundles. **En PROD y COB
debe apuntar a la misma ruta** (por confirmar si comparten HDFS), porque comparten las marcas "Conservar".

La primera vez que un servidor la abre (webapp o scenario) copia lo que tenía en `_lifecycle/{scope}/` de la carpeta de
respaldos, sin borrar el original, y deja `server_{NICK}.json`. AVISO_DEPURACION no avisa ni borra hasta que estén los
archivos `server_*.json` de todos los servidores del scope. Actualizar sin scenarios en ejecución.

`lifecycle/{scope}/`: `cycle.json`, `conserved.json`, `marks_{NICK}.json`, `deleted.json`, `backups.json`,
`projects.json` (proyectos que existen en DSS), `last_backup.json`, `progress.json`, `runs/` (un archivo por corrida de RESPALDO), `lock_*.json`,
`reports/` (un CSV por depuración y el Excel de la última). En ambos, `fecha_creacion` es la fecha del bundle y
`fecha_depuracion` es cuándo corrió la depuración, también en los que se conservaron. `ejecutado_por` es el usuario de
DSS que oprimió «Eliminar», o «Automática». La webapp lo muestra en «Última depuración».
La primera corrida migra a `conserved.json` lo que haya en el dataset `historical`, una sola vez y
aunque ya haya marcas nuevas; después el dataset ya no se lee. Si el dataset existe y no se puede leer, el scenario falla sin borrar nada.
Solo se lee el `historical` del servidor que depura: el de COB **no** se migra.

"Conservar" y "Liberar" se guardan en `marks_{NICK}.json`, uno por servidor, y gana la marca más reciente.
El backend de la webapp debe correr en **un solo proceso**; con varios, dos usuarios podrían pisarse.

## Webapp (v2)

`backend.py`, `app.js`, `index.html` y `styles.css` de la raíz. La webapp **no borra**: solo lanza el scenario.

Tamaños: exactos cuando el bundle tiene hasta 5 archivos (en NEW siempre es un solo `.zip`); con más, se
estiman con una muestra de 5 y la página muestra una nota bajo el resumen. Se guardan en memoria del backend.

| Endpoint | Uso |
|---|---|
| `GET /status` | Servidor, configuración, estado del ciclo, último respaldo |
| `GET /bundles` | Lista congelada (ciclo en curso) o vista previa del próximo ciclo de depuración, y los protegidos |
| `GET /conserved` | Bundles conservados |
| `POST /conserve` · `POST /release` | `{"ids": [...]}`. Escriben en `lifecycle/{scope}/marks_{NICK}.json`. Requieren un grupo de `LC_GRUPOS_RESPALDO` o `LC_GRUPOS_DEPURACION` |
| `GET /global-report?format=csv\|xlsx` | Todo el pool con su estado |
| `GET /last-report?format=csv\|xlsx` | Reporte de la última depuración |
| `GET /backups` | Último respaldo por proyecto (archivos en S3 y `backups.json`), respaldos por mes e historial de ejecuciones (`runs/`) |
| `GET /backup/status` | Avance de la corrida en curso y resultado de la última |
| `GET /purge/status` | Si la depuración está en curso, resultado de la última y, en `failed`, por qué se rechazó un bundle no vigente |
| `POST /purge/run` | `{"confirm": true, "ids": [...]}`. Lanza AVISO_DEPURACION para esos bundles; con un ciclo en curso, `ids` debe ser la lista vigente completa |
| `POST /purge/run` | `{"confirm": true, "no_vigente": "id"}`. Un solo bundle de un proyecto no vigente, sin `ids` ni `ultimas` y sin ciclo en curso |
| `POST /backup/run` | `{"confirm": true}`. Lanza el scenario RESPALDO |

### Proyectos no vigentes en Dataiku (NEW)

Proyectos que ya no existen en DSS, o que se crearon de nuevo con otra clave, y que aún tienen respaldos en S3. En Respaldos
y en Depuración aparecen en un colapsable cerrado, fuera de la tabla principal.

- **Origen:** `projects.json`, que RESPALDO guarda cuando usa una API key. Sin key no ve todos los proyectos, así que no
  crea ni reduce la lista. Sin lista, la webapp no clasifica ninguno. La key debe ver **todos** los proyectos.
- **Depuración automática:** sin cambios; conserva siempre la última versión.
- **Botón «Eliminar»:** borra un solo bundle, con confirmación, aunque sea reciente o el último. AVISO_DEPURACION comprueba
  antes en DSS que el proyecto no existe, y se detiene si existe, si el bundle está conservado o si hay un ciclo en curso.
  Queda en el reporte, pero no envía correo.
- **Requisito del botón:** AVISO_DEPURACION también necesita la API key, con el mismo *Run as* y `LC_API_KEY_SECRET`. No
  basta con definirla en el paso Python de RESPALDO.
- **PROD y COB:** no se evalúa, porque comparten la carpeta.

### Detalle de un bundle

El icono «i» de cada bundle abre su detalle: el nivel de riesgo, el motivo y las versiones que quedarían en S3.
El nivel solo aparece ahí, no en la tabla. **Solo informa**: la depuración no lo usa. Se calcula con fechas y
versiones, no con el contenido.

| Nivel | Cuándo |
|---|---|
| Alto | El proyecto no está vigente en Dataiku, es la versión más reciente, no quedaría ninguna, o solo quedaría una con menos de 30 días |
| Medio | Solo quedaría una versión, o solo una más reciente, o la siguiente se creó más de 90 días después |
| Bajo | Quedan dos o más versiones más recientes y la siguiente se creó a 90 días o menos |

- Los umbrales están en `app.js` (`IMPACT_NEW_DAYS`, `IMPACT_GAP_DAYS`).
- En PROD/COB no se evalúa si el proyecto existe, porque el pool mezcla dos servidores.
- El usuario del backend debe ver todos los proyectos; si no, los que no vea saldrán con riesgo alto.

### Botón "Eliminar" (eliminación inmediata)

**Con un ciclo en curso:** lanza `AVISO_DEPURACION` sin esperar a la fecha límite, borra la lista avisada
(menos lo conservado y lo liberado) y cierra el ciclo. Requiere el aviso confirmado y no admite últimas versiones.

**Sin ciclo:** no espera al aviso trimestral y borra **sin avisar por correo antes**. Borra solo los
bundles que el usuario vio marcados "Se eliminará"; el scenario vuelve a validar la regla antes de borrar.

- Nunca borra los conservados ni los que no cumplen `LC_RETENCION_DIAS`.
- La última versión de un proyecto solo se borra sin ciclo en curso y si el usuario la elige en su renglón. La elección no se
  guarda y la depuración automática nunca la elimina.
- Si se borra la última versión de un proyecto que sigue en Dataiku, el siguiente RESPALDO sube una nueva,
  aunque el proyecto no haya cambiado. En PROD/COB no: ahí se espera al siguiente deploy.
- Al terminar se envía el correo de resultado (paso 4 del scenario), con el usuario que la ejecutó.
- Deshabilitado si el aviso del ciclo en curso no se ha confirmado y en COB (depura PROD).
- Solo para usuarios de los grupos en `LC_GRUPOS_DEPURACION`.
- El usuario del backend necesita permiso para ejecutar el scenario.
- No cambia el calendario del aviso trimestral.

### Botón "Ejecutar respaldo"

Lanza el scenario `RESPALDO` del servidor donde se abre la webapp y respalda **todos** los proyectos,
aunque no hayan cambiado. La corrida por horario y la ejecución manual en DSS hacen lo mismo.

- Respalda bundles, no la instancia: sin datos, conexiones, code envs ni plugins.
- Deshabilitado en PROD/COB (ahí solo se copian los respaldos previos a cada deploy, no la versión
  activa).
- Solo para usuarios de los grupos en `LC_GRUPOS_RESPALDO`.
- El usuario con el que corre el backend de la webapp necesita permiso para ejecutar el scenario.

Se retiraron `/scan-bundles`, `/get-historical` y `/authorize-cleanup`. El dataset `historical`
ya no se escribe: su contenido se migra una vez a `conserved.json`.

En COB la webapp permite conservar y liberar (el estado es compartido con PROD), pero la depuración la ejecuta PROD.

## Correos (`emails/`)

| Paso | Plantilla | Asunto |
|---|---|---|
| 2 | `aviso.html` | `${lc_servidor} - Notificación (Próxima Gestión de Limpieza de Backups S3)` |
| 4 | `resultado.html` | `${lc_servidor} - Resultado de la Limpieza de Backups S3` |

El diseño está repetido en ambas: un cambio de diseño se hace en las dos.
Validar con **Preview** en el paso Send message que las variables se resuelven por nombre
(igual que `webapp_url`, que ya se usaba).
