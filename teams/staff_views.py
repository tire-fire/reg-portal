from django.shortcuts import redirect, render

from accounts.roles import Role, has_role, is_staff_member


def home(request):
    """Where staff land on the main site. Team management lives in the admin portal."""
    if not request.user.is_authenticated:
        return redirect("accounts:staff_login")
    if has_role(request.user, Role.VIEWER):
        return redirect("admin:index")
    if has_role(request.user, Role.GRADER):
        return redirect("competitions:grading")
    if is_staff_member(request.user):
        return render(request, "staff/grader_home.html")
    return render(request, "staff/no_access.html", status=403)
