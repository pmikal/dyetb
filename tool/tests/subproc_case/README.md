Subprocess case: auto_start() is checked in-process by one test and in a child Python process by another.
The child-process test is the only one that runs the code in a subprocess, so a break must be caught by it.
