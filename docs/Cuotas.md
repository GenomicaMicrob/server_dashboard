# Activar cuotas de disco

Guía genérica para activar los límites de espacio por usuario. Es el mismo procedimiento que la sección *Cuotas de disco* de [INSTALL.md](INSTALL.md), pero con las comprobaciones previas, la explicación de cada paso y cómo revertirlo.

> **Antes de empezar:** en esta guía `/datos` representa el punto de montaje donde están los homes de tus usuarios (el que el panel detecta a partir de `DASH_USERS_ROOT`; compruébalo con `findmnt -no TARGET --target $DASH_USERS_ROOT`). Sustitúyelo por el tuyo en todos los comandos. Las cuotas de usuario requieren un sistema de archivos **ext4**. Los comandos están pensados para Ubuntu 24.04; si algo no coincide con lo que ves, para la salida real y revisa `man quotaon`, `man tune2fs` o `man repquota`.

---

## 1. Qué vamos a conseguir

- Cada usuario tendrá un **límite blando de 15 GiB** (el sistema avisa) y un **límite duro de 20 GiB** (el sistema impide seguir escribiendo).
- Los límites se aplican a lo que el usuario **posee** en todo `/datos`, no solo a su carpeta.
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

## 2. Comprobar el punto de partida

```bash
findmnt -no FSTYPE,OPTIONS /datos
# debe decir ext4
```

Si `tune2fs -l $DEV` no incluye `quota` en las características, hay que activarla (paso 3).

---

## 3. Antes de empezar (checklist)

- [ ] **Si usas RAID, que esté sano.** No hagas mantenimiento de un sistema de archivos sobre un RAID degradado:
  ```bash
  cat /proc/mdstat          # no debe haber [_] ni "degraded" ni resync en curso
  sudo mdadm --detail /dev/md0    # ajusta el nombre del dispositivo
  ```
- [ ] **Copia de seguridad** de lo importante en `/datos`.
- [ ] **Ventana de mantenimiento** acordada y **usuarios avisados**. El desmontaje corta el acceso a `/datos`.
- [ ] **Copia de `/etc/fstab`:** `sudo cp /etc/fstab /etc/fstab.bak`
- [ ] **Panel detenido** durante el mantenimiento, para que no haga `du` sobre `/datos` mientras se desmonta:
  ```bash
  sudo systemctl stop biobacter-dashboard
  ```

---

## 4. Procedimiento

### Paso 1 · Preparar

```bash
DEV=$(findmnt -no SOURCE /datos)
echo $DEV                          # p. ej. /dev/md0 · anótalo: lo necesitarás para revertir
sudo apt update && sudo apt install -y quota
```

- `DEV` es el dispositivo real (p. ej. el RAID). Lo necesitan los comandos `tune2fs` y `e2fsck`.
- `quota` aporta `quotaon`, `repquota` y `setquota`.

### Paso 2 · Comprobar que nadie usa /datos

```bash
sudo lsof +D /datos | head         # no debe salir nada
```

Si sale algo, mira qué procesos son y ciérralos. Si no, el `umount` fallará.

### Paso 3 · Desmontar y activar la característica `quota`

```bash
sudo umount /datos
sudo e2fsck -f $DEV                # comprobación obligatoria antes de tocar el sistema de archivos
sudo tune2fs -O quota $DEV         # crea los archivos internos de cuotas
sudo e2fsck -f $DEV                # calcula el uso actual de cada usuario
sudo tune2fs -l $DEV | grep -i quota   # debe aparecer "quota" en las características
```

- El primer `e2fsck` comprueba la integridad del sistema de archivos. Si encuentra errores, **no** continúes: revísalos antes.
- `tune2fs -O quota` añade la característica en el propio sistema de archivos (ext4 guarda allí los datos de cuota).
- El segundo `e2fsck` rellena el uso actual por usuario. Sin él, los límites podrían no reflejar lo ya ocupado.

### Paso 4 · Configurar el montaje

Localiza la línea de `/datos`:

```bash
grep datos /etc/fstab
```

Edita con cuidado (`sudo nano /etc/fstab`) y añade `usrquota` a las opciones. Ejemplo:

```
/dev/md0  /datos  ext4  defaults,usrquota  0  2
```

- Mantén el identificador que ya use tu línea (puede ser un UUID); solo cambia las opciones.
- `usrquota` hace que el sistema active las cuotas de usuario en cada arranque.
- Comprueba la sintaxis antes de montar:
  ```bash
  sudo findmnt --verify
  ```

### Paso 5 · Montar y activar

```bash
sudo mount /datos
sudo quotaon -v /datos
sudo quotaon -pu /datos            # debe decir "user quota on ... is on"
sudo repquota -s /datos            # tabla de usuarios (sin usuarios con límite aún, puede salir vacía)
```

Si `quotaon` dice que ya está activa, no pasa nada.

### Paso 6 · Prueba con un usuario de prueba

Crea un usuario de prueba desde el panel (o con `useradd`) y ponle límites pequeños:

```bash
# 1 GiB blando, 2 GiB duro (en KiB), sin límite de archivos
sudo setquota -u pruebacuota 1048576 2097152 0 0 /datos
sudo repquota -s /datos | grep pruebacuota
```

Intenta escribir más del límite duro:

```bash
sudo -u pruebacuota dd if=/dev/zero of=/datos/users/pruebacuota/relleno.bin bs=1M count=2500
# Se espera: "Disk quota exceeded" al llegar a ~2 GiB
```

Después **borra el archivo de prueba y el usuario**:

```bash
sudo rm -f /datos/users/pruebacuota/relleno.bin
sudo setquota -u pruebacuota 0 0 0 0 /datos     # quita el límite
# y elimina el usuario de prueba desde el panel
```

> Si `dd` no se detiene en el límite, la cuota no está aplicada: revisa el paso 5 antes de seguir.

### Paso 7 · Desplegar el panel

Si actualizas el panel desde tu equipo, en la carpeta del proyecto:

```bash
deploy/deploy.sh                  # usa DEPLOY_HOST y DEPLOY_PORT de deploy/deploy.env
```

(o, a mano, copia `app.py`, `static/` y `requirements.txt` a `/opt/server-dashboard/` y reinicia el servicio `biobacter-dashboard`).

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

- [ ] `sudo repquota -s /datos` lista a los usuarios con 15 GB blando y 20 GB duro.
- [ ] El panel, pestaña Espacio, muestra «Límites por defecto: 15 GB blando · 20 GB duro» (sin el aviso de cuotas no activas).
- [ ] Cada home muestra su línea de cuota.
- [ ] La prueba del paso 6 se detuvo en el límite duro y el usuario de prueba se eliminó.
- [ ] El panel vuelve a estar activo: `systemctl status biobacter-dashboard --no-pager`.
- [ ] Tras un reinicio del servidor, `sudo quotaon -pu /datos` sigue diciendo "is on".

---

## 6. Problemas frecuentes

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| `umount: /datos: target is busy` | Algún proceso o sesión usa `/datos` | `sudo fuser -vm /datos` para verlo; ciérralo y repite |
| `tune2fs` pide ejecutar `fsck` | El sistema de archivos está marcado como sucio | Ejecuta `sudo e2fsck -f $DEV` y vuelve a intentarlo |
| `quotaon: Cannot ... quota not enabled` | Falta `usrquota` en fstab o no se ejecutó `quotaon` | Revisa el paso 4 y ejecuta `sudo quotaon -v /datos` |
| `repquota` no muestra usuarios | Ningún usuario tiene límites ni uso registrado | Normal al principio; aplica los límites (paso 8) |
| El panel dice «Falta el paquete 'quota'» | No se instaló `quota` | `sudo apt install -y quota` y reinicia el servicio |
| El panel dice «Las cuotas no están activas» | `quotaon` no se ejecutó o se desactivó tras reiniciar | Revisa `fstab` y `sudo quotaon -pu /datos` |
| Un usuario recibe «Disk quota exceeded» | Ha llegado a su límite duro | Puede liberar espacio o tú le subes el límite desde Editar |
| `repquota -n` muestra números en lugar de nombres | Comportamiento de la versión de `quota` | El panel ya traduce uids a nombres; no hace falta cambiar nada |

---

## 7. Cómo revertir

Si hay que quitar las cuotas (por ejemplo, si causan problemas):

```bash
sudo quotaoff -v /datos             # desactiva las cuotas en caliente
sudo nano /etc/fstab                # quita "usrquota" de la línea de /datos
sudo systemctl stop biobacter-dashboard
sudo umount /datos
# usa el mismo dispositivo que anotaste en el paso 1 (una vez desmontado, findmnt ya no lo muestra)
DEV=/dev/md0                        # ajusta al valor real
sudo e2fsck -f $DEV
sudo tune2fs -O ^quota $DEV         # quita la característica del sistema de archivos
sudo e2fsck -f $DEV
sudo mount /datos
sudo systemctl start biobacter-dashboard
```

Tras revertir, el panel mostrará «Cuotas no activas» y no aplicará límites. Los datos no se tocan.

---

## 8. Notas

- **No hay que volver a hacer los pasos 3 y 4 tras cada reinicio.** Solo cambian si se modifica el sistema de archivos o el fstab.
- **Los límites son independientes del panel.** Si el panel se desinstala, las cuotas siguen aplicándose.
- **Las cuotas no borran datos.** Si un usuario ya supera el límite, solo se le impide seguir creciendo.
- Relacionado: [README.md](../README.md) (pestaña Espacio y API de cuotas), [INSTALL.md](INSTALL.md) (variables y resumen).
