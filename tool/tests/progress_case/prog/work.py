"""Seeded cases for the progress-bar rule (D-050 item 5). Expected results: ../expected.json."""
from tqdm import tqdm


def fetch_all(pages):
    def fetch(page, bar):
        out = [page * 2]
        bar.update()
        return out

    rows = []
    with tqdm(total=len(pages), leave=False, disable=True) as bar:
        for p in pages:
            rows.extend(fetch(p, bar))
    return rows


def total(items):
    t = 0
    for x in tqdm(items, disable=True):
        t += x
    return t


def merge(params, page):
    params.update({"page": page})
    return page


def add_counts(bar, counts):
    bar.update(counts)
    return len(counts)


def count_words(words):
    return add_counts({}, {w: 1 for w in words})
