# Consolidación del respaldo y la depuración de bundles en S3

23 de diciembre de 2026 · actualizado el 28 de diciembre de 2026

La webapp «Backup S3 Management» se convierte en la solución única para respaldar los bundles de Dataiku en S3 y depurarlos de forma automática. Sustituye al scenario de `s3.py`.

---

## 1. Contexto y objetivo

Hasta el último CR existían dos piezas independientes:

- **Scenario «S3 Bundle Backup» (`s3.py`)**, en el proyecto DKUADMIN de cada servidor. Subía los respaldos de bundles a S3. Su trigger era trimestral: el día 28, a las 23:00.
- **Webapp «Backup S3 Management»**, en el proyecto DSSADMINS3BACKUPCLEANUPMANAGEMENT. Permitía revisar los bundles con más de 6 meses y autorizar su eliminación de forma manual.

En el último CR se instaló la webapp en TUZR, G004, COXA, AFU8 y JVPI, y en esos servidores se desactivaron los auto-triggers del scenario de `s3.py`. Desde entonces esos servidores no generan respaldos. Reactivarlos con el diseño anterior requeriría un CR adicional.

El requerimiento aclarado con el manager es una sola solución que:

1. Suba los respaldos a S3 de forma automática.
2. Elimine los respaldos antiguos de forma automática, de forma periódica.
3. Avise a los usuarios antes de cada eliminación y les permita evitar que se borre un bundle importante desde la webapp.

---

## 2. Compatibilidad entre `s3.py` y la webapp original

Las dos piezas comparten carpeta, rutas y mapa de servidores, pero el análisis encontró un conflicto en el flujo LEGACY y varios riesgos.

| Punto | Resultado |
| --- | --- |
| Carpeta de Dataiku | Ambas usan `S3_Bundle_Backup_Path` |
| Rutas NEW (`dataiku/{ENV}/{NICK}/{PKEY}/{fecha}.zip`) | La webapp las reconoce correctamente |
| Rutas LEGACY (`{PKEY}/project_bundles/{bundle}/...`) | La webapp las reconoce y agrupa cada carpeta como un bundle |
| Mapa de servidores | Coincide en ambos |
| Flujo NEW frente al borrado | Sin conflicto: cada respaldo lleva un timestamp nuevo |

### Hallazgos

1. **Re-subida en LEGACY (crítico).** `s3.py` solo omite un archivo si ya existe en S3. Lo que la webapp borraba seguía en el disco del servidor, así que la siguiente corrida lo volvía a subir y reaparecía como candidato en cada ciclo.
2. **Detección del servidor en la webapp.** El backend solo leía las variables de entorno `HOSTNAME` y `DSS_HOST`, sin consultar el nombre real del equipo. Si no están definidas, el servidor queda como no identificado y se bloquea la autorización.
3. **API key escrita en el código.** La versión desplegada de `s3.py` en TUZR tiene la API key como valor por defecto y `DSS_HOST` fijo apuntando a TUZR.
4. **Pool compartido.** PROD y COB escriben en la misma ruta de S3, sin identificador de servidor.
5. **Datos ajenos en el bucket productivo.** Hay archivos de sandbox personales (por ejemplo `AE93384SANDBOX/...`) que no son bundles. La webapp los ignora correctamente, porque exige el segmento `project_bundles`.

---

## 3. Servidores vigentes y estructura en S3

Seis servidores siguen en operación. Cada uno tiene su propio espacio en S3, salvo PROD y COB, que comparten el pool LEGACY.

| Servidor | Alias | Rol | Flujo | Bucket | Ruta en S3 | Depura su pool |
| --- | --- | --- | --- | --- | --- | --- |
| sd-90d4-afu8 | PROD | Producción | LEGACY | dataiku-files | `{PKEY}/project_bundles/...` | Sí |
| sd-xt24-jvpi | COB | Contingencia (réplica de PROD) | LEGACY | dataiku-files | La misma | No, lo hace PROD |
| sd-7u15-eilw | DKUF | Deployer | NEW | dataiku-files-2 | `dataiku/PROD-1/DKUF/` | Sí |
| sd-fkub-coxa | DKUU | UAT | NEW | dataiku-files-2 | `dataiku/UAT/DKUU/` | Sí |
| sd-2edj-g004 | RISU | UAT | NEW | dataiku-files-2 | `dataiku/UAT/RISU/` | Sí |
| sd-4c64-tuzr | SEGU | Desarrollo | NEW | dataiku-files-2 | `dataiku/UAT/SEGU/` | Sí |

Dados de baja: CCGF (RISP), RI55 (SEGP), 8TWU (BUAU) y S06C (DKUD). En `dataiku-files-2` solo existen las carpetas DKUU, RISU, SEGU y DKUF, así que no quedaron respaldos huérfanos.

### Formato de los respaldos

- **NEW (UAT y deployer):** un `.zip` por respaldo. El script exporta el bundle por API y DSS lo entrega comprimido.
- **LEGACY (PROD y COB):** una carpeta por respaldo, con varios archivos sueltos. En los nodos Automation no se pueden exportar bundles, así que el script sube los respaldos que DSS guarda descomprimidos en `/dataiku/dss_data/bundle_activation_backups/` antes de cada activación. El nombre lleva la fecha (`PerfAdminTest-2024-07-30-22-40-55`) y el contenido es la configuración del proyecto (`project_config/`).

El formato en carpeta no es un respaldo más completo. Guarda el estado previo a cada deploy, así que la versión que está activa en producción no queda en S3 hasta el siguiente deploy.

El scenario de `s3.py` sigue activo en EILW, que no entró en el CR anterior. Su último respaldo es del 28 de noviembre de 2026.

---

## 4. Decisiones y reglas acordadas

El respaldo es automático. La eliminación también, pero con un aviso previo y una ventana en la que el usuario puede proteger bundles y eliminar los demás. Si nadie entra, el borrado automático actúa al vencer el plazo.

### Calendario

| Parámetro | Valor | Variable |
| --- | --- | --- |
| Frecuencia del respaldo | Semanal, lunes 10:00 (`America/Mexico_City`) | Trigger del scenario RESPALDO |
| Retención | 180 días (6 meses) | `LC_RETENCION_DIAS` |
| Frecuencia del aviso | Cada 3 meses (enero, abril, julio, octubre) | `LC_CICLO_MESES`, `LC_CICLO_MES_INICIO` |
| Día del aviso | Primer martes del mes, 09:00 | `LC_AVISO_REGLA` |
| Ventana para gestionar | 2 días hábiles (martes 09:00 a jueves 09:00) | `LC_VENTANA_DIAS_HABILES` |
| Depuración | Al oprimir «Eliminar» o, si nadie lo hace, a las 09:00 al vencer la ventana | Calculado |

Motivo de cada regla: que nadie pierda un respaldo sin haber tenido un día laboral para protegerlo.

- **Primer martes:** fecha predecible. Se avisa el martes y se borra el jueves, lejos del fin de semana.
- **Dos días hábiles:** si un día se cae el servidor o es festivo, queda el otro. Quien termina antes oprime «Eliminar» y no espera.
- **Festivos:** no se consideran; un día hábil es de lunes a viernes. Se retiró `LC_FESTIVOS` porque exigía mantener una lista cada año y, con dos días de plazo, aporta poco.

Estas reglas solo aplican a la depuración. El respaldo semanal no las usa.

**Hora de RESPALDO:** no debe ser a las 09:00, porque a esa hora corre AVISO_DEPURACION. Los dos scenarios se excluyen entre sí y uno fallaría; si es RESPALDO, se pierde el respaldo de la semana.

**Sin candidatos no sale correo.** Si el día del aviso ningún bundle cumple la regla, el ciclo se cierra y el siguiente aviso es en el próximo ciclo.

**Si se cae el servidor**

| Momento de la caída | Qué pasa |
| --- | --- |
| A la hora del aviso | El aviso sale en la siguiente corrida, dentro del mismo mes, con el plazo completo |
| Un día dentro de la ventana | Queda el otro día para gestionar |
| A la hora del borrado automático | No se borra; se borra en la siguiente corrida |
| Durante toda la ventana | No está cubierto: al volver, la siguiente corrida borra sin tiempo de revisar. Si hace falta tiempo, se desactiva el trigger de AVISO_DEPURACION antes de que corra |

La retención y la frecuencia del aviso son parámetros independientes. Con 6 meses de retención y aviso trimestral, cada correo trae los bundles que cumplieron 6 meses durante el último trimestre. Unir ambos parámetros reduciría la vida de un respaldo a la duración del ciclo.

### Reglas de retención

Un bundle se elimina solo si cumple todas estas condiciones:

1. Se creó hace más de 180 días, según la fecha en el nombre del bundle. Si el nombre no trae fecha, se usa la de subida a S3.
2. No es la versión más reciente de su proyecto. La última versión se conserva siempre, aunque sea antigua, lo que protege a los proyectos que ya no existen en DSS.
3. No está marcado como «Conservar».
4. Estaba en la lista congelada que se avisó por correo.
5. El envío del aviso se confirmó. Si el correo falla, no se borra nada y el aviso se reenvía al siguiente día hábil.
6. No se liberó durante el ciclo en curso.
7. En el flujo NEW, el último respaldo de su proyecto no falló ni se hizo como exportación de proyecto. Se revisa al avisar y otra vez al borrar: si falla durante el plazo, sus versiones pasan al siguiente aviso.

### Conservar y liberar

- **Conservado automático:** la última versión de cada proyecto. Pierde la protección cuando llega un respaldo más nuevo.
- **Conservado manual:** lo que marca un usuario. Es permanente hasta que alguien lo libera.
- **Liberar:** el bundle vuelve a la regla normal y se elimina en el siguiente ciclo, nunca en el que está en curso.
- **En la webapp:** «Estado» indica qué pasará con cada versión y «Acción» contiene el botón para cambiarlo. Liberar la versión más reciente no la elige para «Eliminación inmediata»; eso se hace aparte, con «Descartar».
- **En bloque:** «Conservar todos» actúa sobre los candidatos. «Liberar todas» actúa sobre todo lo conservado, incluido lo que marcaron otros usuarios. Ambos piden confirmación. «Volver a conservar» deshace lo liberado en la sesión, hasta recargar la página.

### Permisos y acceso de otros grupos

| Grupo de DSS registrado en | Respaldar | Eliminar | Conservar y liberar |
| --- | --- | --- | --- |
| Ambas variables | Sí | Sí | Sí |
| Solo `LC_GRUPOS_RESPALDO` | Sí | No | Sí |
| Solo `LC_GRUPOS_DEPURACION` | No | Sí | Sí |
| Ninguna | No | No | No, solo consulta |

Para dar acceso a un grupo, por ejemplo L2 o L3, en cada servidor:

1. En *Security* del proyecto, darle solo **Read project content**. No necesita escritura: los scenarios los lanza el usuario del backend. Con escritura podría cambiar el código y las variables.
2. En *Variables*, agregar el nombre exacto del grupo sin quitar `administrators`: `"LC_GRUPOS_RESPALDO": "administrators,grupo_l2"`.
3. Reiniciar el backend de la webapp y probar con alguien del grupo.

- **Quien puede eliminar cierra el ciclo de todo el servidor.** Si se autoriza a otro grupo, debe recibir el correo de aviso y acordar con el equipo quién gestiona cada servidor.
- **No publicar la webapp en la whitelist de DSS.** Quien entrara sin sesión no podría usar los botones, porque no se le puede identificar, pero vería los respaldos sin ningún control de acceso.

### Otras decisiones

- **Respaldo de todos los proyectos:** en el flujo NEW, RESPALDO respalda siempre todos los proyectos, hayan cambiado o no, tanto por horario como a mano o con el botón de la webapp.
- **Exportación de proyecto si falla el bundle:** en el flujo NEW, si DSS no puede generar el bundle de un proyecto (por ejemplo, `DKUADMIN`: «Cannot export saved model, it has been deleted from the project»), RESPALDO sube la exportación completa del proyecto. Aplica a cualquier proyecto, sin corregirlos uno por uno y sin modificar su configuración. Solo cuenta como error si fallan las dos vías.
- **Misma nomenclatura:** la exportación de proyecto se guarda como `{fecha}.zip`, igual que un bundle. La webapp la distingue con ⚠, pero solo en el último respaldo de cada proyecto; en los anteriores hay que abrir el zip o revisar el log de la corrida.
- **Eliminación inmediata:** el botón «Eliminar» lanza AVISO_DEPURACION, solo para los grupos en `LC_GRUPOS_DEPURACION`. Al terminar se envía el correo de resultado.
  - **Con un ciclo en curso:** borra la lista avisada, salvo lo conservado o liberado, y cierra el ciclo; el borrado automático ya no actúa. Requiere que el aviso esté confirmado. No permite elegir últimas versiones, porque no venían en el aviso. Cierra el ciclo de todo el servidor: funciona porque un solo equipo gestiona los respaldos.
  - **Sin ciclo en curso:** borra sin aviso previo. El usuario puede incluir la última versión de un proyecto si la elige de forma expresa; la depuración automática nunca la elimina. Falta confirmarlo con el manager, porque omite el aviso.
- **Evidencia del usuario:** quién oprimió «Eliminar» queda en el correo de resultado, en «Última depuración» de la webapp y en la columna `ejecutado_por` del reporte (CSV y Excel). Si actuó la automatización, la webapp y el reporte dicen «Automática». Se registra el usuario de inicio de sesión en Dataiku.
- **Respaldo bajo demanda:** el botón «Ejecutar respaldo» de la webapp lanza RESPALDO para todos los proyectos del servidor, hayan cambiado o no. Está disponible en UAT, desarrollo y deployer, y deshabilitado en PROD y COB.
- **PROD y COB:** siguen compartiendo la ruta actual. Ambos respaldan, porque el resultado es idéntico, pero solo PROD depura, para evitar borrados y correos duplicados.
- **Estado en carpeta propia:** la lista congelada, los conservados y el registro de borrados viven en JSON en la carpeta `Backup_Lifecycle_State`, separada de los respaldos. Está en HDFS (`hdfs_work`) por indicación del manager. PROD y COB deben ver la misma ruta; falta confirmar si comparten HDFS.
- **Sin modo simulación:** se retiró `LC_DRY_RUN` el 29 de diciembre de 2026 para tener un solo comportamiento en todos los servidores. Los scenarios son reales desde que se instalan. La depuración automática sigue exigiendo el aviso confirmado y la ventana para conservar.
- **Servidores desconocidos:** un host fuera del mapa no respalda ni depura.
- **Scenarios:** dos, RESPALDO y AVISO_DEPURACION. Este último corre de lunes a viernes y decide cada día si avisa, depura o no hace nada, lo que resuelve los fines de semana sin depender del trigger.

---

## 5. Solución implementada

Una librería compartida, dos scenarios y la webapp adaptada sustituyen a `s3.py`. Los scenarios respaldan y depuran; la webapp ya no borra.

```
 ┌────────────────┐   ┌──────────────────┐   ┌────────────────┐        ┌────────────────────┐
 │   RESPALDO     │   │ AVISO_DEPURACION │──▶│ Correos        │ ─ ─ ─ ▶│      Webapp        │
 │   Semanal      │   │ Lun a vie, 09:00 │   │ Aviso y        │        │ Conservar/liberar  │
 │ Sube bundles   │   │ Avisa, depura    │   │ resultado      │        │ Consulta, reportes │
 └───────┬────────┘   └────┬─────────┬───┘   └────────────────┘        └─────────┬──────────┘
         │ sube            │ borra   │ congela la lista,                         │ escribe
         │                 │         │ lee conservados                           │ conservados
 ┌───────┼─────────────────┼─────────┼───────────────────────────────────────────┼──────────┐
 │       ▼                 ▼         ▼                                           ▼          │
 │  ┌──────────────────────────────────┐   ┌──────────────────────────────────────────┐    │
 │  │ Bundles del servidor             │   │ Estado compartido                        │    │
 │  │ LEGACY: PKEY/project_bundles/    │   │ lifecycle/scope/: lista congelada,       │    │
 │  │ NEW: dataiku/ENV/NICK/PKEY/*.zip │   │ conservados, borrados y reportes         │    │
 │  └──────────────────────────────────┘   └──────────────────────────────────────────┘    │
 │  Carpeta S3_Bundle_Backup_Path            Carpeta Backup_Lifecycle_State                │
 └─────────────────────────────────────────────────────────────────────────────────────────┘
```

El estado del ciclo (`lifecycle/`) vive en la carpeta `Backup_Lifecycle_State`, compartida por PROD y COB, así que lo que un usuario marca en la webapp, incluso desde COB, lo respeta la depuración de PROD.

### Componentes

| Pieza | Dónde va en DSS | Qué hace |
| --- | --- | --- |
| Librería `bundle_lifecycle` | *Libraries > python/* del proyecto DSSADMINS3BACKUPCLEANUPMANAGEMENT | Lógica común: servidores, inventario de S3, retención, calendario, respaldo y ciclo |
| Scenario RESPALDO | Paso Python con `respaldo.py` | Reemplaza a `s3.py`: mismas fuentes y mismas rutas en S3 |
| Scenario AVISO_DEPURACION | Pasos Python `aviso_depuracion.py` y `confirmar_aviso.py`, y dos pasos Send message | Cada día hábil decide si congela la lista y avisa, si depura o si no hace nada |
| Webapp | `backend.py`, `app.js`, `index.html`, `styles.css` | Secciones Depuración (una sola tabla por proyecto, con las columnas «Estado», «Acción» y «Versiones conservadas», cifras del ciclo, eliminación inmediata, Reportes y configuración con Última depuración y Configuración vigente) y Respaldos (con Bundles recientes). Botones Conservar y Liberar, por versión y en bloque |
| Correos | `lifecycle/emails/aviso.html` y `resultado.html` | Una plantilla para el aviso (plazo y totales) y otra para el resultado, con el reporte en Excel adjunto |

### Nomenclatura de los scenarios

Los scenarios se nombran en mayúsculas, con las palabras separadas por guion bajo: `NOMBRE_SCENARIO_EJEMPLO`. El nombre y el ID deben ser iguales, porque los botones de la webapp buscan el scenario por su ID.

| Scenario | Función |
| --- | --- |
| `RESPALDO` | Sube los bundles a S3 |
| `AVISO_DEPURACION` | Avisa, depura y envía el resultado |

### Scenarios retirados en TUZR (28 de diciembre de 2026)

- **«Backup pre-upgrade»** (`BACKUPPREUPGRADE`): solución temporal, sin ejecución automática. Ya no se necesita.
- **«Backup S3 Management»** (`LIMPIEZA_TRIMESTRAL_S3`): enviaba el correo de aviso de la versión anterior. No borraba nada. Lo sustituye `AVISO_DEPURACION`.

Configuración de `LIMPIEZA_TRIMESTRAL_S3` antes de retirarlo, y qué hacer con ella en `AVISO_DEPURACION`:

| Dato | Valor anterior | En `AVISO_DEPURACION` |
| --- | --- | --- |
| Run as | `mx-dku-178435-runsce` | Reutilizar. No ve todos los proyectos: RESPALDO los exporta con una API key (ver README) |
| Code env | `CodeEnv312ProjsBkp` (paso Python) | Reutilizar en los pasos Python |
| Trigger | Cada 3 meses, día 28, 23:00, desde el 28/11/2026 | Lunes a viernes, 09:00; el código decide si toca aviso |
| Zona horaria | La del servidor (`America/New_York`) | Elegir `America/Mexico_City` |
| Envío del correo | Reporter «Notificación» al terminar, sin condición | Pasos «Send message» con condición. No crear un reporter: enviaría un correo en cada corrida |
| Canal | `MailCitiAdmin (smtp)` | Reutilizar |
| Remitente y destinatario | `dl.gct.mx.dataiku.admins@imcla.lac.nsroot.net` | Reutilizar el remitente; destinatarios por definir |
| Asunto | `${server_name} - Notificación (Próxima Gestión de Limpieza de Backups S3)` | Cambiar `${server_name}` por `${lc_servidor}`: la variable anterior ya no existe |
| Mensaje | Inline, HTML, plantilla Freemarker | Igual, con `aviso.html` en el paso 2 y `resultado.html` en el paso 4 |
| Liga a la webapp | La armaba el paso Python: `https://{host}.lac.nsroot.net/webapps/DSSADMINS3BACKUPCLEANUPMANAGEMENT/{id}` | La obtiene el paso 1 automáticamente; `LC_WEBAPP_URL` solo si se quiere otra |

### Diferencias frente a `s3.py`

- No vuelve a subir lo que ya se depuró, gracias a un registro de borrados compartido.
- En el flujo NEW solo respalda los proyectos que cambiaron.
- No hay API key en el código: en el flujo NEW, RESPALDO la lee de un secreto de `mx-dku-178435-runsce` (`LC_API_KEY_SECRET`) o, si esa variable está vacía, de la variable de entorno `DSS_API_KEY`. Si se configuró el secreto y falta, falla y no respalda nada.
- Solo actúa en los seis servidores vigentes.

### Estado guardado en `Backup_Lifecycle_State`

Cada servidor guarda en `lifecycle/{scope}/` de la carpeta `Backup_Lifecycle_State`: `cycle.json` (lista congelada y último resultado), `conserved.json` (migrados), `marks_{NICK}.json` (marcas de cada servidor), `deleted.json`, `backups.json`, `projects.json` (proyectos que existen en DSS, flujo NEW), `last_backup.json`, `progress.json`, `lock_*.json`, `server_{NICK}.json` (ese servidor ya usa la carpeta) y las carpetas `runs/` y `reports/`. La primera ejecución migra a `conserved.json` lo que haya en el dataset `historical` de la webapp anterior; después el dataset ya no se lee.

**Cambio de carpeta.** La primera vez que un servidor abre `Backup_Lifecycle_State` (webapp o scenario), copia el estado que tenía en `_lifecycle/{scope}/` de `S3_Bundle_Backup_Path`, sin borrar el original. Se instala sin scenarios en ejecución.

**PROD y COB.** Si cada uno usara una carpeta distinta, PROD podría borrar lo que COB conservó. Por eso AVISO_DEPURACION se detiene con error, sin avisar ni borrar, hasta que existan los `server_*.json` de ambos. Conviene actualizarlos el mismo día.

### Sección Respaldos: de dónde sale cada dato

| Dato | Origen |
| --- | --- |
| Lista de proyectos, último respaldo, versiones y bundle | Los archivos que hay en S3 |
| Estado | `backups.json`: último intento de cada proyecto; cada intento sobrescribe el anterior |
| Resultado (historial) | `runs/*.json`: un archivo por corrida; se muestran las últimas 30 |

La tabla principal muestra los proyectos vigentes. Un proyecto borrado o recreado con otra clave aparece en el colapsable «Proyectos no vigentes en Dataiku» mientras queden sus archivos en S3 (en TUZR, `INCIDENTREPORTINGPROJECT` y `Library_Editor_Monitoring`: 19 claves en S3 con 17 proyectos). La vigencia sale de `projects.json`, que RESPALDO guarda solo si usa una API key; sin ese archivo, o en PROD y COB, todos aparecen en la tabla principal. En Depuración, sus bundles se pueden conservar o liberar, y la última versión se puede descartar para «Eliminación inmediata» (ver README).

### Restaurar un respaldo en el flujo NEW

- **✔ Respaldado:** es un bundle.
- **⚠ Respaldado como exportación de proyecto:** se importa como proyecto, no se activa como bundle. Trae la configuración, el Flow y el código, pero no los datos ni los modelos guardados. Por eso la depuración protege las versiones anteriores de ese proyecto.

### Archivos del proyecto

```
lifecycle/
├── README.md               guía de instalación, variables y endpoints
├── DOCUMENTACION.md        este documento
├── lib/bundle_lifecycle/
│   ├── config.py           servidores y variables LC_*
│   ├── inventory.py        lectura del pool de S3
│   ├── state.py            estado en Backup_Lifecycle_State
│   ├── calendar_rules.py   días hábiles y primer martes
│   ├── retention.py        regla de retención
│   ├── backup.py           respaldo LEGACY y NEW
│   └── cycle.py            aviso, ventana y depuración
├── scenarios/
│   ├── respaldo.py
│   ├── aviso_depuracion.py
│   └── confirmar_aviso.py
├── emails/                 aviso.html y resultado.html
└── tests/                  pruebas locales
```

---

## 6. Pruebas realizadas

Todas las pruebas pasaron en local, con una carpeta S3 simulada y los nombres reales de los bundles. En DSS, el 29 de diciembre de 2026 se completó en SEGU un ciclo de aviso, ventana y depuración, con los dos correos. La fecha límite se adelantó con un notebook para hacerlo el mismo día. Esa prueba y la del ciclo completo de la tabla se hicieron con la versión anterior: 1 día de plazo, con festivos y con el botón bloqueado durante el ciclo.

| Prueba | Resultado |
| --- | --- |
| Ciclo completo: aviso, ventana y depuración | El aviso salió el miércoles 6 de enero de 2027, porque el martes 5 se marcó como festivo en la prueba. Se congelaron 2 bundles, se conservó uno durante la ventana y al día hábil siguiente se borró solo el otro, con su reporte CSV |
| Botón «Eliminar» con un ciclo en curso (local, 31 de diciembre de 2026) | Borra la lista avisada, respeta lo conservado y lo liberado, y cierra el ciclo; la corrida del jueves no hace nada. Se rechaza sin aviso confirmado, con últimas versiones o si la lista cambió |
| Permisos por grupo (local, 31 de diciembre de 2026) | Las cuatro combinaciones de la sección 4 se comportan como indica la tabla; un usuario no identificado solo consulta |
| Respaldo que falla durante el plazo (local, 31 de diciembre de 2026) | No se borra nada de ese proyecto, ni en automático ni con el botón; si el respaldo se corrige antes, sí se borra |
| Regla de retención | Se conservaron la última versión de cada proyecto, lo marcado como «Conservar» y lo reciente |
| Respaldo LEGACY | Omitió lo que ya existía en S3 y no volvió a subir lo depurado |
| Detección de servidores | Un host dado de baja (CCGF) no hace nada; COB aparece sin depuración |
| Endpoints de la webapp | Respuestas correctas en consulta, conservar, liberar, consulta global (CSV y Excel) y último reporte. Un id inexistente se rechaza |
| Bundle que no se puede generar | Se sube la exportación con el mismo nombre; si también falla, el error trae las dos causas. Las versiones anteriores no se depuran |
| Carpeta de estado | Copia el estado una sola vez sin borrar el original, retoma una copia interrumpida y no depura hasta que COB usa la misma carpeta |
| RESPALDO como `runsce` (TUZR, 31 de diciembre de 2026) | Sin API key: 2 proyectos visibles, 1 subido y 1 error (`Action forbidden` en `REPORTEDEINCIDENTES`). Con una API key de administrador definida temporalmente en el paso Python: 17 proyectos respaldados. *Run as* no cambió; los permisos los da la key |
| Vistas de la webapp | Las secciones Depuración (tabla única) y Respaldos se revisaron en Chrome con una API simulada, sin errores. No se probaron en Dataiku |

---

## 7. Pendientes y próximos pasos

El código está completo. Falta validarlo en TUZR, preparar el CR y cerrar algunas confirmaciones.

### Validación en TUZR (desarrollo)

Las corridas son reales: no hay modo simulación.

**Antes de probar (31 de diciembre de 2026)**

- [ ] Quitar las variables de prueba `LC_AVISO_REGLA` y `LC_CICLO_MESES`, y también `LC_FESTIVOS` y `LC_VENTANA_DIAS_HABILES` si están definidas. Dejar `LC_RETENCION_DIAS` en 180. Con `primer_dia_habil` y ciclo de 1 mes, el aviso saldría antes del martes 5
- [ ] Actualizar la librería, la webapp y la plantilla de `ENVIAR_AVISO` sin scenarios en ejecución, y reiniciar el backend
- [ ] Confirmar que ambos triggers están activos y que la webapp muestra candidatos; sin candidatos, el martes 5 no sale correo
- [ ] Instalar la librería en *Libraries > python/*, la webapp nueva y los dos scenarios
- [ ] Crear la carpeta `Backup_Lifecycle_State` en HDFS
- [ ] Abrir la webapp y confirmar que se conserva el historial y que existe `lifecycle/UAT/SEGU/server_SEGU.json`
- [ ] Confirmar que el backend de la webapp corre en un solo proceso
- [ ] Confirmar que el usuario del backend ve todos los proyectos; si no, el detalle del bundle marcaría como «No aparece» proyectos que sí existen
- [ ] Confirmar que el usuario del backend de la webapp puede ejecutar el scenario RESPALDO
- [ ] Confirmar que los 3 integrantes del equipo están en `administrators` o en un grupo registrado en las variables; si no, solo podrán consultar
- [ ] Si L2 o L3 necesitan acceso, seguir el procedimiento de la sección 4 y confirmar qué botones ven activos
- [ ] Confirmar que `list_projects()` devuelve la fecha de modificación de cada proyecto

**Respaldo y restauración (31 de diciembre de 2026)**

- [ ] Usar «Ejecutar respaldo» y confirmar que `DKUADMIN` queda en ⚠, con 17 subidos y 0 errores
- [ ] Usar «Ejecutar respaldo» y confirmar que el historial muestra «Manual» y el usuario (prueba que `get_trigger_params()` recibe los parámetros)
- [x] Probar RESPALDO como `runsce` con una API key temporal en el paso Python (17 proyectos respaldados)
- [ ] Quitar la API key del paso Python de RESPALDO
- [ ] Configurar la API key de RESPALDO como secreto (pasos en el README) y confirmar en el log que «Proyectos visibles» coincide con el total de proyectos
- [ ] Correr RESPALDO a mano y revisar el log y `lifecycle/UAT/SEGU/last_backup.json`
- [ ] Importar el `.zip` de `DKUADMIN` con otra clave, para confirmar que se puede restaurar
- [ ] Restaurar un respaldo normal (✔), que es el caso más común

**Respaldo por horario (lunes 4 de enero de 2027, 10:00)**

- [ ] Confirmar que el trigger está en lunes 10:00, `America/Mexico_City`
- [ ] Confirmar que la corrida por horario respalda todos los proyectos y aparece como «Programado» en el historial

**Aviso (martes 5 de enero de 2027)**

- [ ] Revisar en el Preview de `aviso.html` y `resultado.html` que se muestren las variables `lc_*`
- [ ] Confirmar la sintaxis de la condición en los pasos Send message y en `confirmar_aviso.py`
- [ ] Provocar una falla del correo y confirmar que `confirmar_aviso.py` no corre y que el botón «Eliminar» queda bloqueado. Usar un canal inválido antes de las 09:00
- [ ] Corregir el canal, correr AVISO_DEPURACION a mano y confirmar que el aviso llega con plazo al jueves 7
- [ ] Durante la ventana, conservar al menos 2 bundles de la lista y liberar uno que ya estuviera conservado. No oprimir «Eliminar», para probar el borrado automático
- [ ] Confirmar que la webapp registra el usuario real al conservar y que corresponde al SOEID

**Depuración automática (jueves 7 de enero de 2027, 09:00)**

- [ ] Confirmar que la depuración automática no borra los conservados ni el liberado
- [ ] Confirmar que el code env del paso 1 tiene `openpyxl` y que el correo de resultado llega con el Excel adjunto

**Botón «Eliminar» durante el ciclo (después del jueves 7)**

- [ ] Liberar 2 bundles prescindibles, usar `reiniciar` en `notebook_prueba_mismo_dia.py` y correr AVISO_DEPURACION para enviar otro aviso. Revisar la lista: todo lo que no se conserve se borra
- [ ] Conservar uno y oprimir «Eliminar». Confirmar que solo se borra lo demás, que llega el correo con el usuario y que el ciclo queda cerrado
- [ ] El siguiente día hábil, confirmar que el scenario no hace nada

**Botón «Eliminar» sin ciclo en curso**

- [ ] Con un bundle prescindible de más de 180 días, oprimir «Eliminar» y confirmar que llega el correo de resultado
- [ ] Elegir con «Descartar» la última versión de un proyecto prescindible, eliminarla y confirmar que el siguiente RESPALDO crea una nueva

**Al terminar**

- [ ] Cuando todo funcione, retirar `_lifecycle/` de `S3_Bundle_Backup_Path`
- [ ] Borrar el dataset `historical` solo cuando exista `conserved.json` en la carpeta nueva

**Ya completado**

- [x] Completar un ciclo de aviso, ventana y depuración (SEGU, 29 de diciembre de 2026)

**PROD y COB (no dependen de TUZR)**

- [ ] Confirmar si PROD y COB comparten HDFS; si no, definir cómo comparten conservados y borrados antes del CR
- [ ] Revisar si COB tiene conservados en su dataset `historical`: solo se migra el de PROD
- [ ] Probar en Automation si `get_export_stream()` permite respaldar la versión activa de PROD y COB

### Preparación del CR

- [ ] Alcance: AFU8, JVPI, EILW, COXA, G004 y TUZR (en EILW, primera instalación de la webapp)
- [ ] Desactivar el scenario de `s3.py` en EILW, que correría el 28 de febrero de 2027
- [ ] Configurar *Run as* con `mx-dku-178435-runsce` en ambos scenarios
- [ ] Obtener la autorización de la API key de administrador de RESPALDO
- [ ] En EILW, COXA, G004 y TUZR, crear una API key distinta por servidor, guardarla como secreto de `runsce` y definir `LC_API_KEY_SECRET` (pasos en el README)
- [ ] Confirmar que `LC_RETENCION_DIAS` sea 180 o no esté definida en cada servidor antes de activar los triggers
- [ ] Definir los destinatarios del aviso

### Confirmaciones con el manager

- [ ] Validar el calendario: respaldo semanal y aviso trimestral el primer martes, con 2 días hábiles de plazo
- [ ] Confirmar el mes de inicio del ciclo trimestral (supuesto actual: enero, abril, julio, octubre)
- [ ] Definir quién recibe el aviso
- [ ] Decidir si el primer ciclo, que traerá todo lo acumulado, lleva una ventana más amplia

### Seguridad

- [ ] Revocar la API key que estaba escrita en `s3.py`. También está en `p8/dataiku/data_gate/backend.py` y en el historial de git: actualizar antes lo que la use
- [ ] Confirmar que la conexión de TUZR volvió a su bucket original

### Mejoras posibles a futuro

- Respaldar también la versión activa en producción, a partir de los bundles importados en Automation
- Revisar de forma periódica los conservados manuales, para que no se acumulen
