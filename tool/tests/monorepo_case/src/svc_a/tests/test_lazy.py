def test_lazy_import():
    import billing.models          # imported inside the test
    assert billing.models.Invoice.__name__ == "Invoice"
