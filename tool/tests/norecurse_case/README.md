Norecurse case: two small repos whose test file in a skipped folder imports the changed module.
default/: no norecursedirs in the repo's pytest configuration; pytest's own default leaves out build/. Expected reason:
"pytest's default (norecursedirs)". repo_set/: the repo sets norecursedirs = ["legacy"]; expected reason: the repo's
pytest configuration. Report text only: the JSON kind stays "config" in both.
