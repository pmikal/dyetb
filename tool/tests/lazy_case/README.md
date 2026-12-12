# lazy_case

A public fixture for a coverage-map defect. `get_table()` builds its table once, on first call, into
module state. The first test that calls it runs the build body (lines 6-8 of `lazypkg/registry.py`);
the second test only reads the table. The one-process coverage map therefore credits the body to
`test_table_is_dict` alone, which asserts little.

Expected (`expected.json`): breaking the body line `_table[name] = name.upper()` is "caught", by
`test_alpha_value` (run alone, it runs the build body itself), never "no test noticed".
