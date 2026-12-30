# Server Dashboard (Ubuntu)

Versión 1.2.0 · [CHANGELOG](CHANGELOG.md) · Licencia MIT

---
En tu equipo

```bash
ssh -p 2026 -L 8080:127.0.0.1:8080 bruno@187.141.201.50
```
Entra a <http://localhost:8080> con `admin` y la contraseña de `/etc/server-dashboard.env`.

Para actualizar el servidor desde tu equipo: `deploy/deploy.sh` (sube, copia a `/opt/server-dashboard` y reinicia; `--pip` reinstala dependencias).
 
 ---
 
Panel web ligero para vigilar los recursos de un servidor Ubuntu y administrar sus usuarios. Junto al nombre del servidor muestra la versión de Ubuntu, el kernel, los hilos y la RAM.
Un solo proceso Python (FastAPI + psutil), sin base de datos externa y sin dependencias de CDN: funciona sin salida a Internet.

| Pestaña | Qué hace |
|---|---|
| **Recursos** | CPU total y por núcleo (cuadrícula compacta, pensada para muchos núcleos), carga, RAM, swap, discos, tráfico de red, temperaturas, uptime y top 8 procesos de usuarios (con opción de incluir root y sistema). Se refresca cada 2 s. |
| **Discos** | Inventario de los discos físicos, con el **punto de montaje** (`/`, `/boot`…) como título de cada tarjeta: modelo, tipo (SSD/HDD), capacidad, particiones, **espacio total, usado y libre** por sistema de archivos, y estado de los **arrays RAID** (`/proc/mdstat`: nivel, discos caídos, reconstrucción en curso). |
| **Espacio** | Tamaño total del home de cada usuario de `DASH_USERS_ROOT` (lista ordenada de mayor a menor) y, al hacer clic en uno, un **explorador gráfico** con barras de tamaño por carpeta para entrar, seleccionar y **eliminar** y así liberar espacio. |
| **Usuarios** | Crear, buscar, filtrar y ordenar (por nombre, UID, último acceso o procesos), ver quién lleva tiempo sin conectarse y eliminar (con o sin home). El **Detalle** de cada usuario reúne y permite editar todos sus datos: nombre completo, shell, sudo, bloqueo, contraseña, expiración de la cuenta, cuota, grupos y claves SSH. |
| **Grupos** | Crear y eliminar grupos, con buscador y filtros para acortar la lista. La pertenencia se edita desde el detalle de cada usuario. |
| **Seguridad** | Intentos de entrada por SSH (por hora, por IP y por usuario) y últimos accesos correctos; ajustes de SSH con botón para corregirlos; avisos sobre cuentas (sin contraseña, inactivas, claves débiles, sudo sin contraseña); firewall (ufw) y puertos abiertos; bloqueo de IPs con fail2ban; actualizaciones pendientes y automáticas; y la seguridad del propio panel. Si falta fail2ban, ufw o unattended-upgrades, ofrece instalarlos. |
| **Historial** | CPU, memoria, red y disco `/` de la última hora, 6 h, 24 h o 7 días (SQLite, una muestra cada 10 s). |

> Instalación, configuración y operación: [INSTALL.md](docs/INSTALL.md).

## Guía del dashboard (cómo leerlo)

Todo se actualiza solo; la barra superior muestra **en vivo** (verde) o **sin conexión** (rojo, si el túnel o el servicio caen). Los colores siguen una regla fija: **verde** menos de 65 %, **naranja** 65–85 %, **rojo** más de 85 %.

### Recursos
- **CPU:** porcentaje de uso global. «Núcleos» muestra una celda por núcleo, coloreada según su uso, con un resumen (media, máximo y cuántos pasan del 80 %); pasa el cursor sobre una celda para ver su porcentaje. Un solo núcleo al 100 % con el resto libre suele ser un proceso que no se reparte.
- **Carga (`load`)**, tres números: promedio de procesos activos o esperando en el último 1, 5 y 15 minutos. Compáralos con tu número de núcleos: carga igual al número de núcleos = CPU saturada. Alta carga con CPU baja suele indicar procesos esperando disco (útil si el RAID va lento).
- **Memoria:** «usada» = total − *disponible*; **no** cuenta la caché de disco, que Linux libera cuando hace falta (es el mismo criterio que `free -h` en la columna *used*). Que la RAM «parezca llena» en `top` no es un problema; preocúpate si esta cifra sube mucho **y** el swap crece.
- **Swap:** si está en uso sostenido, el servidor se está quedando sin RAM.
- **Red:** velocidad de entrada (↓) y salida (↑) en bytes por segundo, sumando todas las interfaces.
- **Procesos:** los 8 con más CPU **de usuarios creados** (UID 1000–65533). Marca «incluir root y sistema» para ver todos. La primera lectura tras abrir la página puede mostrar 0 %; se corrige en el siguiente refresco.
- **Temperatura:** solo aparece si el servidor expone sensores (en máquinas virtuales no).

### Discos
- Una tarjeta por disco físico: arriba, en grande, su punto de montaje y debajo `/dev/…`; luego sus particiones y, debajo, cuánto está **usado y libre** de cada sistema de archivos montado. Arriba, el total sumando cada sistema de archivos una sola vez (un RAID no se cuenta doble).
- **Arrays RAID:** `disco OK` / `disco caído` por cada miembro (equivale al `[UU]` / `[_U]` de `/proc/mdstat`). **DEGRADADO** en rojo = el array sigue funcionando pero sin redundancia: hay que reemplazar el disco. Si ves «resync/recovery X %», se está reconstruyendo.

### Espacio
- Lista cada carpeta de `DASH_USERS_ROOT` con su tamaño total (espacio **real** ocupado en disco, como `du`). Haz **clic** en una fila para abrir su contenido en el explorador de abajo.
- **Explorador:** cada elemento muestra su tamaño y qué porcentaje de la carpeta actual representa. Clic en una carpeta para entrar; las migas de pan arriba y «↑ subir» para volver. Las filas en gris son rutas protegidas (no se pueden borrar desde el panel).
- **Cuotas:** cada home muestra su uso frente a sus límites (blando y duro). Con el uso por encima del blando, la cifra aparece en naranja. Los límites se configuran en INSTALL.md (sección Cuotas de disco).
- Para borrar: marca las casillas → **Eliminar seleccionados** → revisa la lista y el espacio a liberar → confirma. Es **definitivo** (no hay papelera).

### Usuarios
- **Tabla:** usuario (con su nombre completo debajo), UID, estado, último acceso y home; el buscador también encuentra por nombre completo. El nombre es clicable y abre el **Detalle** (igual que el botón *Detalle*); el home abre un diálogo con su contenido, útil para decidir si la cuenta se puede borrar.
- **Estado:** `en línea` = tiene una sesión abierta ahora; `sudo` = pertenece al grupo sudo; `bloqueado` = no puede entrar; `N proc.` = procesos en ejecución.
- **Último acceso:** sale de `/var/log/lastlog` (solo inicios de sesión; `nunca` si no hay registro). Si lleva más de 30 días sin entrar pero tiene procesos corriendo (`nohup`, `screen`, Jupyter…), aparece **activo sin login**.
- **Buscar, filtrar y ordenar:** buscador por nombre; filtros «sin acceso > 30 días / 90 días / 6 meses / 1 año», «nunca han entrado», «inactivos sin procesos», «en línea» y «con procesos activos»; orden A–Z, Z–A, último acceso (más antiguo o más reciente), UID y más procesos.
- **Eliminar** no deja borrar a alguien con sesión activa: bloquéalo antes. Te muestra el home y pregunta si borrarlo también (casilla desmarcada por defecto). Si `userdel -r` no lo borra, el panel lo borra él mismo cuando está directamente dentro de `DASH_USERS_ROOT` o `/home`, y el aviso indica si el home se borró o no.
- **Detalle** (clic en el nombre o en *Detalle*), en cuatro paneles:
  - **Datos personales:** los cinco subcampos GECOS, editables con un solo botón: nombre completo, oficina, teléfono de trabajo, teléfono de casa y «Otros» (laboratorio, puesto…). Sin comas ni dos puntos (las comas solo se aceptan en «Otros»).
  - **Correo:** se guarda aparte (en el SQLite del panel, no en `/etc/passwd`) para usarlo en avisos; el buscador también lo encuentra. **Enviar prueba** manda un correo de prueba al guardado; requiere configurar SMTP (`DASH_SMTP_*`, ver INSTALL.md). Al eliminar al usuario se borra su correo.
  - **Acceso:** estado con **Bloquear / Desbloquear**, UID/GID, fecha de creación del home, shell (editable; solo shells de `/etc/shells`, `nologin` o `false`), último acceso, procesos y casilla **sudo**. Bloquear invalida su contraseña, caduca la cuenta (así tampoco entra con clave SSH) y cierra sus sesiones interactivas; los programas en segundo plano siguen corriendo y sus archivos no se tocan.
  - **Seguridad:** una **bandera de fortaleza**: 🟢 *Segura* (se fijó desde el panel y cumplía la política del servidor), 🔴 *Insegura* (incumplía la política al fijarla, hash débil MD5/DES, contraseña vacía o caducada) o gris *Sin verificar* (se cambió fuera del panel: el panel no ve contraseñas, solo su hash, así que no puede juzgarla; cámbiala desde aquí para verificarla). Además: fecha del último cambio de contraseña, **Cambiar** contraseña (el diálogo muestra la **política de contraseñas del servidor** y avisa en vivo si la nueva no la cumple; puedes guardarla igualmente tras confirmar, salvo que el servidor use `enforce_for_root`: entonces se bloquea, porque PAM la rechazaría; también revisa `reject_username` y `gecoscheck`), cuándo expira y **fecha de expiración de la cuenta** (vacía = nunca caduca; con la cuenta bloqueada no se puede cambiar).
  - **Almacenamiento:** home, tamaño (según la última medición de Espacio) y **cuota** con barra de uso y límites blando y duro editables.
  - Debajo, los **grupos** (píldoras marcables; el primario no se puede quitar) y las **claves SSH** autorizadas: pega la clave pública completa (`ssh-ed25519 AAAA… comentario`) para añadirla.

### Grupos
Crear y eliminar grupos (solo los normales, más `sudo` y `docker`). Un grupo que es primario de algún usuario no se puede eliminar. Los miembros se asignan desde el detalle de cada usuario. La lista tiene buscador (por grupo o miembro) y casillas para mostrar los grupos del sistema y solo los que tienen miembros.

### Historial
Gráficas de CPU, memoria, red, disco `/` y **disco de datos** (el montaje de `DASH_USERS_ROOT`) de 1 h, 6 h, 24 h o 7 d (una muestra cada 10 s; en rangos largos se promedian). Sirve para responder «¿qué pasó anoche?» o ver tendencias. Se guarda 7 días y no se pierde al reiniciar el servicio.

### Seguridad
Arriba, seis tarjetas resumen el estado: **verde** bien, **naranja** revisar, **rojo** riesgo. Debajo, cada bloque explica qué mira y ofrece la acción para corregirlo; toda acción pide confirmación.
- **Accesos SSH:** se lee el registro de SSH de los últimos 7 días (se relee cada 5 min o con «Actualizar ahora»). Que haya intentos fallidos es normal en un servidor con SSH abierto a Internet: son robots. Fíjate en los usuarios marcados **cuenta real** (están probando contraseñas contra una cuenta que existe) y en los accesos correctos con **IP nueva** (primera vez que ese usuario entra desde esa IP).
- **Configuración SSH:** compara la configuración real (`sshd -T`) con la recomendada. «Poner…» guarda el cambio en `/etc/ssh/sshd_config.d/00-server-dashboard.conf`, lo valida con `sshd -t` y lo deshace solo si falla; «Deshacer» vuelve al valor del sistema. Las sesiones abiertas no se cortan. Antes de desactivar las contraseñas, el diálogo lista quién entró con contraseña en la última semana y quién no tiene clave SSH.
- **fail2ban:** bloquea la IP que falla 5 veces en 10 min. La duración se elige en el propio bloque: por defecto 1 h que se multiplica ×24 en cada reincidencia (hasta 4 semanas); también 1 h, 1 día, 1 semana o permanente. Desde la tabla de IPs puedes marcar una, varias o **todas** (casilla de la cabecera o «Seleccionar todas») y bloquearlas de una vez, cada una por separado o por su **rango /24** (IPv6 /64). También puedes escribir una IP, un rango CIDR (`203.0.113.0/24`) o `inicio-fin` en el formulario de fail2ban. El panel no bloquea rangos que incluyan IPs con accesos correctos ni la tuya, ni más amplios que /16; un rango se desbloquea con su ✕.
- **Cuentas:** cuentas sin contraseña, con hash antiguo, abiertas y sin entrar desde hace más de 90 días, claves RSA de menos de 2048 bits, la misma clave en varias cuentas, reglas `NOPASSWD` de sudo, miembros de `docker`, y root con claves SSH.
- **Firewall:** «Activar firewall» deja siempre abierto el puerto de SSH y pregunta qué otros programas expuestos (RStudio, Jupyter, web…) deben seguir accesibles. Docker publica sus puertos saltándose ufw.
- **Actualizaciones:** pendientes, con las de seguridad en rojo; aviso si falta reiniciar (el panel no reinicia: hazlo con `sudo reboot` cuando nadie tenga trabajos corriendo). Las instalaciones corren en segundo plano y su salida aparece arriba.
- **Panel:** que solo escuche en 127.0.0.1, que `/etc/server-dashboard.env` no sea legible por otros usuarios y cuántas contraseñas incorrectas ha recibido. Tras 10 fallos en 5 min, el panel rechaza todo durante 5 min.

### Recetas rápidas
| Quiero… | Hago… |
|---|---|
| Saber quién está llenando el RAID | **Espacio** → la primera fila → clic (el explorador ya ordena de mayor a menor) |
| Comprobar la salud del RAID | **Discos** → tarjeta «Arrays RAID» |
| Dar acceso con clave SSH a alguien | **Usuarios** → clic en el nombre → pegar clave pública |
| Saber si me están atacando por SSH | **Seguridad** → tarjeta «Intentos SSH fallidos» y tabla de usuarios: preocúpate si aparecen cuentas reales |
| Endurecer un servidor recién instalado | **Seguridad** → instalar fail2ban, activar actualizaciones automáticas, corregir lo naranja/rojo de SSH y activar el firewall |
| Encontrar cuentas que ya no se usan | **Usuarios** → filtro «Sin acceso > 90 días» o «Inactivos sin procesos» |
| Poner fecha de caducidad a una cuenta | **Usuarios** → Detalle → Seguridad → Cuenta expira |
| Cortar el acceso a alguien sin borrarlo | **Usuarios** → clic en el nombre → Bloquear |
| Ver si el servidor anda justo de recursos | **Recursos** (ahora) o **Historial** (tendencia) |

**Aviso de llenado:** en la cabecera aparece un aviso cuando el disco de datos supera el 90 % (naranja) o el 95 % (rojo). Solo se ve con el panel abierto.

## Liberar espacio desde el panel

1. Pestaña **Discos**: localiza qué sistema de archivos está lleno y comprueba que el RAID no esté degradado.
2. Pestaña **Espacio**: la primera vez mide sola el home de cada carpeta de `DASH_USERS_ROOT` y muestra el espacio libre del disco de datos. Los tamaños aparecen conforme se calculan (3 `du` en paralelo, con `nice` e `ionice` bajos para no molestar a los usuarios) y se guardan: la siguiente vez que abras la pestaña se ven al instante. **Recalcular** los actualiza.
3. **Haz clic en un usuario** para ver su contenido. El explorador mide cada subcarpeta con `du`; en carpetas muy grandes puede tardar hasta 3 minutos, y si no termina te pide entrar en una subcarpeta.
4. Marca lo que sobra y pulsa **Eliminar seleccionados**. Verás la lista y el espacio que se liberará, y debes confirmar que es irreversible. **No hay papelera.** Tras borrar se vuelve a medir solo el home afectado.

Notas:
- Un archivo que sigue abierto por un proceso no libera espacio hasta que ese proceso lo cierre (`sudo lsof +L1`).
- El borrado queda registrado en el journal: `sudo journalctl -u biobacter-dashboard | grep fs.delete`.
- El panel **no** puede borrar: `/`, puntos de montaje, `/home`, `DASH_USERS_ROOT` ni la carpeta home de cada usuario (usa Usuarios → Eliminar), `/bin /boot /dev /etc /lib* /proc /root /run /sbin /sys /usr /snap /var/lib` ni su propia carpeta. Tampoco se puede borrar **ninguna carpeta que contenga una de esas rutas**: por ejemplo `/var` (contiene `/var/lib`), `/opt` (contiene el panel) o `/raid1` (contiene los homes).
- Sí se puede borrar *dentro* de los homes y dentro de carpetas como `/var/log`, `/tmp`, `/srv`, `/mnt`, `/media` u `/opt/otra-app`, siempre que no contengan rutas protegidas.
- El borrado trabaja con descriptores de archivo y `O_NOFOLLOW`: ni un enlace simbólico ni un cambio de carpeta a mitad de operación puede desviarlo fuera de la ruta elegida, y no cruza a otros sistemas de archivos.

## Seguridad

- **Corre como root.** Quien entre al panel puede crear usuarios con `sudo`, así que trátalo como una sesión de root.
- Escucha solo en loopback; accede siempre por túnel SSH. No cambies `DASH_HOST` a `0.0.0.0` sin poner antes HTTPS (Caddy o nginx con TLS) y un firewall (`ufw`) delante.
- Usa una contraseña larga y aleatoria. La autenticación es HTTP Basic y no limita intentos fallidos; en loopback con túnel esto es aceptable, expuesto a Internet no.
- Las escrituras exigen la cabecera `X-Requested-With: dashboard` (protección contra CSRF).
- Los nombres de usuario y grupo se validan con `^[a-z_][a-z0-9_-]{0,31}$` y los comandos se lanzan sin shell.
- Solo se pueden modificar usuarios con UID 1000–65533 y grupos con GID 1000 o más, más `sudo` y `docker`. `root` y las cuentas de sistema quedan fuera.
- No se puede eliminar a un usuario con sesión activa: bloquéalo primero.
- Las claves SSH se leen y escriben con los permisos del propio usuario (`runuser`), para que un enlace simbólico en su home no engañe a root. Las claves con opciones delante, como `command="..."`, no se muestran en el panel pero se conservan.
- **Contraseñas:** el panel nunca las ve ni las guarda. Al fijarlas, solo registra si cumplían la política del servidor y una huella (SHA-256) del hash, en la tabla `pwaudit` del SQLite. Si el hash cambia (p. ej. alguien usó `passwd`), la bandera de fortaleza vuelve a «sin verificar».
- **Correos y datos personales** se guardan en el SQLite del panel (tablas `emails` y `pwaudit`), no en `/etc/passwd`. Al eliminar un usuario, sus filas se borran.
- **Borrar archivos es la acción más destructiva del panel**: opera como root sobre cualquier ruta no protegida. Revisa siempre la lista de confirmación.
- Cuidado al bloquearte a ti mismo: no bloquees ni quites `sudo` a la cuenta con la que entras por SSH mientras no tengas otra vía de entrada.

## API

Todas las rutas piden autenticación Basic. Las que no son `GET` exigen además `X-Requested-With: dashboard`.

| Método y ruta | Descripción |
|---|---|
| `GET /api/stats[?all_procs=true]` | Instantánea de recursos (procesos solo de usuarios salvo `all_procs`) y datos del sistema |
| `GET /api/history?range=1h\|6h\|24h\|7d` | Serie histórica |
| `GET /api/users` · `POST /api/users` | Listar (con shell, último acceso y procesos) · crear (`name`, `password`, `sudo`) |
| `DELETE /api/users/{u}?remove_home=true` | Eliminar |
| `GET /api/users/{u}/info` | Datos de la cuenta: nombre completo, datos GECOS, GID, grupo principal, fecha de creación, contraseña y expiración |
| `GET /api/password-policy` | Política de contraseñas del servidor (`pwquality.conf` y opciones de `pam_pwquality`) |
| `POST /api/users/{u}/password` | Cambiar contraseña |
| `POST /api/users/{u}/gecos` | Datos personales (`fullname`, `room`, `work_phone`, `home_phone`, `other`) |
| `POST /api/users/{u}/email` · `/email/test` | Guardar correo (`email`, vacío lo borra) · enviar correo de prueba |
| `POST /api/users/{u}/shell` | Cambiar shell (`shell`) |
| `POST /api/users/{u}/expire` | Fecha de expiración de la cuenta (`date` ISO; vacía = nunca) |
| `POST /api/users/{u}/lock` · `/unlock` | Bloquear · desbloquear |
| `POST /api/users/{u}/sudo/on\|off` | Dar o quitar sudo |
| `GET/POST/DELETE /api/users/{u}/keys` | Claves SSH (`DELETE ?fp=SHA256:...`) |
| `GET /api/disks` | Discos, particiones, uso y RAID |
| `GET /api/homes` · `POST /api/homes/refresh` · `POST /api/homes/{u}/refresh` | Tamaños de los homes · re-medir todos · re-medir uno |
| `GET /api/fs/list?path=` | Contenido de una carpeta con tamaños |
| `GET /api/quotas` | Estado de las cuotas y uso/límites por usuario |
| `POST /api/users/{u}/quota` | Cambiar límites (`soft_gb`, `hard_gb`) |
| `POST /api/quotas/default` | Aplicar los límites por defecto a todos los usuarios normales |
| `POST /api/fs/delete` | Elimina rutas (`paths`, máx. 200) |
| `GET /api/groups` · `POST /api/groups` | Listar · crear |
| `DELETE /api/groups/{g}` | Eliminar grupo |
| `POST/DELETE /api/groups/{g}/members/{u}` | Añadir · quitar miembro |

## Solución de problemas

Ver la tabla de [INSTALL.md](docs/INSTALL.md#problemas).

## Estructura

```
docs/INSTALL.md                instalación y operación
docs/Cuotas.md                 guía de cuotas de disco
deploy/deploy.sh               sube, copia y reinicia el servicio (desde tu equipo)
deploy/install.sh              instala o actualiza en el servidor
app.py                         API + sampler del historial
static/index.html              interfaz (HTML/CSS/JS sin dependencias)
requirements.txt               fastapi, uvicorn, psutil
deploy/biobacter-dashboard.service  unidad systemd
```
