def scale(x, k):
    if k < 0:
        raise ValueError("negative factor")
    result = x * k
    return result


def clamp(x, lo, hi):
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x
