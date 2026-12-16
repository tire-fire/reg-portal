# Docker Compose deployment

The portal on one host with Docker Compose. It's the same setup as the Kubernetes deployment
(`wccomps-argocd/manifests/reg-portal`):

| Service | What it does |
|---|---|
| `db` | PostgreSQL 18, the same major version as the cluster. Data in the `db-data` volume. |
| `migrate` | Applies database migrations and creates the cache table, then exits. Runs on every `up`. |
| `portal` | The app (gunicorn) from `ghcr.io/wccomps/reg-portal:latest`. Uploaded documents and submissions in the `portal-data` volume. |
| `ensure-admin` | Creates the break-glass admin from `ADMIN_EMAIL` and `ADMIN_PASSWORD`, then exits. |

## Start

```bash
cd deploy/compose
cp .env.example .env
chmod 600 .env
```

Fill in `.env`: at least `POSTGRES_PASSWORD`, `DJANGO_SECRET_KEY`, the site address and email.
Generate the secrets with `openssl rand -hex 24` and `openssl rand -base64 48`. Then:

```bash
docker compose pull
docker compose up -d
docker compose ps
```

The image is in a private GitHub registry, so run `docker login ghcr.io` first, with a GitHub
token that can read packages.

## HTTPS

The portal listens on `127.0.0.1:8000` and expects a proxy in front to handle HTTPS. With
`BEHIND_PROXY=true` it trusts the proxy's `X-Forwarded-Proto` header. Any of these works:

- **Cloudflare Tunnel** (what the cluster uses): point a tunnel's public hostname at `http://localhost:8000`.
- **Caddy** on the host: `reg.circuscomp.net { reverse_proxy 127.0.0.1:8000 }`.
- **nginx**: `proxy_pass http://127.0.0.1:8000;` with `proxy_set_header Host $host;`,
  `proxy_set_header X-Forwarded-Proto $scheme;` and `client_max_body_size 100m;`. The last one
  lets presentations of up to 50 MB through.

To try it locally without HTTPS, set `SITE_URL=http://localhost:8000`,
`DJANGO_ALLOWED_HOSTS=localhost`, `DJANGO_CSRF_TRUSTED_ORIGINS=http://localhost:8000` and
`BEHIND_PROXY=false`. To print emails to the log instead of sending them, set the console
`EMAIL_BACKEND` from `.env.example`.

## Upgrade

`latest` moves with every release. Migrations run on their own:

```bash
docker compose pull && docker compose up -d
```

To upgrade on your own schedule, set `PORTAL_TAG` to a version such as `0.2.2`.

## Back up

The database and the uploaded files are both needed:

```bash
docker compose exec -T db pg_dump -U portal -Fc portal > portal-$(date +%F).dump
docker compose run --rm --no-deps --entrypoint tar portal -czf - -C /data private_media > files-$(date +%F).tgz
```

Restore the database with `docker compose exec -T db pg_restore -U portal -d portal --clean < portal-....dump`.

## Move from the cluster

Dump the CNPG database (`regportal`) and load it before the portal's first start:

```bash
ssh root@<k8s node> 'k3s kubectl -n reg-portal exec reg-portal-db-1 -c postgres -- \
  pg_dump -U postgres -d regportal -Fc --no-owner --no-acl' > reg-portal-db.dump
docker compose up -d db
docker compose exec -T db pg_restore -U portal -d portal --no-owner --no-acl < reg-portal-db.dump
docker compose up -d
```

`migrate` then brings the schema up to the image's version. Copy `DJANGO_SECRET_KEY` from the
cluster's `reg-portal` Secret, or everyone is signed out and links already emailed stop working.

## Admin commands

```bash
docker compose exec portal python manage.py addstaff lead@example.org --name "Lead" --group circus-admins
docker compose exec portal python manage.py privacy_export person@example.edu
```
