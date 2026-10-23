# Server Dashboard (Ubuntu)

---
En la Mac

```bash
ssh -p 2026 -L 8080:127.0.0.1:8080 adminmzt@187.141.201.50
```
Entra a <http://localhost:8080> con `admin` (ver login.md)
 
 ---
 
Panel web ligero para vigilar los recursos de un servidor Ubuntu y administrar sus usuarios.
Un solo proceso Python (FastAPI + psutil), sin base de datos externa y sin dependencias de CDN: funciona sin salida a Internet.

| Pestaña | Qué hace |
|---|---|
| **Recursos** | CPU total y por núcleo, carga, RAM, swap, discos, tráfico de red, temperaturas, uptime y top 8 procesos. Se refresca cada 2 s. |
| **Discos** | Inventario de los discos físicos: modelo, tipo (SSD/HDD), capacidad, particiones, **espacio total, usado y libre** por sistema de archivos, y estado de los **arrays RAID** (`/proc/mdstat`: nivel, discos caídos, reconstrucción en curso). |
| **Espacio** | Tamaño total del home de cada usuario de `/raid1/users/` (lista ordenada de mayor a menor) y, al hacer clic en uno, un **explorador gráfico** con barras de tamaño por carpeta para entrar, seleccionar y **eliminar** y así liberar espacio. |
| **Usuarios** | Crear, cambiar contraseña, dar/quitar `sudo`, bloquear/desbloquear (cierra sesiones activas) y eliminar (con o sin home). Detalle por usuario: grupos y claves SSH. |
| **Grupos** | Crear y eliminar grupos. La pertenencia se edita desde el detalle de cada usuario. |
| **Historial** | CPU, memoria, red y disco `/` de la última hora, 6 h, 24 h o 7 días (SQLite, una muestra cada 10 s). |

> Instalación, configuración y operación: [INSTALL.md](INSTALL.md).

## Guía del dashboard (cómo leerlo)

Todo se actualiza solo; la barra superior muestra **en vivo** (verde) o **sin conexión** (rojo, si el túnel o el servicio caen). Los colores siguen una regla fija: **verde** menos de 65 %, **naranja** 65–85 %, **rojo** más de 85 %.

### Recursos
- **CPU:** porcentaje de uso global. «Núcleos» muestra cada uno; un solo núcleo al 100 % con el resto libre suele ser un proceso que no se reparte.
- **Carga (`load`)**, tres números: promedio de procesos activos o esperando en el último 1, 5 y 15 minutos. Compáralos con tu número de núcleos: carga igual al número de núcleos = CPU saturada. Alta carga con CPU baja suele indicar procesos esperando disco (útil si el RAID va lento).
- **Memoria:** «usada» = total − *disponible*; **no** cuenta la caché de disco, que Linux libera cuando hace falta (es el mismo criterio que `free -h` en la columna *used*). Que la RAM «parezca llena» en `top` no es un problema; preocúpate si esta cifra sube mucho **y** el swap crece.
- **Swap:** si está en uso sostenido, el servidor se está quedando sin RAM.
- **Red:** velocidad de entrada (↓) y salida (↑) en bytes por segundo, sumando todas las interfaces.
- **Procesos:** los 8 con más CPU. La primera lectura tras abrir la página puede mostrar 0 %; se corrige en el siguiente refresco.
- **Temperatura:** solo aparece si el servidor expone sensores (en máquinas virtuales no).

### Discos
- Una tarjeta por disco físico, con sus particiones y, debajo, cuánto está **usado y libre** de cada sistema de archivos montado. Arriba, el total sumando cada sistema de archivos una sola vez (un RAID no se cuenta doble).
- **Arrays RAID:** `disco OK` / `disco caído` por cada miembro (equivale al `[UU]` / `[_U]` de `/proc/mdstat`). **DEGRADADO** en rojo = el array sigue funcionando pero sin redundancia: hay que reemplazar el disco. Si ves «resync/recovery X %», se está reconstruyendo.

### Espacio
- Lista cada carpeta de `/raid1/users/` con su tamaño total (espacio **real** ocupado en disco, como `du`). Haz **clic** en una fila para abrir su contenido en el explorador de abajo.
- **Explorador:** cada elemento muestra su tamaño y qué porcentaje de la carpeta actual representa. Clic en una carpeta para entrar; las migas de pan arriba y «↑ subir» para volver. Las filas en gris son rutas protegidas (no se pueden borrar desde el panel).
- **Cuotas:** cada home muestra su uso frente a sus límites (blando y duro). Con el uso por encima del blando, la cifra aparece en naranja. Los límites se configuran en INSTALL.md (sección Cuotas de disco).
- Para borrar: marca las casillas → **Eliminar seleccionados** → revisa la lista y el espacio a liberar → confirma. Es **definitivo** (no hay papelera).

### Usuarios
- **Estado:** `en línea` = tiene una sesión abierta ahora; `sudo` = pertenece al grupo sudo; `bloqueado` = no puede entrar.
- **Bloquear** invalida su contraseña, caduca la cuenta (así tampoco entra con clave SSH) y cierra sus sesiones interactivas (shells y SSH). Los programas que ya estaban en segundo plano (`nohup`, etc.) siguen corriendo. **Desbloquear** revierte el bloqueo de la cuenta. Sus archivos no se tocan.
- **Eliminar** no deja borrar a alguien con sesión activa: bloquéalo antes. Te pregunta si borrar también su home.
- **Detalle:** marca o desmarca los grupos del usuario (su grupo primario no se puede quitar) y gestiona sus **claves SSH** autorizadas: pega la clave pública completa (`ssh-ed25519 AAAA… comentario`) para añadirla.

### Grupos
Crear y eliminar grupos (solo los normales, más `sudo` y `docker`). Un grupo que es primario de algún usuario no se puede eliminar. Los miembros se asignan desde el detalle de cada usuario.

### Historial
Gráficas de CPU, memoria, red, disco `/` y **disco `/raid1`** de 1 h, 6 h, 24 h o 7 d (una muestra cada 10 s; en rangos largos se promedian). Sirve para responder «¿qué pasó anoche?» o ver tendencias. Se guarda 7 días y no se pierde al reiniciar el servicio.

### Recetas rápidas
| Quiero… | Hago… |
|---|---|
| Saber quién está llenando el RAID | **Espacio** → la primera fila → clic (el explorador ya ordena de mayor a menor) |
| Comprobar la salud del RAID | **Discos** → tarjeta «Arrays RAID» |
| Dar acceso con clave SSH a alguien | **Usuarios** → Detalle → pegar clave pública |
| Cortar el acceso a alguien sin borrarlo | **Usuarios** → Bloquear |
| Ver si el servidor anda justo de recursos | **Recursos** (ahora) o **Historial** (tendencia) |

**Aviso de llenado:** en la cabecera aparece un aviso cuando `/raid1` supera el 90 % (naranja) o el 95 % (rojo). Solo se ve con el panel abierto.

## Liberar espacio desde el panel

1. Pestaña **Discos**: localiza qué sistema de archivos está lleno y comprueba que el RAID no esté degradado.
2. Pestaña **Espacio**: la primera vez mide sola el home de cada carpeta de `/raid1/users/` y muestra el espacio libre del RAID. Los tamaños aparecen conforme se calculan (3 `du` en paralelo, con `nice` e `ionice` bajos para no molestar a los usuarios) y se guardan: la siguiente vez que abras la pestaña se ven al instante. **Recalcular** los actualiza.
3. **Haz clic en un usuario** para ver su contenido. El explorador mide cada subcarpeta con `du`; en carpetas muy grandes puede tardar hasta 3 minutos, y si no termina te pide entrar en una subcarpeta.
4. Marca lo que sobra y pulsa **Eliminar seleccionados**. Verás la lista y el espacio que se liberará, y debes confirmar que es irreversible. **No hay papelera.** Tras borrar se vuelve a medir solo el home afectado.

Notas:
- Un archivo que sigue abierto por un proceso no libera espacio hasta que ese proceso lo cierre (`sudo lsof +L1`).
- El borrado queda registrado en el journal: `sudo journalctl -u biobacter-dashboard | grep fs.delete`.
- El panel **no** puede borrar: `/`, puntos de montaje, `/home`, `/raid1/users` ni la carpeta home de cada usuario (usa Usuarios → Eliminar), `/bin /boot /dev /etc /lib* /proc /root /run /sbin /sys /usr /snap /var/lib` ni su propia carpeta. Tampoco se puede borrar **ninguna carpeta que contenga una de esas rutas**: por ejemplo `/var` (contiene `/var/lib`), `/opt` (contiene el panel) o `/raid1` (contiene los homes).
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
- **Borrar archivos es la acción más destructiva del panel**: opera como root sobre cualquier ruta no protegida. Revisa siempre la lista de confirmación.
- Cuidado al bloquearte a ti mismo: no bloquees ni quites `sudo` a `adminmzt` mientras no tengas otra vía de entrada.

## API

Todas las rutas piden autenticación Basic. Las que no son `GET` exigen además `X-Requested-With: dashboard`.

| Método y ruta | Descripción |
|---|---|
| `GET /api/stats` | Instantánea de recursos |
| `GET /api/history?range=1h\|6h\|24h\|7d` | Serie histórica |
| `GET /api/users` · `POST /api/users` | Listar · crear (`name`, `password`, `sudo`) |
| `DELETE /api/users/{u}?remove_home=true` | Eliminar |
| `POST /api/users/{u}/password` | Cambiar contraseña |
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

Ver la tabla de [INSTALL.md](INSTALL.md#problemas).

## Estructura

```
INSTALL.md                     instalación y operación
app.py                         API + sampler del historial
static/index.html              interfaz (HTML/CSS/JS sin dependencias)
requirements.txt               fastapi, uvicorn, psutil
biobacter-dashboard.service    unidad systemd
```
