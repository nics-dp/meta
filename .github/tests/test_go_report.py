"""Check how go:report splits coverage into components.

Run with: python3 .github/tests/test_go_report.py
Needs a go toolchain on PATH: the cases write real coverage with `go test`.
From the module root the component is the first path segment below the module
path (after an optional internal/); from a project directory below the
module's go.mod (a monorepo) it is the first segment below that directory, not
one row named after the module, and a package elsewhere in the module that
coverpkg names splits by its path below the module root under a "(module) "
label, apart from a project component of the same name.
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

    def components(self, cwd, *flags):
        subprocess.run(
            ["go", "test", *flags, "-coverprofile=coverage.out", "./..."],
            cwd=cwd, env=self.env, check=True, capture_output=True,
        )
        result = subprocess.run(
            [BASH, str(ATOM)], cwd=cwd, env=self.env, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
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


if __name__ == "__main__":
    unittest.main()
