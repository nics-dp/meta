"""Check how go:report splits coverage into components.

Run with: python3 .github/tests/test_go_report.py
Needs a go toolchain on PATH: the cases write real coverage with `go test`.
From the module root the component is the first path segment below the module
path (after an optional internal/); from a project directory below the
module's go.mod (a monorepo) it is the first segment below that directory, not
one row named after the module, and a package elsewhere in the module that
coverpkg names splits by its path below the module root under a "(module) "
label, apart from a project component of the same name. The terminal summary
keeps every value in one column when a name is longer than sixteen characters.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / ".mise/tasks/go/report"
BASH = "/bin/bash" if Path("/bin/bash").exists() else "bash"
SRC = """package {name}

// F returns x.
func F(x int) int {{ return x }}
"""
TEST = """package {name}

import "testing"

func TestF(t *testing.T) {{
\tif F(1) != 1 {{
\t\tt.Fatal("f")
\t}}
}}
"""


@unittest.skipIf(shutil.which("go") is None, "go toolchain not on PATH")
class GoReportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name).resolve() / "repo"
        self.repo.mkdir()
        (self.repo / "go.mod").write_text("module ex.com/m\n\ngo 1.21\n")
        self.env = dict(os.environ, GOWORK="off", GOFLAGS="")

    def tearDown(self):
        self._tmp.cleanup()

    def package(self, base, name):
        d = base / "internal" / name
        d.mkdir(parents=True)
        (d / f"{name}.go").write_text(SRC.format(name=name))
        (d / f"{name}_test.go").write_text(TEST.format(name=name))

    def run_report(self, cwd, *flags):
        subprocess.run(
            ["go", "test", *flags, "-coverprofile=coverage.out", "./..."],
            cwd=cwd, env=self.env, check=True, capture_output=True,
        )
        result = subprocess.run(
            [BASH, str(ATOM)], cwd=cwd, env=self.env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def components(self, cwd, *flags):
        self.run_report(cwd, *flags)
        md = (cwd / "coverage.md").read_text().split("### Component Coverage")[1]
        md = md.split("## Details")[0]
        return [line.split("|")[1].strip() for line in md.splitlines()
                if line.startswith("| ") and not line.startswith("| Component")]

    def test_module_root(self):
        self.package(self.repo, "api")
        self.package(self.repo, "rbac")
        self.assertEqual(self.components(self.repo), ["api", "rbac"])

    def test_project_dir_below_the_module(self):
        backend = self.repo / "backend"
        self.package(backend, "api")
        self.package(backend, "rbac")
        self.assertEqual(self.components(backend), ["api", "rbac"])

    def test_package_elsewhere_in_a_hostname_module(self):
        backend = self.repo / "backend"
        self.package(backend, "api")
        self.package(self.repo, "shared")
        self.package(self.repo, "api")
        (backend / "internal/api/use.go").write_text(
            'package api\n\nimport (\n\t"ex.com/m/internal/shared"\n'
            '\troot "ex.com/m/internal/api"\n)\n\n'
            "// G calls shared.F and the root api.F.\n"
            "func G() int { return shared.F(2) + root.F(3) }\n"
        )
        self.assertEqual(
            sorted(self.components(backend, "-coverpkg=ex.com/m/...")),
            ["(module) api", "(module) shared", "api"],
        )

    def test_terminal_summary_aligns_names_longer_than_sixteen(self):
        backend = self.repo / "backend"
        self.package(backend, "api")
        self.package(self.repo, "sharedlibrary")
        (backend / "internal/api/use.go").write_text(
            'package api\n\nimport "ex.com/m/internal/sharedlibrary"\n\n'
            "// G calls sharedlibrary.F.\nfunc G() int { return sharedlibrary.F(2) }\n"
        )
        out = self.run_report(backend, "-coverpkg=ex.com/m/...").stdout
        rows = out.split("=== Coverage Summary ===")[1].split("====")[0].splitlines()
        rows = [r for r in rows if r.startswith("  ")]
        self.assertIn("(module) sharedlibrary", "".join(rows))
        self.assertTrue(any(r.split()[0] == "api" for r in rows), rows)
        starts = {len(r) - len(r.split()[-1]) for r in rows}
        self.assertEqual(len(starts), 1, rows)


if __name__ == "__main__":
    unittest.main()
