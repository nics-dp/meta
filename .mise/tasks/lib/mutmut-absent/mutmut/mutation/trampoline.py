"""Stands in for mutmut.mutation.trampoline in a Python without mutmut.

py:mutate puts lib/mutmut-absent on PYTHONPATH, because a test may run the
mutated project in an environment of its own that holds the runtime dependencies
only. No directory here has an __init__.py, so an installed mutmut always wins.
"""
import os
from functools import wraps

MutantDict = dict
get_class_attribute = getattr

# mutmut hands the mutant under test, <module>.<name>, to every process a test starts.
MODULE, _, MUTANT = os.environ.get("MUTANT_UNDER_TEST", "").rpartition(".")


def wrap_in_trampoline(mutants, is_classmethod=False):
    def decorate(function):
        # The decorated function still has the original body.
        if function.__module__ != MODULE:
            return function

        @wraps(function)
        def call(*args, **kwargs):
            mutant = mutants.get(MUTANT)
            if mutant is None:
                return function(*args, **kwargs)
            if is_classmethod:
                return getattr(args[0], mutant.__name__)(*args[1:], **kwargs)
            return mutant(*args, **kwargs)

        return call

    return decorate
