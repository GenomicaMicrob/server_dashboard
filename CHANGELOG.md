# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/).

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
