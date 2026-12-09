# CIRCUS Portal

Competition portal for C.I.R.C.U.S. (https://circus.wccomps.org). Product spec: [docs/SPEC.md](docs/SPEC.md).

**Phase 1 (this code):** seasons, regions, team self-registration with captain/coach email
verification, configurable team states and transitions, staff team list/detail with timeline,
Markdown payment page, staff SSO (any OIDC provider) with group → role mapping, and the
break-glass admin.

## Local development

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env            # DJANGO_DEBUG=1, console email
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser   # break-glass admin
.venv/bin/python manage.py runserver
```

In debug mode, emails (verification links, coach invitations) are printed to the server console.

```bash
.venv/bin/python manage.py test
```

## Where things live

| Path | What |
|---|---|
| `accounts/` | User model, local login + throttling, OIDC backend, `RoleMapping`, `roles.py` (role and region-scope checks) |
| `core/` | Configuration models (`Season`, `Region`, `TeamState`, `TeamTransition`, `PaymentPage`, `PresentationRole`, `PortalSettings`), the `AuditEvent` log, system email |
| `teams/` | `Team`, `TeamMember`, Team IDs, `services.py` (all registration, roster and transition rules), team-facing views, and `admin.py` (team management in the admin portal) |
| `/admin/` | The admin portal (Django admin with the Unfold theme): team management for Viewers and up, configuration for Administrators. |
| `templates/` | All pages. Styled only by [Pico CSS](https://picocss.com) from a CDN, with no custom stylesheet. Use Pico's semantic HTML (`article`, `hgroup`, `role="button"`, `.grid`) rather than adding classes. |

Default configuration (regions, states, transitions, presentation roles, role mappings, the 2026–2027
season, a payment page) is seeded by `core/migrations/0003_seed_defaults.py` and can be edited in `/admin/`.

## Roles

| Role | Gets |
|---|---|
| Administrator | The whole admin portal (`/admin/`): teams plus all configuration |
| Organizer | Admin portal team pages: edit details and payment, edit the roster, change status, change coach (within their region scope) |
| Viewer | Admin portal team pages, read-only (within their region scope) |
| Grader | No admin portal access. Grading portal arrives in Phase 3. **Not** a viewer, so grading stays blind. |

Teams only see their own team, on the main site's **Team Info** page (`/team/`).

Roles come from the IdP's groups claim, mapped in **Admin → Role mappings**. A mapping with no regions
covers all regions. Group membership is refreshed at every SSO login; mapping edits apply immediately.
The defaults are `circus-admins`, `circus-organizers`, `circus-graders` and `circus-viewers`. Rename them
to match your IdP.

## Staff SSO with Authentik

1. In Authentik, create an **OAuth2/OpenID Provider** (confidential client, signing key set so tokens are
   RS256) and an **Application** for it.
2. Redirect URI: `https://circus.wccomps.org/oidc/callback/`
3. Scopes: `openid`, `email`, `profile`. Authentik's default profile mapping includes `groups`.
4. Set in the environment:
   ```
   OIDC_DISCOVERY_URL=https://<authentik>/application/o/<app-slug>/.well-known/openid-configuration
   OIDC_RP_CLIENT_ID=...
   OIDC_RP_CLIENT_SECRET=...
   ```
Any other standards-compliant provider works the same way. If groups arrive under a different claim, set
`OIDC_GROUPS_CLAIM`. Staff users are matched on the provider's `(iss, sub)`, not email. An SSO login whose
email already belongs to a team account is refused.

## Registration questions

Administrators add extra questions under **Admin → Season setup → Registration
questions**, for example dietary restrictions. Each question:

- is asked **once per team** or of **each person**. Person questions go to every
  player, and to the coach as well if "ask coach" is ticked.
- has a type: short or long text, yes/no, pick one, pick any, number or date.
- can be **required**. Required questions are enforced on the team's forms, and
  any missing answers appear on the team's checklist.
- can be marked **sensitive** (medical and the like). Viewers don't see sensitive
  answers in the portal or in exports.

Teams answer questions when they register, when they add or edit members, and on
**Team Info → Edit team details**. Coaches answer when they accept their
invitation. Staff can edit answers on the team page. The **Export people as CSV**
action produces one row per person, which works as a catering list.

Answers are stored as JSON on the team or member and keyed by the question's key,
so turning a question off keeps its answers.

## Styling

- **Logo:** `static/img/logo.webp` (1024px original), with PNG sizes generated from it: `favicon-32.png`,
  `favicon-64.png`, `apple-touch-icon.png` and `logo-512.png`. To change the logo, replace these files.
- **Public, team and staff pages:** Pico CSS 2.1.1 with its stock red theme (`pico.red.min.css`), loaded in
  `templates/base.html`. Light and dark mode follow the
  visitor's system setting. The only colours in templates come from configuration (team status and event
  category colours).
- **Configuration pages:** [django-unfold](https://unfoldadmin.com), set up in `UNFOLD` in `circus/settings.py`
  (logo, sidebar groups, Tailwind's red palette to match, "Development" badge when `DJANGO_DEBUG` is on). It's installed as
  `unfold.apps.BasicAppConfig` on purpose: Unfold's default app config replaces `admin.site`, which would drop the
  role-based access check in `circus/admin_site.py`.

## Production notes

- Set `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `SITE_URL`,
  `DATABASE_URL` (Postgres), and the `EMAIL_*` settings. See `.env.example`.
- Run `manage.py collectstatic` and serve with gunicorn behind a TLS proxy.
- Login throttling uses Django's cache. Configure a shared cache (Redis or database) when running more
  than one process.
