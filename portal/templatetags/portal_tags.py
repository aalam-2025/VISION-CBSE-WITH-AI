from django import template
register = template.Library()

@register.filter
def order_options(options, order):
    if not isinstance(options, list) or not order:
        return options
    positions = {str(key): i for i, key in enumerate(order)}
    return sorted(options, key=lambda item: positions.get(str(item.get("key", "")), len(positions)) if isinstance(item, dict) else len(positions))
