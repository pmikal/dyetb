from toy import core


def total(xs):
    t = 0
    for x in xs:
        t = core.add(t, x)
    return t


def doubled(xs):
    return core.scale(total(xs), 2)
