def make_order(*prices):
    return [{"price": p, "qty": 1} for p in prices]
