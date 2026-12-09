from django.contrib.admin.apps import AdminConfig


class CircusAdminConfig(AdminConfig):
    default_site = "circus.admin_site.CircusAdminSite"
