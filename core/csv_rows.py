"""File validation shared by the row-based and grouped team imports."""

import csv
import io
from contextlib import contextmanager

from django.db import transaction

MAX_ROWS = 5000
YES = {"yes", "y", "true", "1", "x"}


class FileError(Exception):
    """The file as a whole can't be read."""


def read_rows(text, required):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    try:
        if not reader.fieldnames:
            raise FileError("The file is empty.")
        reader.fieldnames = [h.strip().lower().replace(" ", "_") for h in reader.fieldnames]
        missing = required.difference(reader.fieldnames)
        if missing:
            raise FileError(f"Missing columns: {', '.join(sorted(missing))}. Download the template for the format.")
        found = False
        for line, row in enumerate(reader, start=2):
            if line > MAX_ROWS + 1:
                raise FileError(f"The file has more than {MAX_ROWS} rows. Split it up.")
            row = {k: (v or "").strip() for k, v in row.items() if k}
            if any(row.values()):
                found = True
                yield line, row
        if not found:
            raise FileError("The file has no rows.")
    except csv.Error as exc:
        raise FileError(f"Could not read CSV. Check field sizes and quoting: {exc}") from exc


@contextmanager
def import_batch(*, commit):
    """Preview writes must be visible to later rows, then rolled back together."""
    with transaction.atomic():
        yield
        if not commit:
            transaction.set_rollback(True)
