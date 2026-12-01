from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from devagent.core.jsonschema import compact_schema, inline_refs, strip_titles
from devagent.core.repomap import build_repomap
from devagent.tools.base import to_tool_schema
from devagent.tools.fs import FsEditArgs


class Inner(BaseModel):
    name: str
    value: int = 0


class Outer(BaseModel):
    items: list[Inner] = Field(min_length=1)
    label: str = "x"


class Node(BaseModel):
    child: Node | None = None
    name: str


def test_refs_are_inlined_and_defs_removed() -> None:
    schema = compact_schema(Outer.model_json_schema())
    assert "$defs" not in schema
    assert "$ref" not in str(schema)
    assert schema["properties"]["items"]["items"]["properties"]["name"]["type"] == "string"


def test_titles_are_stripped() -> None:
    schema = strip_titles(Outer.model_json_schema())
    assert "title" not in str(schema)


def test_recursive_model_degrades_to_object() -> None:
    schema = inline_refs(Node.model_json_schema())
    assert "$defs" not in schema
    # 自引用无法内联，退化成宽松 object，而不是无限展开或崩溃
    child = schema["properties"]["child"]
    assert "$ref" not in str(child)
    assert "object" in str(child)


def test_tool_schema_has_required_fields() -> None:
    class Dummy:
        name = "fs_edit"
        description = "编辑"
        Args = FsEditArgs

    schema = to_tool_schema(Dummy)  # type: ignore[arg-type]
    assert schema.name == "fs_edit"
    assert schema.parameters["required"] == ["path", "edits"]
    assert "properties" in schema.parameters


def test_repomap_lists_python_symbols(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "calc.py").write_text(
        "class Calc:\n    def add(self, a, b):\n        return a + b\n\ndef main():\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text("# 项目\n", encoding="utf-8")
    text = build_repomap(tmp_path)
    assert "src/calc.py" in text
    assert "class Calc" in text
    assert "def main" in text


def test_repomap_skips_ignored_dirs(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "junk.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("def f():\n    pass\n", encoding="utf-8")
    text = build_repomap(tmp_path)
    assert "main.py" in text
    assert "junk.py" not in text


def test_repomap_respects_budget(tmp_path: Path) -> None:
    for index in range(50):
        (tmp_path / f"file_{index}.py").write_text("def f():\n    pass\n", encoding="utf-8")
    text = build_repomap(tmp_path, max_chars=200)
    assert len(text) < 600
    assert "未列出" in text


def test_repomap_handles_broken_python(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_text("def (:\n", encoding="utf-8")
    text = build_repomap(tmp_path)
    assert "broken.py" in text


def test_repomap_empty_workspace(tmp_path: Path) -> None:
    assert build_repomap(tmp_path) == "(工作区为空)"
