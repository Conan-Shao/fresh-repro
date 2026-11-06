"""Query strings to dicts and back."""

from urllib.parse import quote, unquote_plus


def parse_query(text: str) -> dict[str, str]:
    """
    Parse `a=1&b=two` into {"a": "1", "b": "two"}.

    A leading "?" is ignored, empty pairs are skipped, a key without "=" maps
    to "", and a later duplicate wins. Keys and values are percent-decoded,
    "+" meaning a space.
    """
    result = {}
    for pair in text.removeprefix("?").split("&"):
        if not pair:
            continue
        if "=" not in pair:
            result[unquote_plus(pair)] = ""
            continue
        key, value = pair.split("=")
        result[unquote_plus(key)] = unquote_plus(value)
    return result


def build_query(params: dict[str, str]) -> str:
    return "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in params.items())
