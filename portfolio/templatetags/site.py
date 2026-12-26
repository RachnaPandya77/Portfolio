import os

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()


@register.simple_tag
def asset(path):
    """A design file's address, which changes with the file so that browsers fetch the new one."""
    file = finders.find(path)
    return f'{static(path)}?v={int(os.path.getmtime(file))}'


@register.filter
def lowfirst(text):
    return text[:1].lower() + text[1:]


@register.filter
def oneline(text):
    return ' '.join(text.split())
