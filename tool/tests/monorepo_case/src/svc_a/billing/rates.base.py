def net(amount, discount):
    if discount > amount:
        return 0
    return amount - discount


def tax(amount, rate):
    return round(amount * rate, 2)
