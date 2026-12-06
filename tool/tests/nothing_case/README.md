Nothing-judged case (D-074 item 1, defect 14). The test imports the module but never calls its
function, so no break can be judged. Expected: check --all, keep and audit each say that no break
was tried and exit non-zero (3 if the budget ran out first, 4 otherwise), never 0.
