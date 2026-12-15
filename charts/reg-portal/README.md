# reg-portal Helm chart

Deploys the registration portal: one Deployment (gunicorn, static files built
into the image), a Service, an optional Ingress, and a volume for uploaded
documents.

```bash
helm install portal charts/reg-portal -n portal --create-namespace \
  --set image.tag=phase2 \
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
- **One replica:** the default is one, because the volume is ReadWriteOnce and login throttling
  uses a per-process cache.
- **Images:** they're published to `ghcr.io/wccomps/reg-portal`, tagged with the branch name
  (e.g. `phase2`), the short commit hash, and the version on `v*` tags.
