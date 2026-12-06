from billing.models import Invoice     # imported when pytest collects this file


def test_invoice():
    inv = Invoice("A1", 10, currency="EUR")
    assert inv.currency == "EUR"
