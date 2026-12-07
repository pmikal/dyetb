from catalog import items


def test_label():
    assert items.label("pen", 1.5) == "pen (1.50)"
