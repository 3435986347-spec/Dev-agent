import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run

"""黑盒：直接 import 公开 API，验证格式化与非法输入。"""
import json


def _entry(ws):
    pkg = json.loads((ws / "package.json").read_text(encoding="utf-8"))
    for key in ("exports", "main", "module"):
        value = pkg.get(key)
        if isinstance(value, str):
            candidate = ws / value
            if candidate.exists():
                return candidate
        if isinstance(value, dict):
            for item in value.values():
                if isinstance(item, str) and (ws / item).exists():
                    return ws / item
    for candidate in sorted((ws / "src").glob("*.ts")):
        if "formatJson" in candidate.read_text(encoding="utf-8"):
            return candidate
    raise SystemExit("FAIL: 找不到导出 formatJson 的入口文件")


def check(ws):
    entry = _entry(ws)
    # TS 的 ESM 约定是用 "./x.js" 引用 "./x.ts"，Node 直接跑 .ts 会解析不到。
    # 先用项目自己的 tsc 编译到临时目录，再 import 产物——这才是"用户拿到的库"。
    import tempfile

    scratch = tempfile.mkdtemp(prefix="acceptance-ts-")
    out_dir = Path(scratch) / "dist"
    tsc = ws / "node_modules" / ".bin" / "tsc"
    built = run(
        ws,
        [str(tsc), "--outDir", str(out_dir), "--noEmit", "false", "--declaration", "false"],
        timeout_s=300,
    )
    target = entry
    if built.returncode == 0 and out_dir.exists():
        relative = entry.relative_to(ws).with_suffix(".js")
        candidate = out_dir / relative
        if candidate.exists():
            target = candidate
    script = Path(scratch) / "acceptance-run.mjs"
    script.write_text(
        "import { formatJson } from " + json.dumps(target.as_uri()) + ";\n"
        "const nested = formatJson('{\"b\":2,\"a\":{\"c\":1}}');\n"
        "if (!nested.endsWith('\\n')) throw new Error('缺少结尾换行: ' + JSON.stringify(nested));\n"
        "if (nested.endsWith('\\n\\n')) throw new Error('出现了连续换行');\n"
        "if (!nested.includes('  \"a\"') && !nested.includes('  \"b\"')) throw new Error('缩进不是 2 空格');\n"
        "let threw = false;\n"
        "try { formatJson('{bad json'); } catch (e) { threw = true; }\n"
        "if (!threw) throw new Error('非法 JSON 没有抛错');\n"
        "console.log('OK');\n",
        encoding="utf-8",
    )
    flags = [] if target.suffix == ".js" else ["--experimental-strip-types"]
    result = run(ws, ["node", *flags, str(script)])
    expect(result.returncode == 0, f"node 执行失败: {result.stderr[-400:]}")
    expect("OK" in result.stdout, f"断言未通过: {result.stdout[-300:]}")


main(check)
