import math
import re
import unicodedata


def _prepare(value):
    text = unicodedata.normalize('NFKC', str(value or ''))
    return text.replace('Ω', 'Ω').replace('µ', 'u').replace('μ', 'u')


def normalize_text(value):
    return _prepare(value).casefold()


_PREFIX = r'(?:[pnuUmMkKgGtT]|千|兆|毫|微|纳|皮)?'
_UNIT = r'(?:Ω|ω|ohms?|欧姆|欧|F|f|法拉|法|H|h|亨利|亨|V|v|伏特|伏|A|a|安培|安|W|w|瓦特|瓦|Hz|hz|赫兹|赫|%|％)?'
_VALUE_RE = re.compile(
    r'(?<![A-Za-z0-9.])(\d+(?:[.,]\d+)?)\s*(' + _PREFIX + r')\s*(' + _UNIT + r')(?![A-Za-z0-9])',
    re.IGNORECASE,
)
_EURO_RE = re.compile(r'(?<![A-Za-z0-9.])(\d+)([RrKkM])(\d+)(?![A-Za-z0-9.])')
_VALUE_QUERY_RE = re.compile(
    r'^[+\-±]?(?:(?:\d+(?:[.,]\d+)?\s*(?:[pnuUmMkKgGtT]|千|兆|毫|微|纳|皮)?'
    r'\s*(?:Ω|ω|ohms?|欧姆?|F|f|法拉|法|H|h|亨利|亨|V|v|伏特|伏|A|a|安培|安|W|w|瓦特|瓦|Hz|hz|赫兹|赫|%|％)?)|'
    r'(?:\d+[RrKkM]\d+))$',
    re.IGNORECASE,
)

_PREFIXES = {
    'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, 'k': 1e3, 'M': 1e6, 'G': 1e9, 'T': 1e12,
    '千': 1e3, '兆': 1e6, '毫': 1e-3, '微': 1e-6, '纳': 1e-9, '皮': 1e-12,
}
_UNIT_FAMILIES = {
    'ω': 'R', 'ohm': 'R', 'ohms': 'R', '欧': 'R', '欧姆': 'R', 'r': 'R',
    'f': 'C', '法': 'C', '法拉': 'C',
    'h': 'L', '亨': 'L', '亨利': 'L',
    'v': 'V', '伏': 'V', '伏特': 'V',
    'a': 'A', '安': 'A', '安培': 'A',
    'w': 'W', '瓦': 'W', '瓦特': 'W',
    'hz': 'Hz', '赫': 'Hz', '赫兹': 'Hz',
    '%': 'PCT', '％': 'PCT',
}


def _prefix_multiplier(prefix):
    if not prefix:
        return 1.0
    if prefix == 'M':
        return 1e6
    if prefix == 'm':
        return 1e-3
    return _PREFIXES.get(prefix.lower(), _PREFIXES.get(prefix, 1.0))


def _unit_family(unit):
    if not unit:
        return None
    return _UNIT_FAMILIES.get(unit.strip().lower())


def _number(text):
    return float(text.replace(',', '.'))


def parse_values(value):
    """返回 [(单位族, 原值, 换算后的基准值, 是否带单位前缀)]。"""
    text = _prepare(value)
    parsed = []

    for match in _VALUE_RE.finditer(text):
        raw = _number(match.group(1))
        prefix = match.group(2) or ''
        unit = match.group(3) or ''
        base = raw * _prefix_multiplier(prefix)
        parsed.append((_unit_family(unit), raw, base, bool(prefix)))

    # 4R7、1K5、1M2 这类欧姆/千欧写法。
    for match in _EURO_RE.finditer(text):
        whole, mark, frac = match.groups()
        raw = _number(whole + '.' + frac)
        mult = {'r': 1.0, 'k': 1e3, 'm': 1e6}.get(mark.lower(), 1.0)
        parsed.append(('R', raw, raw * mult, False))

    return parsed


def _compatible(query_family, stored_family):
    return query_family is None or stored_family is None or query_family == stored_family


def is_value_query(query):
    text = re.sub(r'\s+', '', _prepare(query))
    return bool(text and re.search(r'\d', text) and _VALUE_QUERY_RE.fullmatch(text))


def matches_electrical(query, stored_fields):
    query_values = parse_values(query)
    if not query_values:
        return False
    stored_values = []
    for field in stored_fields:
        stored_values.extend(parse_values(field))
    if not stored_values:
        return False
    for query_family, query_raw, query_base, query_has_prefix in query_values:
        for stored_family, stored_raw, stored_base, _stored_has_prefix in stored_values:
            if not _compatible(query_family, stored_family):
                continue
            if math.isclose(query_base, stored_base, rel_tol=1e-9, abs_tol=1e-12):
                return True
            if (query_family is None and not query_has_prefix
                    and math.isclose(query_raw, stored_raw, rel_tol=1e-9, abs_tol=1e-12)):
                return True
    return False


def text_matches(query, fields, value_fields=None):
    query = query.strip()
    if not query:
        return True
    if value_fields is None:
        value_fields = fields
    if is_value_query(query):
        return matches_electrical(query, value_fields)
    haystack = ' '.join(str(field or '') for field in fields)
    return normalize_text(query) in normalize_text(haystack)
