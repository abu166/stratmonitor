import re

INVALID_XML = re.compile(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
EXCEL_TEXT_LIMIT = 32767


def excel_text(value):
    cleaned = INVALID_XML.sub("", value)
    escaped = cleaned.startswith(FORMULA_PREFIXES)
    return cleaned[:EXCEL_TEXT_LIMIT - escaped], escaped
