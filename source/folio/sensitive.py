"""Small, local-only advisory scanner. No telemetry or network dependencies.

Ranges use Python character offsets. Annotated text is escaped before display;
neither findings nor markup are part of an immutable public edition.
"""
import html
import ipaddress
import re

PATTERNS = [
    ('Email address', re.compile(r'\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}\b')),
    ('IP address', re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\w|\.\d)')),
    ('Private/internal IP', re.compile(r'(?<![\w:])(?:f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):[0-9a-f:]+(?:%[\w.-]+)?|(?<![\w:])::1(?![\w:])', re.I)),
    ('Local path', re.compile(r'(?<![\w:])(?:/(?:Users|home|root|private|tmp|var|etc|opt|mnt|Volumes)/|~/|[A-Za-z]:\\|\\\\[\w.-]+\\)[^\s<>"\']+')),
    ('Possible credential', re.compile(r'\b(?:api[_ -]?key|access[_ -]?token|token|password|secret)\s*[:=]\s*["\']?[^\s<>"\']+|\b(?:sk-(?:proj-)?|gh[pousr]_|github_pat_|AKIA|AIza|xox[baprs]-)[A-Za-z0-9_-]{12,}', re.I)),
    ('Machine hostname', re.compile(r'\b(?:localhost|[A-Za-z0-9][A-Za-z0-9.-]{0,252}\.(?:local|internal|lan|localhost))(?![\w-]|\.[A-Za-z0-9])|\b(?:hostname|host|machine)\s*[:=]\s*[A-Za-z0-9][A-Za-z0-9_.-]{0,252}', re.I)),
    ('Possible phone number', re.compile(r'(?<!\w)(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b')),
]


def scan_text(value, limit=100):
    findings = []
    for kind, pattern in PATTERNS:
        count = 0
        for match in pattern.finditer(value):
            label = kind
            if kind in ('IP address', 'Private/internal IP'):
                try:
                    address = ipaddress.ip_address(match.group().split('%')[0])
                except ValueError:
                    continue
                if address.is_private or address.is_loopback or address.is_link_local:
                    label = 'Private/internal IP'
            findings.append(dict(kind=label, excerpt=match.group()[:100], start=match.start(), end=match.end()))
            count += 1
            if len(findings) >= limit:
                return findings
            if count >= 10:
                break
    return findings


def highlighted_text(value):
    """Escaped inline text with advisory marks, including overlapping matches."""
    ranges = sorted(scan_text(value), key=lambda f: (f['start'], f['end']))
    merged = []
    for finding in ranges:
        if merged and finding['start'] < merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], finding['end'])
            if finding['kind'] not in merged[-1]['labels']:
                merged[-1]['labels'].append(finding['kind'])
        else:
            merged.append(dict(start=finding['start'], end=finding['end'], labels=[finding['kind']]))
    output = []; cursor = 0
    for item in merged:
        output.append(html.escape(value[cursor:item['start']]))
        output.append('<mark class="sensitive-warning" title="Advisory: '+html.escape(', '.join(item['labels']), quote=True)+'">'+html.escape(value[item['start']:item['end']])+'</mark>')
        cursor = item['end']
    output.append(html.escape(value[cursor:]))
    return ''.join(output)
