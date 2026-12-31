"""Stands in for mutmut.mutation.trampoline in a Python without mutmut.

py:mutate puts lib/mutmut-absent on PYTHONPATH, because a test may run the
mutated project in an environment of its own that holds the runtime dependencies
only. No directory here has an __init__.py, so an installed mutmut always wins.
"""
import inspect
import os
from functools import wraps

MutantDict = dict

# mutmut hands the mutant under test, <module>.<name>, to every process a test starts.
MODULE, _, MUTANT = os.environ.get("MUTANT_UNDER_TEST", "").rpartition(".")


def get_class_attribute(owner, name):
    # A metaclass may refuse the names mutmut made up.
    return type.__getattribute__(owner, name) if isinstance(owner, type) else getattr(owner, name)


def wrap_in_trampoline(mutants, is_classmethod=False):
    def decorate(function):
        # The decorated function still has the original body.
        if function.__module__ != MODULE:
            return function

        def run(*args, **kwargs):
            mutant = mutants.get(MUTANT)
            if mutant is None:
                return function(*args, **kwargs)
            if is_classmethod:
                return get_class_attribute(args[0], mutant.__name__)(*args[1:], **kwargs)
            return mutant(*args, **kwargs)

        # Code that asks inspect what kind of function it has must get the same answer.
        if inspect.isgeneratorfunction(function):

            def call(*args, **kwargs):
                return (yield from run(*args, **kwargs))

        elif inspect.iscoroutinefunction(function):

            async def call(*args, **kwargs):
                return await run(*args, **kwargs)

        elif inspect.isasyncgenfunction(function):

            async def call(*args, **kwargs):
                # `yield from` for an async generator, which Python has no syntax for.
                generator = run(*args, **kwargs)
                try:
                    value = await generator.asend(None)
                    while True:
                        try:
                            sent = yield value
                        except GeneratorExit:
                            raise
                        except BaseException as error:
                            value = await generator.athrow(error)
                        else:
                            value = await generator.asend(sent)
                except StopAsyncIteration:
                    return
                finally:
                    await generator.aclose()

        else:
            call = run

        return wraps(function)(call)

    return decorate
