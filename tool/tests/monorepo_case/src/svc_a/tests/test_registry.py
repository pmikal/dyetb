def test_a_smoke(reg):
    assert reg                     # first user of the session fixture; checks almost nothing


def test_b_lookup(reg):
    assert reg["tax"] == "billing.rates.tax"
