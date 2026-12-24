"""Check which test directories go:mutate judges a Go file's mutants with.

Run with: python3 .github/tests/test_go_test_selection.py
Needs a go toolchain on PATH (the selection lists test packages with
`go list`) and is skipped without one. Each case builds a module in a
temporary git repository, sources lib/quality-tools and prints
quality_go_test_command for one file.

A package is judged by its own tests and by the mirrored package under test/.
A package with tests of its own also gets every ancestor package that holds a
test, the module root's package included, whether or not it has a mirror, and,
when it has no mirror of its own, the nearest test/<ancestor> tree in its
place, never test/ itself: a repository may keep the black-box tests of a package tree at
its top only, and the package's white-box tests alone would report every
mutant those tests kill as survived. A package with no test of its own gets no
ancestor and falls back to the whole suite unless it has a mirror. Whether a
directory holds a test is decided under GO_TEST_TAGS, for white-box and
black-box test files alike: a directory whose test files the active build tags
exclude is not selected, as a package, an ancestor or a mirror. An ancestor
mutator's worker cannot build is left out, and so is a directory of an
ancestor mirror: one that embeds, or depends on a package that embeds, in a
directory on the path from the module root to the mutated package, under the
active build tags; or one that depends on a package under a directory the
worker does not link. The
selection is the same from a working directory reached through a symlink. A mirror
reaches the command as explicit directories, one per package that holds a
test, never as a ...-pattern. A file in a nested module gets the same
selection inside that module, run from its directory.
"""

import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / ".mise/tasks/lib/quality-tools"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
DRIVER = """
set -euo pipefail
source "$LIB"
quality_go_test_command "$FILE"
"""


@unittest.skipIf(shutil.which("go") is None, "go toolchain not on PATH")
class GoTestSelectionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name).resolve() / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.module(self.repo, "ex.com/m")

    def tearDown(self):
        self._tmp.cleanup()

    def module(self, base, name):
        base.mkdir(parents=True, exist_ok=True)
        (base / "go.mod").write_text(f"module {name}\n\ngo 1.21\n")

    def source(self, rel, base=None):
        d = (base or self.repo) / rel
        d.mkdir(parents=True, exist_ok=True)
        pkg = d.name
        (d / f"{pkg}.go").write_text(f"package {pkg}\n\n// V is a value.\nvar V = 1\n")
        return f"{rel}/{pkg}.go"

    def add_tests(self, rel, base=None, tag=None, white_box=False):
        """A test file in <rel>: black-box (package x_test) unless white_box,
        which needs the package's own source beside it."""
        d = (base or self.repo) / rel
        d.mkdir(parents=True, exist_ok=True)
        pkg = d.name
        constraint = f"//go:build {tag}\n\n" if tag else ""
        package = pkg if white_box else f"{pkg}_test"
        (d / f"{pkg}_test.go").write_text(
            f'{constraint}package {package}\n\nimport "testing"\n\nfunc TestV(t *testing.T) {{}}\n'
        )

    def targets(self, file, expect=0, tags="", cwd=None):
        """The go test command's test directories for <file>, and what came
        before go test."""
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GO_TEST_", "GO_COVERPKG", "GITHUB_"))
        }
        env.update(
            LIB=str(LIB),
            FILE=file,
            GOWORK="off",
            GOFLAGS="",
            # The shell's logical directory, as `mise run` hands it over.
            PWD=str(cwd or self.repo),
            GO_TEST_MOD="mod",
            GO_TEST_TAGS=tags,
            GO_TEST_PATHS="./...",
        )
        result = subprocess.run(
            [BASH, "-c", DRIVER], cwd=cwd or self.repo, env=env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        words = shlex.split(result.stdout)
        at = words.index("-count=1")
        dirs = [w for w in words[at + 1 :] if not w.startswith("-tags=")]
        return dirs, words[: words.index("go")]

    def test_own_tests_and_same_path_mirror(self):
        file = self.source("internal/calc")
        self.add_tests("internal/calc")
        self.add_tests("test/internal/calc")
        targets, prefix = self.targets(file)
        self.assertEqual(targets, ["./internal/calc", "./test/internal/calc"])
        self.assertEqual(prefix, [])

    def test_same_path_mirror_without_own_tests(self):
        file = self.source("internal/calc")
        self.add_tests("test/internal/calc")
        self.add_tests("test/other")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./test/internal/calc"])

    def test_ancestor_mirror_and_ancestor_package_join_own_tests(self):
        file = self.source("compiler/repository")
        self.add_tests("compiler/repository")
        self.source("compiler")
        self.add_tests("compiler")
        self.add_tests("test/compiler")
        self.add_tests("test/unrelated")
        targets, _ = self.targets(file)
        self.assertEqual(
            targets, ["./compiler/repository", "./compiler", "./test/compiler"]
        )

    def test_ancestor_package_joins_even_with_a_same_path_mirror(self):
        file = self.source("compiler/repository")
        self.add_tests("compiler/repository")
        self.source("compiler")
        self.add_tests("compiler")
        self.add_tests("test/compiler/repository")
        self.add_tests("test/compiler")
        targets, _ = self.targets(file)
        self.assertEqual(
            targets,
            ["./compiler/repository", "./compiler", "./test/compiler/repository"],
        )

    def test_ancestor_whose_tests_the_build_tags_exclude_is_not_a_target(self):
        file = self.source("anc/pkg")
        self.add_tests("anc/pkg")
        # anc/ holds nothing but a test file behind a build tag: without the
        # tag go test cannot run the directory at all.
        self.add_tests("anc", tag="integration")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./anc/pkg"])
        targets, _ = self.targets(file, tags="integration")
        self.assertEqual(targets, ["./anc/pkg", "./anc"])

    def test_mirror_whose_tests_the_build_tags_exclude_adds_nothing(self):
        file = self.source("compiler/repository")
        self.add_tests("compiler/repository")
        self.add_tests("test/compiler", tag="integration")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./compiler/repository"])
        targets, _ = self.targets(file, tags="integration")
        self.assertEqual(targets, ["./compiler/repository", "./test/compiler"])

    def test_own_tests_the_build_tags_exclude_do_not_count_as_own(self):
        file = self.source("pkg/inner")
        self.add_tests("pkg/inner", tag="integration")
        self.source("pkg")
        self.add_tests("pkg")
        self.add_tests("other")
        # No test of its own under the active tags: no ancestor, whole suite.
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./other", "./pkg"])
        targets, _ = self.targets(file, tags="integration")
        self.assertEqual(targets, ["./pkg/inner", "./pkg"])

    def test_white_box_tests_count_like_black_box_ones(self):
        file = self.source("compiler/repository")
        self.add_tests("compiler/repository", white_box=True)
        self.source("compiler")
        self.add_tests("compiler", white_box=True)
        self.source("test/compiler")
        self.add_tests("test/compiler", white_box=True)
        targets, _ = self.targets(file)
        self.assertEqual(
            targets, ["./compiler/repository", "./compiler", "./test/compiler"]
        )

    def test_working_directory_reached_through_a_symlink(self):
        file = self.source("compiler/repository")
        self.add_tests("compiler/repository")
        self.source("compiler")
        self.add_tests("compiler")
        self.add_tests("test/compiler")
        link = self.repo.parent / "link"
        link.symlink_to(self.repo, target_is_directory=True)
        targets, _ = self.targets(file, cwd=link)
        self.assertEqual(
            targets, ["./compiler/repository", "./compiler", "./test/compiler"]
        )

    def test_ancestor_with_an_embed_directive_is_not_a_target(self):
        file = self.source("anc/pkg")
        self.add_tests("anc/pkg")
        self.source("anc")
        self.add_tests("anc")
        (self.repo / "anc/asset.txt").write_text("x\n")
        (self.repo / "anc/embed.go").write_text(
            'package anc\n\nimport _ "embed"\n\n//go:embed asset.txt\nvar Asset string\n'
        )
        # The module root embeds too; a/b has a clean ancestor to compare.
        (self.repo / "asset.txt").write_text("x\n")
        (self.repo / "m.go").write_text(
            'package m\n\nimport _ "embed"\n\n//go:embed asset.txt\nvar Asset string\n'
        )
        (self.repo / "m_test.go").write_text(
            'package m_test\n\nimport "testing"\n\nfunc TestRoot(t *testing.T) {}\n'
        )
        other = self.source("a/b")
        self.add_tests("a/b")
        self.source("a")
        self.add_tests("a")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./anc/pkg"])
        targets, _ = self.targets(other)
        self.assertEqual(targets, ["./a/b", "./a"])

    def embed_in(self, rel, tag=None):
        """Give the package in <rel> a //go:embed, behind a build tag if set."""
        d = self.repo / rel
        d.mkdir(parents=True, exist_ok=True)
        (d / "asset.txt").write_text("x\n")
        constraint = f"//go:build {tag}\n\n" if tag else ""
        (d / "embed.go").write_text(
            f'{constraint}package {d.name}\n\nimport _ "embed"\n\n//go:embed asset.txt\nvar Asset string\n'
        )

    def test_embed_the_build_tags_exclude_does_not_drop_the_ancestor(self):
        file = self.source("anc/pkg")
        self.add_tests("anc/pkg")
        self.source("anc")
        self.add_tests("anc")
        self.embed_in("anc", tag="release")
        # Without the tag the embedding file is not part of the build, so the
        # worker builds anc/ and its tests stay selected.
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./anc/pkg", "./anc"])
        targets, _ = self.targets(file, tags="release")
        self.assertEqual(targets, ["./anc/pkg"])

    def test_candidate_that_imports_an_embedding_package_on_the_path(self):
        # Mutating a/b/b.go: the worker symlinks the files of the root, a/ and
        # a/b/. A candidate whose tests import a/ (which embeds) cannot build,
        # though the candidate itself embeds nothing.
        file = self.source("a/b")
        self.add_tests("a/b")
        self.source("a")
        self.embed_in("a")
        (self.repo / "m.go").write_text("package m\n\n// V is a value.\nvar V = 1\n")
        (self.repo / "m_test.go").write_text(
            'package m_test\n\nimport (\n\t"testing"\n\n\t"ex.com/m/a"\n)\n\n'
            "func TestRoot(t *testing.T) { _ = a.V }\n"
        )
        (self.repo / "test/a").mkdir(parents=True)
        (self.repo / "test/a/a_test.go").write_text(
            'package a_test\n\nimport (\n\t"testing"\n\n\t"ex.com/m/a"\n)\n\n'
            "func TestA(t *testing.T) { _ = a.V }\n"
        )
        self.add_tests("test/a/clean")
        targets, _ = self.targets(file)
        # Neither the root package nor the mirror directory that imports a/;
        # the mirror directory that does not is kept.
        self.assertEqual(targets, ["./a/b", "./test/a/clean"])

    def test_embedding_package_off_the_path_does_not_drop_the_candidate(self):
        # lib/ is reached through a symlinked directory in the worker, so its
        # embedded file is a regular file there.
        file = self.source("a/b")
        self.add_tests("a/b")
        self.source("lib")
        self.embed_in("lib")
        (self.repo / "a").mkdir(exist_ok=True)
        (self.repo / "a/a.go").write_text(
            'package a\n\nimport "ex.com/m/lib"\n\n// V is a value.\nvar V = lib.V\n'
        )
        self.add_tests("a")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./a/b", "./a"])

    def test_ancestor_that_needs_a_directory_the_worker_does_not_link(self):
        # mutator leaves build/ (and dist/, out/, ...) out of a worker at
        # every level from the module root down to the mutated package.
        file = self.source("anc/pkg")
        self.add_tests("anc/pkg")
        self.source("build")
        (self.repo / "anc").mkdir(exist_ok=True)
        (self.repo / "anc/anc.go").write_text(
            'package anc\n\nimport "ex.com/m/build"\n\n// V is a value.\nvar V = build.V\n'
        )
        self.add_tests("anc")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./anc/pkg"])
        # The same import from a directory that is linked keeps the ancestor.
        (self.repo / "build").rename(self.repo / "lib")
        (self.repo / "lib/build.go").rename(self.repo / "lib/lib.go")
        (self.repo / "lib/lib.go").write_text("package lib\n\n// V is a value.\nvar V = 1\n")
        (self.repo / "anc/anc.go").write_text(
            'package anc\n\nimport "ex.com/m/lib"\n\n// V is a value.\nvar V = lib.V\n'
        )
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./anc/pkg", "./anc"])

    def test_ancestor_without_tests_is_not_a_target(self):
        file = self.source("compiler/repository")
        self.add_tests("compiler/repository")
        self.source("compiler")
        self.add_tests("test/compiler")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./compiler/repository", "./test/compiler"])

    def test_nearest_ancestor_mirror_wins(self):
        file = self.source("a/b/c")
        self.add_tests("a/b/c")
        self.add_tests("test/a")
        self.add_tests("test/a/b")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./a/b/c", "./test/a/b"])

    def test_same_path_mirror_keeps_the_ancestor_mirror_out(self):
        file = self.source("a/b")
        self.add_tests("a/b")
        self.add_tests("test/a/b")
        self.add_tests("test/a")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./a/b", "./test/a/b"])

    def test_mirror_is_expanded_to_the_directories_that_hold_tests(self):
        file = self.source("compiler/repository")
        self.add_tests("compiler/repository")
        self.add_tests("test/compiler")
        self.add_tests("test/compiler/sub")
        self.source("test/compiler/mocks")
        targets, _ = self.targets(file)
        self.assertEqual(
            targets, ["./compiler/repository", "./test/compiler", "./test/compiler/sub"]
        )
        self.assertFalse([t for t in targets if "..." in t], targets)

    def test_test_root_is_not_an_ancestor_mirror(self):
        file = self.source("pkg/inner")
        self.add_tests("pkg/inner")
        self.add_tests("test/other")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./pkg/inner"])

    def test_module_root_package_is_the_last_ancestor(self):
        (self.repo / "root_test.go").write_text(
            'package m_test\n\nimport "testing"\n\nfunc TestRoot(t *testing.T) {}\n'
        )
        self.add_tests("test/other")
        top = self.source("pkg")
        self.add_tests("pkg")
        deep = self.source("a/b")
        self.add_tests("a/b")
        targets, _ = self.targets(top)
        self.assertEqual(targets, ["./pkg", "./"])
        targets, _ = self.targets(deep)
        self.assertEqual(targets, ["./a/b", "./"])

    def test_module_root_file_is_not_its_own_ancestor(self):
        (self.repo / "m.go").write_text("package m\n\n// V is a value.\nvar V = 1\n")
        (self.repo / "root_test.go").write_text(
            'package m_test\n\nimport "testing"\n\nfunc TestRoot(t *testing.T) {}\n'
        )
        targets, _ = self.targets("m.go")
        self.assertEqual(targets, ["./"])

    def test_nested_module_root_package_is_the_last_ancestor(self):
        nested = self.repo / "tools"
        self.module(nested, "ex.com/tools")
        (nested / "tools_test.go").write_text(
            'package tools_test\n\nimport "testing"\n\nfunc TestRoot(t *testing.T) {}\n'
        )
        file = self.source("gen", nested)
        self.add_tests("gen", nested)
        targets, prefix = self.targets(f"tools/{file}")
        self.assertEqual(targets, ["./gen", "./"])
        self.assertEqual(prefix[:2], ["cd", "tools"])

    def test_no_own_tests_and_no_mirror_falls_back_to_the_whole_suite(self):
        file = self.source("compiler/usecase/strategy")
        self.source("compiler")
        self.add_tests("compiler")
        self.add_tests("test/compiler")
        # Outside the package's own tree: only the whole-suite fallback takes
        # these, an ancestor selection would not.
        self.add_tests("other")
        self.add_tests("test/unrelated")
        targets, _ = self.targets(file)
        self.assertEqual(
            targets, ["./compiler", "./other", "./test/compiler", "./test/unrelated"]
        )

    def test_mirror_without_a_test_falls_back_to_the_whole_suite(self):
        file = self.source("internal/calc")
        self.source("test/internal/calc")
        self.add_tests("test/other")
        targets, _ = self.targets(file)
        self.assertEqual(targets, ["./test/other"])

    def test_nested_module_gets_the_same_selection_from_its_directory(self):
        nested = self.repo / "tools"
        self.module(nested, "ex.com/tools")
        file = self.source("compiler/repository", nested)
        self.add_tests("compiler/repository", nested)
        self.source("compiler", nested)
        self.add_tests("compiler", nested)
        self.add_tests("test/compiler", nested)
        # The root module's own mirror of the same path is not the nested one's.
        self.add_tests("test/tools/compiler/repository")
        targets, prefix = self.targets(f"tools/{file}")
        self.assertEqual(
            targets, ["./compiler/repository", "./compiler", "./test/compiler"]
        )
        self.assertEqual(prefix, ["cd", "tools", "&&", "GOWORK=off"])

    def test_nested_module_without_own_tests_falls_back_to_its_suite(self):
        nested = self.repo / "tools"
        self.module(nested, "ex.com/tools")
        file = self.source("gen", nested)
        self.add_tests("check", nested)
        self.add_tests("rootpkg")
        targets, prefix = self.targets(f"tools/{file}")
        self.assertEqual(targets, ["./check"])
        self.assertEqual(prefix[:2], ["cd", "tools"])


if __name__ == "__main__":
    unittest.main()
