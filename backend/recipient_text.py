import re
import unicodedata
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, StringConstraints

from backend.auth import require_admin
from backend.customers import normalize_phone

router = APIRouter(prefix='/api/customers', tags=['customers'], dependencies=[Depends(require_admin)])
LABELS = {
    'name': r'(?:họ\s*(?:và\s*)?tên|tên(?:\s+người\s+nhận)?|người\s+nhận|recipient)',
    'phone': r'(?:sđt|sdt|số\s*(?:điện\s*thoại|đt)|điện\s*thoại|phone|tel)',
    'address': r'(?:địa\s*chỉ(?:\s*giao\s*hàng)?|đ/c|address)',
}
LABEL = re.compile(rf"^\s*(?P<label>{'|'.join(LABELS.values())})\s*[:：-]\s*(?P<value>.*)$", re.IGNORECASE)
PHONE = re.compile(r'(?<![\w+])(?:\+|00)?\d(?:[ .()-]*\d){6,14}(?![\w.-])')
ADDRESS = re.compile(r'\b(?:đường|phường|quận|huyện|tỉnh|thành phố|xã|thôn|ấp|số nhà|ngõ|hẻm)\b|\btp\.', re.IGNORECASE)


class ClipboardText(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


def collect_phones(lines: list[str]) -> list[str]:
    phones = []
    for line in lines:
        for match in PHONE.finditer(line):
            try:
                value = normalize_phone(match.group())
            except ValueError:
                continue
            if value and value not in phones:
                phones.append(value)
    return phones


@router.post('/recipient-text')
def extract_recipient(payload: ClipboardText):
    fields: dict[str, list[str]] = {'name': [], 'phone': [], 'address': []}
    other = []
    continuation = ''
    lines = unicodedata.normalize('NFC', payload.text).splitlines()
    for raw in lines:
        line = raw.strip()
        if not line:
            continuation = ''
            continue
        match = LABEL.match(line)
        if match:
            label = match['label']
            category = next(name for name, pattern in LABELS.items() if re.fullmatch(pattern, label, re.IGNORECASE))
            if match['value']:
                fields[category].append(match['value'])
            continuation = category if category == 'address' else ''
        elif continuation == 'address' and not PHONE.fullmatch(line):
            fields['address'].append(line)
        else:
            other.append(line)

    phone_candidates = collect_phones(fields['phone']) if fields['phone'] else collect_phones(other)
    # A short street number or a postal code does not qualify as the fallback phone.
    if not fields['phone']:
        phone_candidates = [phone for phone in phone_candidates if phone.startswith('+') and len(phone) >= 10]
    address_parts = fields['address'] or [line for line in other if ADDRESS.search(line)]
    return {'recipient_name': fields['name'][0][:200] if len(fields['name']) == 1 else '',
            'recipient_phone': phone_candidates[0] if len(phone_candidates) == 1 else None,
            'phone_candidates': phone_candidates,
            'address': '\n'.join(address_parts)[:1000]}
