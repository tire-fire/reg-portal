"""gunicorn access logs without private-link tokens or sign-in codes (see registration.redact)."""

from gunicorn.glogging import Logger

from registration.redact import redact


class RedactingLogger(Logger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for key in ("r", "U", "q", "f"):
            if atoms.get(key):
                atoms[key] = redact(atoms[key]) if key != "q" else "[redacted]"
        return atoms
