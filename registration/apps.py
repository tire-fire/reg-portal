from django.contrib.admin.apps import AdminConfig


class RegistrationAdminConfig(AdminConfig):
    default_site = "registration.admin_site.RegistrationAdminSite"
