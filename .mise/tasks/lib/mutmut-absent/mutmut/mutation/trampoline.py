"""Stands in for mutmut.mutation.trampoline in a Python without mutmut.

py:mutate puts lib/mutmut-absent on PYTHONPATH, because a test may run the
mutated project in an environment of its own that holds the runtime dependencies
only. No directory here has an __init__.py, so an installed mutmut always wins.

It runs the original of every function: the decorated function still has that
body. mutmut never picks a test for a mutant by what such a process called.
"""

MutantDict = dict
get_class_attribute = getattr


def wrap_in_trampoline(mutants, is_classmethod=False):
    return lambda function: function
