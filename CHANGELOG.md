# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/).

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
