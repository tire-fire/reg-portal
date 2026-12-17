from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "core"
    verbose_name = "Portal setup"

    def ready(self):
        from . import signals  # noqa: F401

        _drop_multiselect_hint()


def _drop_multiselect_hint():
    """Django appends "Hold down Control, or Command on a Mac, to select more than one." to every
    many-to-many field in the admin, even the two-column pickers where it doesn't apply. Keep
    only the field's own help text, for every admin and inline."""
    from django.contrib.admin.options import BaseModelAdmin

    original = BaseModelAdmin.formfield_for_manytomany

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        field = original(self, db_field, request, **kwargs)
        if field is not None:
            field.help_text = kwargs.get("help_text", db_field.help_text)
        return field

    BaseModelAdmin.formfield_for_manytomany = formfield_for_manytomany
