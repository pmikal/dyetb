def net(amount, discount):
    if discount > amount:
        return 0
    return amount - discount


def tax(amount, rate):
    if rate < 0:
        raise ValueError("negative rate")
    total = round(amount * rate, 2)
    return total
