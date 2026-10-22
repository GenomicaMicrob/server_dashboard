# Instalación y operación

Qué hace el dashboard y cómo se usa: [README.md](README.md).

## Cómo queda montado

| Pieza | Dónde |
|---|---|
| Código y venv | `/opt/server-dashboard/` |
| Servicio systemd | `biobacter-dashboard.service`, corre como **root** (necesario para `useradd`, `usermod`, `chpasswd` y borrar archivos de otros usuarios) |
| Credenciales y ajustes | `/etc/server-dashboard.env` (modo 600, lo lee systemd) |
| Historial y tamaños de homes | SQLite en `/var/lib/server-dashboard/history.db` (`StateDirectory=` del servicio) |
| Escucha | `127.0.0.1:8080`, solo loopback. Se accede por túnel SSH; no hay que abrir ningún puerto en el firewall |

Servidor: `187.141.201.50`, SSH en el puerto `2026`, usuario `adminmzt` (con `sudo`). Ubuntu 24.04, Python 3.12.

## 1. Subir el proyecto (desde el Mac)

```bash
cd ~/Documents/Bioinformatica/biobacter/Biobacter_Dashboard
rsync -av -e "ssh -p 2026" --exclude venv --exclude '*.db' --exclude '.*' --exclude __pycache__ ./ adminmzt@187.141.201.50:~/server-dashboard/
```

## 2. Instalar (en el servidor)

```bash
ssh -p 2026 adminmzt@187.141.201.50

sudo apt update && sudo apt install -y python3-venv quota

sudo mkdir -p /opt/server-dashboard
sudo cp -r ~/server-dashboard/{app.py,static,requirements.txt} /opt/server-dashboard/
cd /opt/server-dashboard
sudo python3 -m venv venv
sudo venv/bin/pip install -r requirements.txt

# usuario "admin" + contraseña aleatoria para entrar al PANEL (no es la de adminmzt)
printf 'DASH_USER=admin\nDASH_PASS=%s\n' "$(openssl rand -base64 18)" | sudo tee /etc/server-dashboard.env >/dev/null
sudo chmod 600 /etc/server-dashboard.env

sudo cp ~/server-dashboard/biobacter-dashboard.service /etc/systemd/system/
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
ssh -p 2026 -L 8080:127.0.0.1:8080 adminmzt@187.141.201.50
```

Con la sesión abierta, entra a <http://localhost:8080> con `admin` y la contraseña del paso 2. El túnel solo hace falta mientras miras el panel; el servicio y el historial siguen corriendo sin él.

Atajo en `~/.ssh/config` del Mac (`ssh mzt` y listo):

```
Host mzt
    HostName 187.141.201.50
    Port 2026
    User adminmzt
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

## Cuotas de disco

Los límites por usuario necesitan cuotas activas en el sistema de archivos de `/raid1` (ext4). Se configuran una sola vez, con el volumen desmontado:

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

**Actualizar:** repite el `rsync` del paso 1 y, en el servidor:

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

## Problemas

| Síntoma | Causa y solución |
|---|---|
| `ensurepip is not available` al crear el venv | Falta `python3-venv` (`sudo apt install python3-venv`) |
| Servicio en `failed` | `journalctl -u biobacter-dashboard -n 30`; casi siempre falta `/etc/server-dashboard.env` |
| `localhost:8080` no conecta | El túnel no está abierto, o el 8080 del Mac está ocupado: usa `-L 9090:127.0.0.1:8080` y abre el 9090 |
| El navegador pide la contraseña en bucle | Contraseña mal copiada; relee `/etc/server-dashboard.env` |
| Falla crear usuarios / borrar | El servicio no corre como root (`User=root` en el `.service`) |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | `ssh-keygen -R "[187.141.201.50]:2026"` en el Mac, si sabes que el cambio es legítimo |
| Discos: no aparece el RAID | Solo se detecta RAID por software (`/proc/mdstat`). RAID de controladora, ZFS o LVM-RAID se ven como discos normales |
| Espacio: «No existe /raid1/users» | Ruta distinta en el servidor: define `DASH_USERS_ROOT` |
| Historial vacío | Normal al principio; se llena desde que arranca el servicio |
