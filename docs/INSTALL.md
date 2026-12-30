# Instalación y operación

Qué hace el dashboard y cómo se usa: [README.md](../README.md).

## Cómo queda montado

| Pieza | Dónde |
|---|---|
| Código y venv | `/opt/server-dashboard/` |
| Servicio systemd | `biobacter-dashboard.service`, corre como **root** (necesario para `useradd`, `usermod`, `chpasswd` y borrar archivos de otros usuarios) |
| Credenciales y ajustes | `/etc/server-dashboard.env` (modo 600, lo lee systemd) |
| Historial y tamaños de homes | SQLite en `/var/lib/server-dashboard/history.db` (`StateDirectory=` del servicio) |
| Escucha | `127.0.0.1:8080`, solo loopback. Se accede por túnel SSH; no hay que abrir ningún puerto en el firewall |

En esta guía, sustituye `tu-servidor`, `tu-puerto` y `tu-usuario` por los de tu servidor (el usuario debe tener `sudo`).

**Requisitos:** Ubuntu/Debian con systemd, Python 3.10+ (`python3-venv`) y acceso `sudo`. Probado en Ubuntu 24.04 con Python 3.12.

## 1. Subir el proyecto (desde tu equipo)

```bash
cd Biobacter_Dashboard          # la carpeta del proyecto
rsync -av -e "ssh -p tu-puerto" --exclude venv --exclude '*.db' --exclude '.*' --exclude __pycache__ ./ tu-usuario@tu-servidor:~/server-dashboard/
```

## 2. Instalar (en el servidor)

**Forma rápida:** en el servidor, desde la carpeta subida, `sudo ~/server-dashboard/deploy/install.sh [carpeta_de_homes]` (por defecto `/home`). Hace todo lo de abajo, genera la contraseña y la muestra una vez. Sirve también para actualizar sin perder `/etc/server-dashboard.env`. Sube antes también la carpeta `deploy/` (el `rsync` del paso 1 ya los incluye).

**A mano:**

```bash
ssh -p tu-puerto tu-usuario@tu-servidor

sudo apt update && sudo apt install -y python3-venv quota

sudo mkdir -p /opt/server-dashboard
sudo cp -r ~/server-dashboard/{app.py,static,requirements.txt} /opt/server-dashboard/
cd /opt/server-dashboard
sudo python3 -m venv venv
sudo venv/bin/pip install -r requirements.txt

# usuario "admin" + contraseña aleatoria para entrar al PANEL (no es la de tu-usuario);
# DASH_USERS_ROOT = carpeta cuyos subdirectorios son los homes (ajústala si no es /home)
printf 'DASH_USER=admin\nDASH_PASS=%s\nDASH_USERS_ROOT=/home\n' "$(openssl rand -base64 18)" | sudo tee /etc/server-dashboard.env >/dev/null
sudo chmod 600 /etc/server-dashboard.env

sudo cp ~/server-dashboard/deploy/biobacter-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now biobacter-dashboard
```

Lee la contraseña generada y guárdala en tu gestor:

```bash
sudo cat /etc/server-dashboard.env
```

## 3. Verificar

```bash
systemctl status biobacter-dashboard --no-pager        # Active: active (running)
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080   # 401 = vivo y pidiendo credenciales
sudo journalctl -u biobacter-dashboard -n 20 --no-pager
```

Si arranca con `failed`, el journal lo explica. Lo habitual es que falte `/etc/server-dashboard.env` (verás `Define DASH_USER y DASH_PASS`).

## 4. Acceder (túnel SSH)

```bash
ssh -p tu-puerto -L 8080:127.0.0.1:8080 tu-usuario@tu-servidor
```

Con la sesión abierta, entra a <http://localhost:8080> con `admin` y la contraseña del paso 2. El túnel solo hace falta mientras miras el panel; el servicio y el historial siguen corriendo sin él.

Atajo en `~/.ssh/config` de tu equipo (`ssh mi-servidor` y listo):

```
Host mi-servidor
    HostName tu-servidor
    Port tu-puerto
    User tu-usuario
    LocalForward 8080 127.0.0.1:8080
```

> No expongas el puerto a Internet: corre como root y la autenticación es HTTP Basic (con un límite de 10 fallos cada 5 min). Si algún día lo necesitas, ponle delante un proxy con TLS (Caddy o nginx) y restringe por IP; no cambies `DASH_HOST` a `0.0.0.0` sin eso.

## 5. Primer uso (checklist)

1. Pestaña **Discos**: confirma que ves tus discos y, si usas RAID por software, el array con estado sano (`[UU]`).
2. Pestaña **Espacio**: debe listar las carpetas de `DASH_USERS_ROOT`. La primera vez mide sola; si dice que la ruta no existe, ajusta esa variable.
3. Antes de borrar nada real, prueba el explorador con una carpeta de prueba.
4. Pestaña **Historial**: estará casi vacía al principio; se llena sola cada 10 s.

## Configuración

Se define en `/etc/server-dashboard.env`; tras editarlo, `sudo systemctl restart biobacter-dashboard`.

| Variable | Por defecto | Descripción |
|---|---|---|
| `DASH_USER` | – (obligatoria) | Usuario del panel |
| `DASH_PASS` | – (obligatoria) | Contraseña del panel |
| `DASH_USERS_ROOT` | `/raid1/users` en el código; el instalador escribe `/home` | Carpeta cuyos subdirectorios son los homes a medir. Defínela siempre |
| `DASH_DB` | `/var/lib/server-dashboard/history.db` (lo fija el `.service`) | Base de datos del historial |
| `DASH_HOST` | `127.0.0.1` | Interfaz de escucha |
| `DASH_PORT` | `8080` | Puerto |
| `DASH_QUOTA_SOFT_GB` | `30` | Límite blando por defecto de cada usuario, en GiB (avisa) |
| `DASH_QUOTA_HARD_GB` | `35` | Límite duro por defecto, en GiB (impide seguir escribiendo) |
| `DASH_SMTP_HOST` | – | Servidor SMTP para enviar correos (opcional; sin él el botón «Enviar prueba» queda desactivado) |
| `DASH_SMTP_PORT` | `587` | Puerto SMTP |
| `DASH_SMTP_SECURITY` | `starttls` | `starttls`, `ssl` o `none` |
| `DASH_SMTP_USER` / `DASH_SMTP_PASS` | – | Credenciales SMTP (si el servidor las pide) |
| `DASH_SMTP_FROM` | `DASH_SMTP_USER` | Remitente de los correos |

## Cuotas de disco

Los límites por usuario necesitan cuotas activas en el sistema de archivos donde están los homes (ext4; llamémoslo `/datos`, el montaje que contiene `DASH_USERS_ROOT`). Se configuran una sola vez, con el volumen desmontado (guía completa con comprobaciones y reversión: [Cuotas.md](Cuotas.md)):

```bash
MNT=/datos                          # tu punto de montaje
DEV=$(findmnt -no SOURCE $MNT)
sudo lsof $MNT                      # no debe salir nada (no uses +D: recorre todo el árbol y tarda)
sudo umount $MNT
sudo e2fsck -f $DEV
sudo tune2fs -O quota $DEV
sudo e2fsck -f $DEV
```

Añade `usrquota` a las opciones de ese montaje en `/etc/fstab` (p. ej. `defaults,usrquota`) y vuelve a montar:

```bash
sudo mount $MNT
sudo quotaon -v $MNT
sudo repquota -s $MNT             # debe listar a los usuarios
```

Después, en la pestaña **Espacio**:
- Los usuarios **nuevos** reciben los límites por defecto al crearse.
- Los **existentes** se ponen con el botón «Aplicar a todos los usuarios» (sustituye sus cuotas actuales).
- Cada usuario se puede editar con **Editar**.

Si las cuotas no están activas, el panel lo indica en Espacio y no aplica límites.

## Operación

```bash
sudo systemctl restart biobacter-dashboard
sudo journalctl -u biobacter-dashboard -f                    # logs en vivo
sudo journalctl -u biobacter-dashboard | grep fs.delete      # qué se borró desde el panel
```

**Actualizar:** lo más simple es `deploy/deploy.sh` desde tu equipo (sube, copia y reinicia; `--pip` reinstala dependencias). A mano, repite el `rsync` del paso 1 y, en el servidor:

```bash
sudo cp -r ~/server-dashboard/{app.py,static,requirements.txt} /opt/server-dashboard/
sudo /opt/server-dashboard/venv/bin/pip install -r /opt/server-dashboard/requirements.txt
sudo systemctl restart biobacter-dashboard
```

El historial vive en `/var/lib/server-dashboard/`, así que no se pierde al actualizar.

**Desinstalar** (borra también el historial; no toca usuarios ni discos):

```bash
sudo systemctl disable --now biobacter-dashboard
sudo rm -rf /opt/server-dashboard /etc/systemd/system/biobacter-dashboard.service /etc/server-dashboard.env /var/lib/server-dashboard
sudo systemctl daemon-reload
```

## Compatibilidad y opciones

**Qué se adapta solo:**
- El disco «de datos» (barra de uso, aviso de llenado y gráfica del historial) es el montaje que contiene `DASH_USERS_ROOT`. Si los homes están en `/`, usa `/`.
- Nombre del servidor, versión de Ubuntu, kernel, CPU y RAM salen del propio sistema.
- Discos, RAID por software (`/proc/mdstat`), usuarios (UID 1000-65533) y grupos se leen en vivo.

**Qué es opcional:**
- **Cuotas:** solo si quieres límites por usuario. Requiere ext4 y la sección «Cuotas de disco». Si no, el panel lo indica y no aplica límites.
- **RAID:** sin RAID por software, la tarjeta de arrays aparece vacía.
- **Correo (SMTP):** sin `DASH_SMTP_HOST`, el botón «Enviar prueba» queda desactivado.

**Limitaciones conocidas:**
- Asume Linux clásico: `lastlog` tradicional (no `lastlog2`), `chage` y `/etc/shadow`.
- El panel corre como root y usa HTTP Basic: úsalo solo por túnel SSH. Cualquier usuario del servidor puede conectar a `127.0.0.1:8080`; tras 10 contraseñas incorrectas en 5 min, el panel rechaza todo durante 5 min (también a ti).
- La pestaña Seguridad lee el journal de SSH (`journalctl`), así que necesita systemd-journald; los avisos de cuentas asumen `/etc/shadow` y `lastlog` clásicos.
- No bloquees ni quites `sudo` a la cuenta con la que entras por SSH.

**Nombres:** la unidad se llama `biobacter-dashboard` (si la renombras, cambia también los comandos `systemctl`/`journalctl`) y la descripción del `.service` dice «Biobacter». No afectan al funcionamiento.

## Problemas

| Síntoma | Causa y solución |
|---|---|
| `ensurepip is not available` al crear el venv | Falta `python3-venv` (`sudo apt install python3-venv`) |
| Servicio en `failed` | `journalctl -u biobacter-dashboard -n 30`; casi siempre falta `/etc/server-dashboard.env` |
| `localhost:8080` no conecta | El túnel no está abierto, o el 8080 local está ocupado: usa `-L 9090:127.0.0.1:8080` y abre el 9090 |
| El navegador pide la contraseña en bucle | Contraseña mal copiada; relee `/etc/server-dashboard.env` |
| Falla crear usuarios / borrar | El servicio no corre como root (`User=root` en el `.service`) |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | `ssh-keygen -R "[tu-servidor]:tu-puerto"` en tu equipo, si sabes que el cambio es legítimo |
| Discos: no aparece el RAID | Solo se detecta RAID por software (`/proc/mdstat`). RAID de controladora, ZFS o LVM-RAID se ven como discos normales |
| Espacio: «No existe …» | La ruta de `DASH_USERS_ROOT` no existe en el servidor: corrígela en el env |
| Historial vacío | Normal al principio; se llena desde que arranca el servicio |
