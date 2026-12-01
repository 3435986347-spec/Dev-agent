"""语言配置的"命令模板"验证：用最小真实项目跑 install / build / test。

这一层与"agent 端到端跑通"是两件事：
- 这里验证的是 `languages/*.yaml` 里的命令**在本机真的能跑**（模板正确性）；
- agent 端到端验证的是"模型能不能写出一个项目"（生成能力）。

两者都要，且证据分开记。工具链缺失时 skip 并写明原因，不伪装成通过。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from devagent.lang.probe import probe_language
from devagent.lang.registry import LanguageRegistry
from devagent.sandbox.local import LocalSandbox

pytestmark = pytest.mark.integration


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


FIXTURES: dict[str, dict[str, str]] = {
    "c": {
        "Makefile": (
            "CFLAGS = -std=c11 -Wall -Wextra\n\n"
            "all: main\n\n"
            "main: src/main.c\n\t$(CC) $(CFLAGS) -o main src/main.c\n\n"
            "test: main\n\t./main | grep -q ok\n\n"
            ".PHONY: all test\n"
        ),
        "src/main.c": (
            "#include <stdio.h>\n\nint main(void) {\n"
            "    printf(\"ok\\n\");\n    return 0;\n}\n"
        ),
    },
    "cpp": {
        "Makefile": (
            "CXXFLAGS = -std=c++17 -Wall -Wextra\n\n"
            "all: main\n\n"
            "main: src/main.cpp\n\t$(CXX) $(CXXFLAGS) -o main src/main.cpp\n\n"
            "test: main\n\t./main | grep -q ok\n\n"
            ".PHONY: all test\n"
        ),
        "src/main.cpp": (
            "#include <iostream>\n\nint main() {\n"
            "    std::cout << \"ok\" << std::endl;\n    return 0;\n}\n"
        ),
    },
    "python": {
        "pyproject.toml": (
            "[project]\nname = 'fixture'\nversion = '0.1.0'\nrequires-python = '>=3.11'\n"
            "dependencies = []\n\n[dependency-groups]\ndev = ['pytest>=8']\n\n"
            "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['.']\n"
        ),
        "calc.py": "def add(a, b):\n    return a + b\n",
        "tests/test_calc.py": (
            "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
        ),
    },
    "javascript": {
        "package.json": json.dumps(
            {
                "name": "fixture",
                "version": "0.1.0",
                "type": "module",
                "scripts": {"test": "node --test"},
            },
            indent=2,
        ),
        "src/index.js": "export const add = (a, b) => a + b;\n",
        "tests/index.test.js": (
            "import test from 'node:test';\nimport assert from 'node:assert';\n"
            "import { add } from '../src/index.js';\n\n"
            "test('add', () => {\n  assert.equal(add(1, 2), 3);\n});\n"
        ),
    },
    "typescript": {
        "package.json": json.dumps(
            {
                "name": "fixture",
                "version": "0.1.0",
                "type": "module",
                # build 只做类型检查（--noEmit），所以测试不能依赖编译产物：
                # 直接用 node 22 的类型擦除跑 .ts
                "scripts": {
                    "test": "node --experimental-strip-types --test tests/*.test.ts"
                },
                "devDependencies": {"typescript": "^5.4.0", "@types/node": "^20.12.0"},
            },
            indent=2,
        ),
        "tsconfig.json": json.dumps(
            {
                "compilerOptions": {
                    "target": "ES2022",
                    "module": "ES2022",
                    "moduleResolution": "bundler",
                    "strict": True,
                    "outDir": "dist",
                    "rootDir": ".",
                    "skipLibCheck": True,
                    "noEmit": True,
                    "allowImportingTsExtensions": True,
                },
                "include": ["src/**/*.ts", "tests/**/*.ts"],
            },
            indent=2,
        ),
        "src/index.ts": "export const add = (a: number, b: number): number => a + b;\n",
        "tests/index.test.ts": (
            "import test from 'node:test';\nimport assert from 'node:assert';\n"
            "import { add } from '../src/index.ts';\n\n"
            "test('add', () => {\n  assert.equal(add(1, 2), 3);\n});\n"
        ),
    },
    "java": {
        "pom.xml": """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>fixture</artifactId>
  <version>0.1.0</version>
  <properties>
    <maven.compiler.source>17</maven.compiler.source>
    <maven.compiler.target>17</maven.compiler.target>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <version>5.10.2</version>
      <scope>test</scope>
    </dependency>
  </dependencies>
  <build>
    <plugins>
      <plugin>
        <groupId>org.apache.maven.plugins</groupId>
        <artifactId>maven-surefire-plugin</artifactId>
        <version>3.2.5</version>
      </plugin>
    </plugins>
  </build>
</project>
""",
        "src/main/java/com/example/Calc.java": (
            "package com.example;\n\npublic final class Calc {\n"
            "    private Calc() {}\n\n"
            "    public static int add(int a, int b) {\n        return a + b;\n    }\n}\n"
        ),
        "src/test/java/com/example/CalcTest.java": (
            "package com.example;\n\nimport static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "import org.junit.jupiter.api.Test;\n\n"
            "class CalcTest {\n    @Test\n    void adds() {\n"
            "        assertEquals(3, Calc.add(1, 2));\n    }\n}\n"
        ),
    },
    "go": {
        "go.mod": "module fixture\n\ngo 1.21\n",
        "calc.go": "package fixture\n\nfunc Add(a, b int) int {\n\treturn a + b\n}\n",
        "calc_test.go": (
            "package fixture\n\nimport \"testing\"\n\n"
            "func TestAdd(t *testing.T) {\n\tif Add(1, 2) != 3 {\n\t\tt.Fatal(\"bad\")\n\t}\n}\n"
        ),
    },
    "rust": {
        "Cargo.toml": (
            "[package]\nname = \"fixture\"\nversion = \"0.1.0\"\nedition = \"2021\"\n\n"
            "[dependencies]\n"
        ),
        "src/lib.rs": "pub fn add(a: i32, b: i32) -> i32 {\n    a + b\n}\n\n"
        "#[cfg(test)]\nmod tests {\n    use super::*;\n\n    #[test]\n"
        "    fn adds() {\n        assert_eq!(add(1, 2), 3);\n    }\n}\n",
    },
    "csharp": {
        "Fixture.csproj": """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
    <IsPackable>false</IsPackable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.9.0" />
    <PackageReference Include="xunit" Version="2.7.0" />
    <PackageReference Include="xunit.runner.visualstudio" Version="2.5.7" />
  </ItemGroup>
</Project>
""",
        "Calc.cs": "namespace Fixture;\n\npublic static class Calc\n{\n"
        "    public static int Add(int a, int b) => a + b;\n}\n",
        "CalcTests.cs": "using Xunit;\n\nnamespace Fixture;\n\n"
        "public class CalcTests\n{\n    [Fact]\n    public void Adds()\n    {\n"
        "        Assert.Equal(3, Calc.Add(1, 2));\n    }\n}\n",
    },
    "sql": {
        "schema.sql": "CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT NOT NULL);\n",
    },
    "shell": {
        "scripts/main.sh": "#!/usr/bin/env bash\nset -euo pipefail\necho ok\n",
        "tests/run.sh": "#!/usr/bin/env bash\nset -euo pipefail\n"
        "out=$(bash scripts/main.sh)\n[ \"$out\" = \"ok\" ]\n",
    },
}


@pytest.mark.parametrize("lang_id", sorted(FIXTURES))
async def test_language_command_templates(lang_id: str, tmp_path: Path) -> None:
    config = LanguageRegistry.load().get(lang_id)
    assert config is not None, f"缺少语言配置 {lang_id}"

    status = await probe_language(config)
    if not status.ready:
        pytest.skip(f"{lang_id} 工具链不可用: {', '.join(status.missing)}")

    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace, FIXTURES[lang_id])

    sandbox = LocalSandbox(workspace, run_id=f"lang-{lang_id}", temp_root=tmp_path / "sb")
    await sandbox.start()
    try:
        for suite in ("install", "build", "test"):
            cmd = config.command_for(suite)
            if cmd is None:
                continue
            result = await sandbox.exec(cmd.cmd, timeout_s=float(cmd.timeout_s))
            if result.exit_code != 0 and cmd.optional:
                continue
            assert result.exit_code == 0, (
                f"{lang_id} 的 {suite} 失败（{cmd.cmd}）:\n"
                f"{(result.stderr or result.stdout)[-1200:]}"
            )
    finally:
        await sandbox.stop()
