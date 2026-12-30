# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/).

## [1.2.0] - 2026-12-30

### Añadido
- Seguridad → Accesos SSH: la tabla de IPs ya no se limita a 30 (hasta 500, con desplazamiento) y tiene casillas para **seleccionar todas** las IPs que intentan entrar, o solo algunas, y **bloquearlas de una vez**. Se pueden bloquear cada IP por separado o su **rango /24** (IPv6: /64).
- Bloqueo manual de **rangos**: el formulario de fail2ban acepta IPs, CIDR (`203.0.113.0/24`) y rangos `inicio-fin`, uno o varios separados por comas. Un rango bloqueado se ve en la lista y se desbloquea con su ✕; las IPs de la tabla dentro de un rango bloqueado aparecen como «por rango».
- Nuevo endpoint `POST /api/security/ban-many`.
- **Duración del bloqueo** ajustable en el bloque de fail2ban: 1 h, 1 día, 1 semana, permanente o la recomendada (1 h que se multiplica ×24 con cada reincidencia, hasta 4 semanas; ahora es la predeterminada). Endpoint `POST /api/security/fail2ban/bantime`. Se ajusta `dbpurgeage` (5 semanas) para que fail2ban no olvide los bloqueos largos.

### Cambiado
- Discos: los discos que forman un mismo RAID aparecen en **una sola tarjeta** (antes, una por disco con el array repetido), con la etiqueta «RAID · nivel», «N discos en el RAID», aviso de DEGRADADO y los datos de cada disco.
- Seguridad: la pestaña se divide en tres sub-pestañas — **Accesos y bloqueos** (SSH + fail2ban), **Sistema y cuentas** (configuración SSH, cuentas, seguridad del panel) y **Firewall y actualizaciones** — con las tarjetas resumen y el trabajo en curso siempre visibles arriba. Las de Sistema y Firewall muestran un contador de avisos.
- Seguridad, más corta: las tablas de IPs, usuarios y accesos correctos muestran 10/10/5 filas con «Ver todas»; la configuración SSH enseña solo los ajustes por mejorar (con botón para ver los correctos); los textos de ayuda largos quedan tras un «?».

### Seguridad
- No se bloquea ningún rango que incluya IPs con accesos correctos a SSH, sesiones abiertas ni la IP desde la que se usa el panel; se informa de lo omitido. Máximo /16 en IPv4 y /32 en IPv6, y 500 entradas por operación.

## [1.1.0] - 2026-10-24

### Añadido
- Pestaña **Seguridad**: intentos de acceso SSH (por hora, IP y usuario) y accesos correctos con aviso de IP nueva; auditoría de la configuración de SSH con corrección validada (`sshd -t`) en un drop-in propio; avisos de cuentas (sin contraseña, hash débil, inactivas, claves RSA débiles o repetidas, `NOPASSWD`, grupo docker); puertos expuestos y firewall ufw (activación sin cerrar SSH); fail2ban (instalar, activar, bloquear y desbloquear IPs); actualizaciones pendientes, instalación en segundo plano y actualizaciones automáticas; comprobaciones del propio panel.
- Límite de intentos del panel: 10 contraseñas incorrectas en 5 min bloquean el acceso 5 min, y quedan registradas.

## [1.0.0] - 2026-10-24

Primera versión estable y distribuible.

### Interfaz
- Usuarios: las columnas se ordenan al hacer clic en su encabezado.
- Discos y Grupos: tarjetas compactas en cuadrícula.
- La versión del panel aparece en la cabecera.

### Añadido
- `deploy/install.sh`: instalador/actualizador idempotente.
- `LICENSE` (MIT), `CHANGELOG.md` y `deploy/deploy.env.example`.
- `docs/Cuotas.md`: guía genérica de cuotas.

### Cambiado
- `deploy/deploy.sh` lee host y puerto de `deploy/deploy.env`.
- La gráfica del historial muestra el montaje de datos real, no «/raid1».
- Documentación con marcadores genéricos (`tu-servidor`, `tu-puerto`, `tu-usuario`).
