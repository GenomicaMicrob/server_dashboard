# Activar cuotas de disco en /raid1

Guía para cuando toque activar los límites de espacio por usuario. Es el mismo procedimiento que la sección *Cuotas de disco* de [[INSTALL]], pero con las comprobaciones previas, la explicación de cada paso y cómo revertirlo.

> **Estado:** pendiente. Los comandos no se han probado en el servidor. Si algo no coincide con lo que ves, para la salida real y revisa `man quotaon`, `man tune2fs` o `man repquota`.

---

## 1. Qué vamos a conseguir

- Cada usuario tendrá un **límite blando de 15 GiB** (el sistema avisa) y un **límite duro de 20 GiB** (el sistema impide seguir escribiendo).
- Los límites se aplican a lo que el usuario **posee** en todo `/raid1`, no solo a su carpeta.
- El panel (pestaña **Espacio**) muestra el uso de cada usuario frente a sus límites y permite cambiarlos.

Los valores por defecto están en `/etc/server-dashboard.env` como `DASH_QUOTA_SOFT_GB=15` y `DASH_QUOTA_HARD_GB=20` (si no se definen, el panel usa esos mismos valores).

### Conceptos básicos

| Término | Qué significa |
|---|---|
| **Cuota de usuario** | Límite de espacio por cuenta de usuario (uid). Se usa `usrquota`. |
| **Límite blando (soft)** | Umbral de aviso. Al superarlo, el sistema avisa y empieza un periodo de gracia. |
| **Límite duro (hard)** | Tope absoluto. Al alcanzarlo, las escrituras fallan con «Disk quota exceeded». |
| **Periodo de gracia** | Tiempo que el usuario puede seguir por encima del blando (por defecto 7 días). |
| **Inodos** | Número de archivos. Aquí no se limitan (se configuran a 0). |
| **Unidades** | `setquota` trabaja en KiB. 15 GiB = 15728640 KiB; 20 GiB = 20971520 KiB. |

**Dato importante:** la cuota se asocia al **propietario** de los archivos. Si un usuario copia algo que pertenece a otro, cuenta para el otro. Los archivos de `root` no cuentan para ningún usuario.

---

## 2. Estado de partida (ya comprobado)

```bash
findmnt -no FSTYPE,OPTIONS /raid1
# ext4   rw,relatime
```

La lista de características de `tune2fs -l` **no incluye `quota`**, así que hay que activarla (paso 4).

---

## 3. Antes de empezar (checklist)

- [ ] **RAID sano.** No hagas mantenimiento de un sistema de archivos sobre un RAID degradado:
  ```bash
  cat /proc/mdstat          # no debe haber [_] ni "degraded" ni resync en curso
  sudo mdadm --detail /dev/md0    # ajusta el nombre del dispositivo
  ```
- [ ] **Copia de seguridad** de lo importante en `/raid1`.
- [ ] **Ventana de mantenimiento** acordada y **usuarios avisados**. El desmontaje corta el acceso a `/raid1`.
- [ ] **Copia de `/etc/fstab`:** `sudo cp /etc/fstab /etc/fstab.bak`
- [ ] **Panel detenido** durante el mantenimiento, para que no haga `du` sobre `/raid1` mientras se desmonta:
  ```bash
  sudo systemctl stop biobacter-dashboard
  ```

---

## 4. Procedimiento

### Paso 1 · Preparar

```bash
DEV=$(findmnt -no SOURCE /raid1)
echo $DEV                          # p. ej. /dev/md0 · anótalo: lo necesitarás para revertir
sudo apt update && sudo apt install -y quota
```

- `DEV` es el dispositivo real (el RAID). Lo necesitan los comandos `tune2fs` y `e2fsck`.
- `quota` aporta `quotaon`, `repquota` y `setquota`.

### Paso 2 · Comprobar que nadie usa /raid1

```bash
sudo lsof +D /raid1 | head         # no debe salir nada
```

Si sale algo, mira qué procesos son y ciérralos. Si no, el `umount` fallará.

### Paso 3 · Desmontar y activar la característica `quota`

```bash
sudo umount /raid1
sudo e2fsck -f $DEV                # comprobación obligatoria antes de tocar el sistema de archivos
sudo tune2fs -O quota $DEV         # crea los archivos internos de cuotas
sudo e2fsck -f $DEV                # calcula el uso actual de cada usuario
sudo tune2fs -l $DEV | grep -i quota   # debe aparecer "quota" en las características
```

- El primer `e2fsck` comprueba la integridad del sistema de archivos. Si encuentra errores, **no** continúes: revísalos antes.
- `tune2fs -O quota` añade la característica en el propio sistema de archivos (ext4 guarda allí los datos de cuota).
- El segundo `e2fsck` rellena el uso actual por usuario. Sin él, los límites podrían no reflejar lo ya ocupado.

### Paso 4 · Configurar el montaje

Localiza la línea de `/raid1`:

```bash
grep raid1 /etc/fstab
```

Edita con cuidado (`sudo nano /etc/fstab`) y añade `usrquota` a las opciones. Ejemplo:

```
/dev/md0  /raid1  ext4  defaults,usrquota  0  2
```

- Mantén el identificador que ya use tu línea (puede ser un UUID); solo cambia las opciones.
- `usrquota` hace que el sistema active las cuotas de usuario en cada arranque.
- Comprueba la sintaxis antes de montar:
  ```bash
  sudo findmnt --verify
  ```

### Paso 5 · Montar y activar

```bash
sudo mount /raid1
sudo quotaon -v /raid1
sudo quotaon -pu /raid1            # debe decir "user quota on ... is on"
sudo repquota -s /raid1            # tabla de usuarios (sin usuarios con límite aún, puede salir vacía)
```

Si `quotaon` dice que ya está activa, no pasa nada.

### Paso 6 · Prueba con un usuario de prueba

Crea un usuario de prueba desde el panel (o con `useradd`) y ponle límites pequeños:

```bash
# 1 GiB blando, 2 GiB duro (en KiB), sin límite de archivos
sudo setquota -u pruebacuota 1048576 2097152 0 0 /raid1
sudo repquota -s /raid1 | grep pruebacuota
```

Intenta escribir más del límite duro:

```bash
sudo -u pruebacuota dd if=/dev/zero of=/raid1/users/pruebacuota/relleno.bin bs=1M count=2500
# Se espera: "Disk quota exceeded" al llegar a ~2 GiB
```

Después **borra el archivo de prueba y el usuario**:

```bash
sudo rm -f /raid1/users/pruebacuota/relleno.bin
sudo setquota -u pruebacuota 0 0 0 0 /raid1     # quita el límite
# y elimina el usuario de prueba desde el panel
```

> Si `dd` no se detiene en el límite, la cuota no está aplicada: revisa el paso 5 antes de seguir.

### Paso 7 · Desplegar el panel

Desde el Mac, en la carpeta del proyecto:

```bash
rsync -av -e "ssh -p 2026" --exclude venv --exclude '*.db' --exclude '.*' --exclude __pycache__ \
  ./ adminmzt@187.141.201.50:~/server-dashboard/
```

En el servidor:

```bash
sudo cp -r ~/server-dashboard/{app.py,static,requirements.txt} /opt/server-dashboard/
sudo /opt/server-dashboard/venv/bin/pip install -r /opt/server-dashboard/requirements.txt
sudo systemctl restart biobacter-dashboard
```

Si cambiaste los valores por defecto, añádelos a `/etc/server-dashboard.env` antes de reiniciar:

```
DASH_QUOTA_SOFT_GB=15
DASH_QUOTA_HARD_GB=20
```

### Paso 8 · Aplicar los límites

- **Usuarios nuevos:** reciben los límites por defecto al crearse desde el panel.
- **Usuarios existentes:** pulsa **Aplicar a todos los usuarios** en la pestaña **Espacio**. Esto **sustituye** las cuotas que ya tengan, así que revisa antes si alguien tiene un límite especial.
- **Cambios individuales:** botón **Editar** en cada home.

---

## 5. Verificación final

- [ ] `sudo repquota -s /raid1` lista a los usuarios con 15 GB blando y 20 GB duro.
- [ ] El panel, pestaña Espacio, muestra «Límites por defecto: 15 GB blando · 20 GB duro» (sin el aviso de cuotas no activas).
- [ ] Cada home muestra su línea de cuota.
- [ ] La prueba del paso 6 se detuvo en el límite duro y el usuario de prueba se eliminó.
- [ ] El panel vuelve a estar activo: `systemctl status biobacter-dashboard --no-pager`.
- [ ] Tras un reinicio del servidor, `sudo quotaon -pu /raid1` sigue diciendo "is on".

---

## 6. Problemas frecuentes

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `umount: /raid1: target is busy` | Algún proceso o sesión usa `/raid1` | `sudo fuser -vm /raid1` para verlo; ciérralo y repite |
| `tune2fs` pide ejecutar `fsck` | El sistema de archivos está marcado como sucio | Ejecuta `sudo e2fsck -f $DEV` y vuelve a intentarlo |
| `quotaon: Cannot ... quota not enabled` | Falta `usrquota` en fstab o no se ejecutó `quotaon` | Revisa el paso 4 y ejecuta `sudo quotaon -v /raid1` |
| `repquota` no muestra usuarios | Ningún usuario tiene límites ni uso registrado | Normal al principio; aplica los límites (paso 8) |
| El panel dice «Falta el paquete 'quota'» | No se instaló `quota` | `sudo apt install -y quota` y reinicia el servicio |
| El panel dice «Las cuotas no están activas» | `quotaon` no se ejecutó o se desactivó tras reiniciar | Revisa `fstab` y `sudo quotaon -pu /raid1` |
| Un usuario recibe «Disk quota exceeded» | Ha llegado a su límite duro | Puede liberar espacio o tú le subes el límite desde Editar |
| `repquota -n` muestra números en lugar de nombres | Comportamiento de la versión de `quota` | El panel ya traduce uids a nombres; no hace falta cambiar nada |

---

## 7. Cómo revertir

Si hay que quitar las cuotas (por ejemplo, si causan problemas):

```bash
sudo quotaoff -v /raid1             # desactiva las cuotas en caliente
sudo nano /etc/fstab                # quita "usrquota" de la línea de /raid1
sudo systemctl stop biobacter-dashboard
sudo umount /raid1
# usa el mismo dispositivo que anotaste en el paso 1 (una vez desmontado, findmnt ya no lo muestra)
DEV=/dev/md0                        # ajusta al valor real
sudo e2fsck -f $DEV
sudo tune2fs -O ^quota $DEV         # quita la característica del sistema de archivos
sudo e2fsck -f $DEV
sudo mount /raid1
sudo systemctl start biobacter-dashboard
```

Tras revertir, el panel mostrará «Cuotas no activas» y no aplicará límites. Los datos no se tocan.

---

## 8. Situación actual y seguimiento (21/10/2026)

**Estado de `/raid1`:** `/dev/md0`, 1,8 TiB, **97 % usado** y **53 GiB libres**. Las cuotas **no** están activas todavía.

**Decisiones tomadas:**
- No activar los límites de 15/20 GB para todos: 20 usuarios ya superan los 20 GB (unos 1.435 GiB en total). Ver uso en `uso_RAID1.md`.
- Antes de cortar a nadie, pedir a los usuarios grandes que borren lo que no necesiten, con un plazo.
- Los límites se activarán después, según el espacio liberado y lo que se acuerde con cada investigador.

**Seguimiento en el panel:**
- La pestaña **Historial** muestra la gráfica **/raid1 %** (una muestra cada 10 s, 7 días de retención).
- En la cabecera aparece un **aviso al 90 %** y un **aviso crítico al 95 %**.
- Ese aviso solo se ve si alguien tiene el panel abierto. Para seguir el disco sin entrar, usa `df -h /raid1` o el historial.

**Plazo para los usuarios grandes:** [fecha]. Después de ese día, revisar de nuevo `df -h /raid1` antes de activar ningún límite.

**Antes de la ventana de mantenimiento:** que quede espacio libre suficiente y que el RAID esté sano. `e2fsck` en 1,8 TiB puede tardar varias horas.

## 9. Notas

- **No hay que volver a hacer los pasos 3 y 4 tras cada reinicio.** Solo cambian si se modifica el sistema de archivos o el fstab.
- **Los límites son independientes del panel.** Si el panel se desinstala, las cuotas siguen aplicándose.
- **Las cuotas no borran datos.** Si un usuario ya supera el límite, solo se le impide seguir creciendo.
- Relacionado: [[README]] (pestaña Espacio y API de cuotas), [[INSTALL]] (variables y resumen).
