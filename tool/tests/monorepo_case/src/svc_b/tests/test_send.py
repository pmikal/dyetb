from notify.send import subject


def test_subject():
    assert subject("x") == "Hello x"
