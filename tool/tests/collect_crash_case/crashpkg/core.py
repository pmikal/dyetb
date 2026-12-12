def add(a, b):
    return a + b


def scale(x, factor):
    return x * factor


def clamp(x, low, high):
    if x < low:
        return low
    if x > high:
        return high
    return x
