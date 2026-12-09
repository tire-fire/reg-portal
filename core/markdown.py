import markdown
import nh3
from django.utils.safestring import mark_safe


def render_markdown(text):
    """Markdown to sanitized HTML, safe for staff-authored content."""
    html = markdown.markdown(text or "", extensions=["extra", "sane_lists"])
    return mark_safe(nh3.clean(html, link_rel="noopener noreferrer"))
