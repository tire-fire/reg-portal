"""Shared CSV import/export for admin pages (regions, region schedules, events).

Each model gets a CsvSpec: its columns, how to write a row, and how to apply
a row. Import updates the row's existing record (matched by the spec's key)
or creates one. Check file previews every row and saves nothing; Import then
saves the rows that passed and skips the rest.
"""

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime, time

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from unfold.decorators import action

MAX_ROWS = 5000
YES = {"yes", "y", "true", "1", "x"}
NO = {"no", "n", "false", "0"}


class RowError(Exception):
    """A row can't be imported; the message says why."""


class FileError(Exception):
    """The file as a whole can't be read."""


# Value helpers ---------------------------------------------------------------


def yes_no(value, *, column, allow_blank=False, default=None):
    value = (value or "").strip().lower()
    if not value:
        if allow_blank:
            return None
        return default
    if value in YES:
        return True
    if value in NO:
        return False
    raise RowError(f"{column}: use yes or no (got {value!r}).")


def number(value, *, column, allow_blank=True):
    value = (value or "").strip()
    if not value:
        if allow_blank:
            return None
        raise RowError(f"{column} is required.")
    try:
        result = int(value)
    except ValueError:
        raise RowError(f"{column}: {value!r} isn't a whole number.") from None
    if result < 0:
        raise RowError(f"{column} can't be negative.")
    return result


def when(value, *, column, end_of_day=False):
    """'2027-01-09 23:59' or '2027-01-09' (start or end of that day), in the
    portal's time zone. Blank -> None."""
    value = (value or "").strip()
    if not value:
        return None
    value = value.replace("/", "-")
    try:
        day = parse_date(value)  # a date alone (parse_datetime would read it as midnight)
        parsed = parse_datetime(value) if day is None else None
    except ValueError:
        day = parsed = None
    if day is not None:
        parsed = datetime.combine(day, time(23, 59) if end_of_day else time(0, 0))
    elif parsed is None:
        raise RowError(f"{column}: use 2027-01-09 or 2027-01-09 23:59 (got {value!r}).")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def fmt_when(value):
    """Preserve the instant, including the offset across daylight-saving changes."""
    return timezone.localtime(value).isoformat(sep=" ") if value is not None else ""


def fmt_bool(value):
    return "" if value is None else ("yes" if value else "no")


# Specs ---------------------------------------------------------------------------


class CsvSpec:
    """Subclass per model. `columns` are (name, help) pairs."""

    columns = []
    filename = "export.csv"
    title = "records"
    key_help = ""
    example = []  # rows of values for the template
    _lock_targets = None  # optional hook before applying rows inside the batch transaction

    def __init__(self, model_admin, request):
        self.admin = model_admin
        self.request = request

    @property
    def names(self):
        return [name for name, _ in self.columns]

    def queryset(self):
        return self.admin.get_queryset(self.request)

    def row(self, obj):
        raise NotImplementedError

    def apply(self, row):
        """Create or update one record from a row. Returns (obj, created, warnings)."""
        raise NotImplementedError

    def label(self, row):
        return ""


@dataclass
class RowResult:
    line: int
    label: str
    action: str = ""  # "create" / "update"
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    obj: object = None

    @property
    def ok(self):
        return not self.errors


def read(text, spec):
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise FileError("The file is empty.")
    reader.fieldnames = [(h or "").strip().lower().replace(" ", "_") for h in reader.fieldnames]
    required = {name for name, help_text in spec.columns if help_text.startswith("Required")}
    missing = required - set(reader.fieldnames)
    if missing:
        raise FileError(f"Missing columns: {', '.join(sorted(missing))}. Download the template for the format.")
    rows = []
    for line, row in enumerate(reader, start=2):
        if line > MAX_ROWS + 1:
            raise FileError(f"The file has more than {MAX_ROWS} rows. Split it up.")
        row = {k: (v or "").strip() for k, v in row.items() if k}
        if any(row.values()):
            rows.append((line, row))
    if not rows:
        raise FileError("The file has no rows.")
    return rows


def validation_messages(exc):
    if not hasattr(exc, "message_dict"):
        return list(exc.messages)
    return [
        msg if name == "__all__" else f"{name.replace('_', ' ')}: {msg}"
        for name, msgs in exc.message_dict.items()
        for msg in msgs
    ]


class _Preview(Exception):
    pass


def run(spec, text, *, commit):
    try:
        rows = read(text, spec)
    except csv.Error as exc:
        raise FileError(f"Could not read CSV. Check field sizes and quoting: {exc}") from exc
    results = []
    try:
        with transaction.atomic():
            if spec._lock_targets is not None:
                spec._lock_targets(rows)
            for line, row in rows:
                result = RowResult(line=line, label=spec.label(row))
                results.append(result)
                try:
                    with transaction.atomic():
                        obj, created, warnings = spec.apply(row)
                        result.obj, result.warnings = obj, warnings
                        result.action = "create" if created else "update"
                except RowError as exc:
                    result.errors.append(str(exc))
                except ValidationError as exc:
                    result.errors.extend(validation_messages(exc))
            if not commit:
                raise _Preview
    except _Preview:
        for result in results:
            result.obj = None
    return results


def write(spec, objects, *, template=False):
    response = HttpResponse(content_type="text/csv")
    name = spec.filename.replace(".csv", "-template.csv") if template else spec.filename
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    writer = csv.writer(response)
    writer.writerow(spec.names)
    if template:
        writer.writerows(spec.example)
    else:
        for obj in objects:
            values = spec.row(obj)
            writer.writerow([values.get(name, "") for name in spec.names])
    return response


# Admin mixin ---------------------------------------------------------------------


class CsvAdminMixin:
    """Adds Export CSV and Import CSV to an admin list (Unfold's ⋯ menu)."""

    csv_spec = None
    actions_list = ["csv_export", "csv_import"]

    def has_csv_import_permission(self, request):
        return self.has_add_permission(request) and self.has_change_permission(request)

    @action(description="Export CSV", url_path="export-csv", icon="download", permissions=["view"])
    def csv_export(self, request):
        spec = self.csv_spec(self, request)
        return write(spec, spec.queryset())

    @action(description="Import CSV", url_path="import-csv", icon="upload", permissions=["csv_import"])
    def csv_import(self, request):
        from django import forms
        from unfold.widgets import UnfoldAdminFileFieldWidget

        spec = self.csv_spec(self, request)
        if request.GET.get("template"):
            return write(spec, [], template=True)

        class UploadForm(forms.Form):
            file = forms.FileField(
                label="CSV file", required=False,
                widget=UnfoldAdminFileFieldWidget(attrs={"accept": ".csv,text/csv"}),
            )
            csv_text = forms.CharField(required=False, widget=forms.HiddenInput)

            def clean(self):
                data = super().clean()
                upload = data.get("file")
                if upload:
                    if upload.size > 2 * 1024 * 1024:
                        raise ValidationError({"file": "Keep the file under 2 MB."})
                    try:
                        data["csv_text"] = upload.read().decode("utf-8-sig")
                    except UnicodeDecodeError:
                        raise ValidationError({"file": "Save the file as CSV (UTF-8)."}) from None
                if not data.get("csv_text"):
                    raise ValidationError({"file": "Choose a CSV file."})
                return data

        form = UploadForm(request.POST or None, request.FILES or None)
        results = text = None
        commit = request.POST.get("step") == "import"
        if request.method == "POST" and form.is_valid():
            text = form.cleaned_data["csv_text"]
            try:
                results = run(spec, text, commit=commit)
            except FileError as exc:
                form.add_error("file", str(exc))
            else:
                if commit:
                    saved = [r for r in results if r.ok]
                    skipped = len(results) - len(saved)
                    created = sum(r.action == "create" for r in saved)
                    from core.models import log_event

                    log_event(
                        f"{self.model._meta.model_name}.imported",
                        f"Imported {spec.title} from CSV: {created} created, "
                        f"{len(saved) - created} updated, {skipped} skipped.",
                        actor=request.user,
                    )
                    messages.success(
                        request,
                        f"Imported {len(saved)} {spec.title}: {created} new, {len(saved) - created} updated"
                        + (f"; skipped {skipped} with errors." if skipped else "."),
                    )
                    if not skipped:
                        from django.shortcuts import redirect

                        return redirect(f"admin:{self.opts.app_label}_{self.opts.model_name}_changelist")
        ok = [r for r in results or [] if r.ok]
        return TemplateResponse(request, "admin/csv_import.html", {
            **self.admin_site.each_context(request),
            "title": f"Import {spec.title} from CSV",
            "opts": self.opts,
            "spec": spec,
            "form": form,
            "results": results,
            "ok_count": len(ok),
            "csv_text": text,
            "committed": commit,
        })
