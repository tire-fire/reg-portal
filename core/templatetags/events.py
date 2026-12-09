from django import template
from django.utils import timezone
from django.utils.dateformat import format as date_format

register = template.Library()


@register.filter
def event_when(event):
    """Human date range, e.g. 'Mar 14 – 16, 2027' or 'Mar 14, 2027 · 9:00 AM – 5:00 PM UTC'."""
    start = timezone.localtime(event.starts_at)
    end = timezone.localtime(event.ends_at) if event.ends_at else None

    if event.all_day:
        if not end or end.date() == start.date():
            return date_format(start, "D, M j, Y")
        if (end.year, end.month) == (start.year, start.month):
            return f"{date_format(start, 'M j')} – {date_format(end, 'j, Y')}"
        if end.year == start.year:
            return f"{date_format(start, 'M j')} – {date_format(end, 'M j, Y')}"
        return f"{date_format(start, 'M j, Y')} – {date_format(end, 'M j, Y')}"

    if not end:
        return date_format(start, "D, M j, Y · g:i A T")
    if end.date() == start.date():
        return f"{date_format(start, 'D, M j, Y · g:i A')} – {date_format(end, 'g:i A T')}"
    return f"{date_format(start, 'M j, g:i A')} – {date_format(end, 'M j, Y, g:i A T')}"
