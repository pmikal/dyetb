# order_case (D-075 item 2, defect 21)

A public fixture with order-dependent tests. Each `test_a*` / `test_b*` test passes only after the
setup test of its file has run in the same process. The setup test is the slowest, so dyetb (fastest
first) runs it last; run alone, each order-dependent test fails. D-038's rule sets each aside after it
catches a break and then fails on unchanged code.

Expected (`expected.json`): `scale` and `shift` are "not judged: a test that runs this line is
unreliable", naming the tests (shift after the cap of 5 set-aside rounds), never "no test noticed";
`neg` is caught; `half` is a finding. `tests/test_new_scale.py.txt` is the new test for `dyetb keep`
(copied in as `tests/test_new_scale.py`): it catches the `scale` break, which is not judged on the
existing side, so keep says "not judged" instead of "kept".
