Subprocess helper case: is_enabled() is checked in-process by one test and in a child Python process by a
test that starts the child through a method (self._run), not directly. Only the child test sees the break.
