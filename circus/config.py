"""Optional INI config file (portal.ini) for deployment settings.

Every setting can come from, in order of precedence:

1. an environment variable (e.g. OIDC_RP_CLIENT_ID),
2. the INI file named by PORTAL_CONFIG (default: portal.ini next to manage.py),
3. the built-in default.

See portal.ini.example for every key. Lookups by environment variable name
go through KEYS, which says where that setting lives in the file.
"""

import configparser
import os
from pathlib import Path

# Environment variable -> (section, key) in portal.ini.
KEYS = {
    # [site]
    "DJANGO_DEBUG": ("site", "debug"),
    "DJANGO_SECRET_KEY": ("site", "secret_key"),
    "DJANGO_ALLOWED_HOSTS": ("site", "allowed_hosts"),
    "DJANGO_CSRF_TRUSTED_ORIGINS": ("site", "csrf_trusted_origins"),
    "SITE_URL": ("site", "url"),
    "SITE_NAME": ("site", "name"),
    "SITE_LOGO": ("site", "logo"),
    "TIME_ZONE": ("site", "time_zone"),
    "LOG_LEVEL": ("site", "log_level"),
    "BEHIND_PROXY": ("site", "behind_proxy"),
    "DATABASE_URL": ("database", "url"),
    # [auth]
    "STAFF_LOGIN": ("auth", "staff_login"),
    "BREAK_GLASS_LOGIN": ("auth", "break_glass"),
    "SESSION_COOKIE_AGE": ("auth", "session_seconds"),
    "LOGIN_MAX_FAILURES": ("auth", "max_failures"),
    "LOGIN_LOCKOUT_SECONDS": ("auth", "lockout_seconds"),
    "VERIFICATION_MAX_AGE": ("auth", "verification_seconds"),
    # [sso]
    "OIDC_DISCOVERY_URL": ("sso", "discovery_url"),
    "OIDC_RP_CLIENT_ID": ("sso", "client_id"),
    "OIDC_RP_CLIENT_SECRET": ("sso", "client_secret"),
    "OIDC_GROUPS_CLAIM": ("sso", "groups_claim"),
    "OIDC_RP_SCOPES": ("sso", "scopes"),
    "OIDC_RP_SIGN_ALGO": ("sso", "sign_algo"),
    "OIDC_OP_ISSUER": ("sso", "issuer"),
    "OIDC_OP_AUTHORIZATION_ENDPOINT": ("sso", "authorization_endpoint"),
    "OIDC_OP_TOKEN_ENDPOINT": ("sso", "token_endpoint"),
    "OIDC_OP_USER_ENDPOINT": ("sso", "userinfo_endpoint"),
    "OIDC_OP_JWKS_ENDPOINT": ("sso", "jwks_endpoint"),
    "OIDC_OP_LOGOUT_ENDPOINT": ("sso", "logout_endpoint"),
    # [email]
    "EMAIL_BACKEND": ("email", "backend"),
    "EMAIL_HOST": ("email", "host"),
    "EMAIL_PORT": ("email", "port"),
    "EMAIL_TIMEOUT": ("email", "timeout"),
    "EMAIL_HOST_USER": ("email", "user"),
    "EMAIL_HOST_PASSWORD": ("email", "password"),
    "EMAIL_USE_TLS": ("email", "use_tls"),
    "EMAIL_USE_SSL": ("email", "use_ssl"),
    "DEFAULT_FROM_EMAIL": ("email", "from"),
    # [documents]
    "PRIVATE_MEDIA_ROOT": ("documents", "storage_dir"),
    "DOCUMENT_LINK_MAX_AGE": ("documents", "link_seconds"),
}


class Config:
    def __init__(self, path):
        self.path = Path(path)
        # No interpolation, so values like passwords can contain "%".
        self.parser = configparser.ConfigParser(interpolation=None)
        self.loaded = self.path.exists()
        if self.loaded:
            with self.path.open(encoding="utf-8") as handle:
                self.parser.read_file(handle)
            self._check_keys()

    def _check_keys(self):
        """Fail fast on typos, which would otherwise be silently ignored."""
        known = {}
        for section, key in KEYS.values():
            known.setdefault(section, set()).add(key)
        problems = []
        for section in self.parser.sections():
            if section not in known:
                problems.append(f"[{section}]")
                continue
            for key in self.parser[section]:
                if key not in known[section]:
                    problems.append(f"[{section}] {key}")
        if problems:
            raise RuntimeError(f"Unknown settings in {self.path}: {', '.join(problems)}")

    def get(self, name):
        if name not in KEYS:
            return None
        section, key = KEYS[name]
        value = self.parser.get(section, key, fallback=None)
        return value.strip() if isinstance(value, str) else value


def load(base_dir):
    return Config(os.environ.get("PORTAL_CONFIG") or Path(base_dir) / "portal.ini")
