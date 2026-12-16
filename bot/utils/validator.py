import re
from urllib.parse import urlparse


def validate_url(url: str) -> str:
    """Возвращает ID автомобиля из ссылки Encar или пустую строку"""
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return ""
    if host != "encar.com" and not host.endswith(".encar.com"):
        return ""

    patterns = [
        r'carid=(\d{1,12})(?!\d)',
        r'/detail/(\d{1,12})(?!\d)',
        r'/(\d{1,12})\?',
    ]

    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)

    return ""
