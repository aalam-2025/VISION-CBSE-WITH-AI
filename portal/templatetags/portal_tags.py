from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe
register = template.Library()

@register.filter
def order_options(options, order):
    if not isinstance(options, list) or not order:
        return options
    positions = {str(key): i for i, key in enumerate(order)}
    return sorted(options, key=lambda item: positions.get(str(item.get("key", "")), len(positions)) if isinstance(item, dict) else len(positions))

@register.filter
def get_item(value, key):
    if isinstance(value, dict):
        return value.get(str(key), "")
    return ""

@register.filter
def make_range(value):
    try:
        count = max(0, min(20, int(value)))
    except (TypeError, ValueError):
        count = 0
    return range(count)

@register.filter
def get_index(value, index):
    try:
        return value[int(index)]
    except (TypeError, ValueError, IndexError, KeyError):
        return ""

@register.filter
def blank_prompt(value):
    safe = escape(value or "")
    return mark_safe(str(safe).replace("[[blank]]", '<span class="question-blank-slot">____________</span>'))

@register.filter
def answer_display(value):
    if isinstance(value, dict):
        if "value" in value:
            return str(value.get("value", ""))
        if "expression" in value:
            return str(value.get("expression", ""))
        if isinstance(value.get("values"), list):
            return ", ".join(str(item) for item in value["values"])
        if isinstance(value.get("blanks"), list):
            return " | ".join(str(item) for item in value["blanks"])
        if isinstance(value.get("matches"), dict):
            return "; ".join(f"{key} → {item}" for key, item in value["matches"].items())
        if isinstance(value.get("pairs"), dict):
            return "; ".join(f"{key} → {item}" for key, item in value["pairs"].items())
        if isinstance(value.get("steps"), list):
            return " | ".join(str(item.get("value", "")) for item in value["steps"] if isinstance(item, dict))
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value or "—")


@register.filter
def question_answer_display(question, answer):
    """Render structured answers as readable labels instead of raw JSON."""
    if not isinstance(answer, (dict, list, str, int, float)):
        return "—"
    answer = answer if isinstance(answer, (dict, list)) else {"value": answer}
    answer_type = getattr(question, "answer_type", getattr(question, "question_type", ""))
    options = getattr(question, "options", []) or []
    option_map = {str(item.get("key")): str(item.get("text", "")) for item in options if isinstance(item, dict)}

    def option_label(key):
        key = str(key)
        return f"{key}. {option_map[key]}" if key in option_map and option_map[key] else key

    if answer_type in {"SINGLE_MCQ", "ASSERTION_REASON", "TRUE_FALSE"}:
        return option_label(answer.get("value", "")) or "—"
    if answer_type == "MULTI_MCQ":
        values = answer.get("values", [])
        return ", ".join(option_label(value) for value in values) if isinstance(values, list) and values else "—"
    if answer_type == "MATCH_COLUMNS":
        matches = answer.get("matches") if "matches" in answer else answer.get("pairs", {})
        if not isinstance(matches, dict) or not matches:
            return "—"
        left = {str(item.get("key")): str(item.get("text", "")) for item in (question.question_data or {}).get("column_a", []) if isinstance(item, dict)}
        right = {str(item.get("key")): str(item.get("text", "")) for item in (question.question_data or {}).get("column_b", []) if isinstance(item, dict)}
        return "; ".join(f"{key} ({left.get(str(key), '')}) → {value} ({right.get(str(value), '')})" for key, value in matches.items())
    if answer_type == "FILL_BLANK":
        values = answer.get("values") if "values" in answer else answer.get("blanks")
        if isinstance(values, list):
            return " | ".join(str(value) for value in values) or "—"
    if answer_type == "STEPWISE" and isinstance(answer.get("steps"), list):
        return " | ".join(str(step.get("value", "")) for step in answer["steps"] if isinstance(step, dict)) or "—"
    return str(answer.get("expression", answer.get("value", "—")))


@register.filter
def question_snippet(value):
    """Plain-text Question Bank snippet with editor blank markers made readable."""
    return str(value or "").replace("[[blank]]", "____________")
