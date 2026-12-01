import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run

"""黑盒：直接调用 calc 模块的公开函数，验证修复后的语义。"""


def check(ws):
    program = (
        "from calc import add, div, clamp\n"
        "assert add(2, 3) == 5, 'add 不是加法'\n"
        "assert add(-1, 1) == 0\n"
        "try:\n"
        "    div(1, 0)\n"
        "except ValueError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('div 除零没有抛 ValueError')\n"
        "assert div(8, 2) == 4\n"
        "assert clamp(50, 0, 10) == 10\n"
        "assert clamp(-5, 0, 10) == 0\n"
        "assert clamp(5, 0, 10) == 5\n"
        "print('OK')\n"
    )
    result = run(ws, ["uv", "run", "--no-sync", "python", "-c", program])
    expect(result.returncode == 0, f"断言失败: {result.stderr[-500:]}")
    expect("OK" in result.stdout, f"没有输出 OK: {result.stdout[-200:]}")


main(check)
