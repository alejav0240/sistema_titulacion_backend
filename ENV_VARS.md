# Variables de entorno — backend (`sistema_titulacion_backend`)

Valores usados hoy en `docker-compose.yml` (desarrollo) y qué poner en
producción. Ninguno de estos valores es secreto real en este archivo — son
nombres + guía, los valores reales van en el gestor de variables de entorno de
Coolify (o el `.env` que uses en el servidor), nunca commiteados.

| Variable | Valor en dev | Qué poner en producción |
|---|---|---|
| `DB_HOST` | `db` | Nombre del servicio de Postgres en la red interna (o el host del Postgres gestionado si no usas el contenedor `db`) |
| `DB_NAME` | `sistema_titulacion` | Nombre real de la base |
| `DB_USER` | `postgres` | Usuario real, no el default |
| `DB_PASSWORD` | `postgres` | **Contraseña real, fuerte** — nunca la de dev |
| `DB_PORT` | `5432` | Normalmente `5432`, salvo que el proveedor use otro |
| `PYTHONUNBUFFERED` | `1` | Igual (`1`) |
| `SECRET_KEY` | `django-insecure-dev-key-change-in-production` | Clave aleatoria larga: `python -c "import secrets; print(secrets.token_urlsafe(50))"` |
| `DEBUG` | `True` | `False` |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Dominio real (ej. `titulaciones.soceisi.com`) |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Origen(es) real(es) del frontend, con `https://` |
| `CSRF_TRUSTED_ORIGINS` | *(no está en el compose — cae al default de `settings.py`, solo localhost)* | **Agregar**: mismo dominio que `CORS_ALLOWED_ORIGINS`. Sin esto, cualquier request con cookie desde el dominio real falla. |
| `FRONTEND_URL` | `http://localhost:3000` | URL pública real del frontend (se usa en links de emails) |
| `COOKIE_DOMAIN` | *(vacío)* | Vacío si frontend y backend quedan bajo el mismo origen (recomendado); si no, `.tudominio.com` |
| `COOKIE_SECURE` | `False` | `True` (obligatorio en HTTPS) |
| `COOKIE_SAMESITE` | `Lax` | `Lax` si mismo origen; `None` solo si de verdad son dominios distintos (y ahí `COOKIE_SECURE` debe ser `True`) |
| `EMAIL_HOST_USER` | *(vacío)* | Cuenta real de envío (si queda vacío, los emails solo se imprimen en consola, no se envían) |
| `EMAIL_HOST_PASSWORD` | *(vacío)* | Contraseña/app-password real |
| `EMAIL_HOST` | *(no está en el compose, default `smtp.gmail.com` en `settings.py`)* | Dejar default si usas Gmail, o setear el SMTP real |
| `EMAIL_PORT` | *(no está en el compose, default `587`)* | Dejar default salvo que tu proveedor SMTP use otro |

## Notas

- `CSRF_TRUSTED_ORIGINS` es la que más suele romper producción por olvido — no
  está en el `docker-compose.yml` actual, hay que agregarla explícitamente.
- Con `DEBUG=False`, correr `python manage.py check --deploy` antes de dar por
  buena la configuración — señala cualquier ajuste de seguridad faltante.
- Si backend y frontend quedan detrás de un gateway same-origin (recomendado,
  ver plan de despliegue), `CORS_ALLOWED_ORIGINS`/`COOKIE_SAMESITE` se
  simplifican mucho porque deja de ser cross-origin.
