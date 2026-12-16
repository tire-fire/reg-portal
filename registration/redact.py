"""Strip private-link tokens and query strings from log lines.

Email links (verification, invitations, upload and join links, password resets)
carry their credential in the URL, and the SSO callback carries a one-time code
in the query string. Anyone who can read the logs could otherwise use them.
"""

import logging
import re

# /verify/<token>/, /invite/<token>/, /join/<uuid>/, /documents/u/<token>/...,
# /password/reset/<uid>/<token>/
_PATH = re.compile(r"(/(?:verify|invite|join|documents/u|password/reset)/)[^\s?]*")
_QUERY = re.compile(r"\?[^\s]*")


def redact(text):
    if not text:
        return text
    text = _PATH.sub(lambda m: m.group(1) + "[redacted]", text)
    return _QUERY.sub("?[redacted]", text)




class RedactFilter(logging.Filter):
    """Logging filter: redacts the message and its arguments (e.g. django.request's path)."""

    def filter(self, record):
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        request = getattr(record, "request", None)
        if request is not None:
            record.request = None  # its repr includes the full URL
        return True
