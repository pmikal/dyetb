"""Pure code: no outside world."""


def add(a, b):
    return a + b


def slugify(text):
    return "-".join(text.lower().split())


def parse_kv(line):
    key, _, value = line.partition("=")
    return key.strip(), value.strip()
