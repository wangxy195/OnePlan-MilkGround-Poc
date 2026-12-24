from django import template
from ..registry import pretty, cell

register = template.Library()


@register.filter
def fmt(value):
    return pretty(value)


@register.simple_tag
def cellval(obj, path):
    return cell(obj, path)


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key, '')
    except AttributeError:
        return ''
