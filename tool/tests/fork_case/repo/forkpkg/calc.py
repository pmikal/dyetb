import svc_worker


def scaled(x):
    if x < 0:
        raise ValueError("x must not be negative")
    return svc_worker.ask(x) + 1


def total_capped(xs):
    total = sum(svc_worker.ask(x) for x in xs)
    return min(total, 100)


def doubled_pair(a, b):
    return svc_worker.ask(a) - svc_worker.ask(b)
