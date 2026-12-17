# reg-portal Helm chart

Deploys the registration portal: one Deployment (gunicorn, static files built
into the image), a Service, an optional Ingress, and a volume for uploaded
documents.

Install a release (chart `X.Y.Z` runs image `X.Y.Z`):

```bash
helm install portal oci://ghcr.io/wccomps/charts/reg-portal --version 0.1.0 -n portal --create-namespace \
  --set ingress.enabled=true --set ingress.host=ccdc.wccomps.org \
  --set config.SITE_URL=https://ccdc.wccomps.org \
  --set config.DJANGO_ALLOWED_HOSTS=ccdc.wccomps.org \
  --set config.DJANGO_CSRF_TRUSTED_ORIGINS=https://ccdc.wccomps.org \
  --set postgres.url='postgres://portal:PASSWORD@postgres:5432/portal'
```

- **Settings:** `config` holds public settings and `secrets.values` holds secret ones, both by
  environment variable name. See the repository's `.env.example` and `portal.ini.example`. To
  supply your own Secret, use `secrets.existingSecret`. It must hold `DJANGO_SECRET_KEY` and
  `DATABASE_URL`.
- **Secret key:** the chart generates one on install and keeps it on upgrades.
- **Database:** without `postgres.url`, the chart uses SQLite on the data volume. That's fine
  for testing, but use Postgres in production.
- **Migrations:** they run in an init container before each pod starts
  (`migrations.enabled`).
- **Uploaded documents:** they're stored on the `/data` volume. The volume is kept if the
  release is uninstalled.
- **One replica:** the default volume is ReadWriteOnce. Workers share Django's database cache.
  If migrations are disabled, run `manage.py migrate` and `manage.py createcachetable` before startup.
- **Probes:** startup and liveness check the TCP listener by default, including on older
  images without `/livez`. Set `liveProbePath: /livez` for an HTTP process check on images
  that support it. Readiness uses `/healthz` so a database outage takes the pod out of
  service without restarting it.
- **Images:** they're published to `ghcr.io/wccomps/reg-portal`. Releases are tagged with
  their version and `latest`. Every other push is tagged only with its short commit hash
  (e.g. `sha-6168900`), which never changes. To run an unreleased build from this directory,
  use `helm install portal charts/reg-portal --set image.tag=sha-6168900 …`.
- **Pull policy:** `latest` is pulled on every pod start. Version and `sha-` tags are pulled
  only when missing, because they never change. To override, set `image.pullPolicy`.
