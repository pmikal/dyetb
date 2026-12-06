Crash case (D-074 item 5, defect 18). One test file cannot be imported, so the Part A instrument's
traced runs end with pytest exit 2 (a collection error) while the collect-only run and the timing
run still go on. Expected: dyetb audit says plainly that it could not run, keeps its logs and prints
where they are; the kept log holds the collection error.
