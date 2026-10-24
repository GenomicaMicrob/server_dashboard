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

Servidor: `tu-servidor`, SSH en el puerto `tu-puerto`, usuario `tu-usuario` (con `sudo`). Ubuntu 24.04, Python 3.12.

## 1. Subir el proyecto (desde el Mac)

```bash
cd ~/Documents/Bioinformatica/biobacter/Biobacter_Dashboard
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

# usuario "admin" + contraseña aleatoria para entrar al PANEL (no es la de tu-usuario)
printf 'DASH_USER=admin\nDASH_PASS=%s\n' "$(openssl rand -base64 18)" | sudo tee /etc/server-dashboard.env >/dev/null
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

Atajo en `~/.ssh/config` del Mac (`ssh mzt` y listo):

```
Host mzt
    HostName tu-servidor
    Port tu-puerto
    User tu-usuario
    LocalForward 8080 127.0.0.1:8080
```

> No expongas el puerto a Internet: corre como root y la autenticación es HTTP Basic sin límite de intentos. Si algún día lo necesitas, ponle delante un proxy con TLS (Caddy o nginx) y restringe por IP; no cambies `DASH_HOST` a `0.0.0.0` sin eso.

## 5. Primer uso (checklist)

1. Pestaña **Discos**: confirma que ves tus 6 discos y el array RAID de `/raid1` con estado sano (`[UU]`).
2. Pestaña **Espacio**: debe listar las carpetas de `/raid1/users/`. La primera vez mide sola; si dice que la ruta no existe, ajusta `DASH_USERS_ROOT`.
3. Antes de borrar nada real, prueba el explorador con una carpeta de prueba.
4. Pestaña **Historial**: estará casi vacía al principio; se llena sola cada 10 s.

## Configuración

Se define en `/etc/server-dashboard.env`; tras editarlo, `sudo systemctl restart biobacter-dashboard`.

| Variable | Por defecto | Descripción |
|---|---|---|
| `DASH_USER` | – (obligatoria) | Usuario del panel |
| `DASH_PASS` | – (obligatoria) | Contraseña del panel |
| `DASH_USERS_ROOT` | `/raid1/users` | Carpeta cuyos subdirectorios son los homes a medir |
| `DASH_DB` | `/var/lib/server-dashboard/history.db` (lo fija el `.service`) | Base de datos del historial |
| `DASH_HOST` | `127.0.0.1` | Interfaz de escucha |
| `DASH_PORT` | `8080` | Puerto |
| `DASH_QUOTA_SOFT_GB` | `15` | Límite blando por defecto de cada usuario, en GiB (avisa) |
| `DASH_QUOTA_HARD_GB` | `20` | Límite duro por defecto, en GiB (impide seguir escribiendo) |
| `DASH_SMTP_HOST` | – | Servidor SMTP para enviar correos (opcional; sin él el botón «Enviar prueba» queda desactivado) |
| `DASH_SMTP_PORT` | `587` | Puerto SMTP |
| `DASH_SMTP_SECURITY` | `starttls` | `starttls`, `ssl` o `none` |
| `DASH_SMTP_USER` / `DASH_SMTP_PASS` | – | Credenciales SMTP (si el servidor las pide) |
| `DASH_SMTP_FROM` | `DASH_SMTP_USER` | Remitente de los correos |

## Cuotas de disco

Los límites por usuario necesitan cuotas activas en el sistema de archivos de `/raid1` (ext4). Se configuran una sola vez, con el volumen desmontado (guía completa con comprobaciones y reversión: [docs/Cuotas.md](Cuotas.md)):

```bash
DEV=$(findmnt -no SOURCE /raid1)
sudo lsof +D /raid1 | head          # no debe salir nada
sudo umount /raid1
sudo e2fsck -f $DEV
sudo tune2fs -O quota $DEV
sudo e2fsck -f $DEV
```

Añade `usrquota` a las opciones de `/raid1` en `/etc/fstab` (p. ej. `defaults,usrquota`) y vuelve a montar:

```bash
sudo mount /raid1
sudo quotaon -v /raid1
sudo repquota -s /raid1             # debe listar a los usuarios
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

**Actualizar:** lo más simple es `deploy/deploy.sh` desde el Mac (sube, copia y reinicia; `--pip` reinstala dependencias). A mano, repite el `rsync` del paso 1 y, en el servidor:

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

## Adaptarlo a otro servidor

Para instalarlo en un servidor distinto (p. ej. el de un colega), el procedimiento es el mismo de los pasos 1 a 4; esto es lo que hay que cambiar:

**Requisitos:** Ubuntu/Debian con systemd, Python 3.10+ (`python3-venv`) y acceso `sudo`. El servicio corre como root.

**1. Datos propios (nada de esto viene en el proyecto, pero revísalo):**

| Qué | Dónde cambiarlo |
|---|---|
| Host, puerto SSH y usuario | `deploy/deploy.env` (`DEPLOY_HOST`, `DEPLOY_PORT`; ver `deploy/deploy.env.example`) y los comandos `ssh`/`rsync` de este archivo |
| Usuario y contraseña del panel | `/etc/server-dashboard.env`. Genera una nueva (paso 2); **no copies** la del servidor original |
| Carpeta de los homes | `DASH_USERS_ROOT` en el env (por defecto `/raid1/users`). Si en su servidor los homes están en `/home`, pon `DASH_USERS_ROOT=/home` |
| Límites de cuota por defecto | `DASH_QUOTA_SOFT_GB` y `DASH_QUOTA_HARD_GB` |

**2. Qué se adapta solo:**
- El disco «de datos» (barra de uso, aviso de llenado y gráfica) es el montaje que contiene `DASH_USERS_ROOT`; se detecta automáticamente. Si los homes están en `/`, usará `/`.
- Nombre del server, versión de Ubuntu, kernel, CPU y RAM salen del propio sistema.
- Discos, RAID por software (`/proc/mdstat`), usuarios (UID 1000-65533) y grupos se leen en vivo.

**3. Qué es opcional:**
- **Cuotas:** solo si quiere límites por usuario. Requiere ext4 y seguir la sección «Cuotas de disco». Si no, el panel lo avisa y no aplica límites.
- **RAID:** si no tiene RAID por software, la sección de RAID simplemente aparece vacía.

**4. Nombres:** la unidad se llama `biobacter-dashboard` (renómbrala junto con los comandos `systemctl`/`journalctl` si quiere otro nombre) y la descripción del `.service` dice «Biobacter». No afectan al funcionamiento.

**5. Antes de usarlo:** sustituya `tu-servidor`, `tu-puerto` y `tu-usuario` por los de su servidor. No bloquees ni quites `sudo` a la cuenta con la que entras por SSH.

## Problemas

| Síntoma | Causa y solución |
|---|---|
| `ensurepip is not available` al crear el venv | Falta `python3-venv` (`sudo apt install python3-venv`) |
| Servicio en `failed` | `journalctl -u biobacter-dashboard -n 30`; casi siempre falta `/etc/server-dashboard.env` |
| `localhost:8080` no conecta | El túnel no está abierto, o el 8080 del Mac está ocupado: usa `-L 9090:127.0.0.1:8080` y abre el 9090 |
| El navegador pide la contraseña en bucle | Contraseña mal copiada; relee `/etc/server-dashboard.env` |
| Falla crear usuarios / borrar | El servicio no corre como root (`User=root` en el `.service`) |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | `ssh-keygen -R "[tu-servidor]:tu-puerto"` en el Mac, si sabes que el cambio es legítimo |
| Discos: no aparece el RAID | Solo se detecta RAID por software (`/proc/mdstat`). RAID de controladora, ZFS o LVM-RAID se ven como discos normales |
| Espacio: «No existe /raid1/users» | Ruta distinta en el servidor: define `DASH_USERS_ROOT` |
| Historial vacío | Normal al principio; se llena desde que arranca el servicio |
