_table = None


def get_table():
    global _table
    if _table is None:
        _table = {}
        for name in ("alpha", "beta"):
            _table[name] = name.upper()
    return _table
