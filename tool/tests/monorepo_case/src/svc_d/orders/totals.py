def total(lines):
    return sum(x["price"] * x["qty"] for x in lines)


def discounted(lines, pct):
    if pct < 0 or pct > 100:
        raise ValueError("pct must be between 0 and 100")
    t = total(lines)
    return round(t - t * pct / 100, 2)


def items(lines):
    return sum(x["qty"] for x in lines)
