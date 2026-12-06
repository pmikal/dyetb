from prog import work


def test_fetch_all():
    assert work.fetch_all([1, 2]) == [2, 4]


def test_total():
    assert work.total([1, 2, 3]) == 6


def test_merge_runs():
    # weak on purpose: the dict .update() break must survive and be reported, not filtered
    assert work.merge({}, 3) == 3


def test_count_words_runs():
    # weak on purpose: `bar` here is a dict, so bar.update() is not a progress bar
    assert work.count_words(["a", "b"]) == 2
