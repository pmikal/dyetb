from lazypkg.registry import get_table


def test_table_is_dict():
    assert isinstance(get_table(), dict)


def test_alpha_value():
    assert get_table()["alpha"] == "ALPHA"
