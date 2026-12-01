import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run

"""黑盒：sum_range 闭区间语义 + double。"""


def check(ws):
    program = (
        "from calc import sum_range, double\n"
        "assert sum_range(1, 3) == 6, sum_range(1, 3)\n"
        "assert sum_range(3, 3) == 3\n"
        "assert sum_range(-2, 0) == -3\n"
        "assert double(4) == 8\n"
        "print('OK')\n"
    )
    result = run(ws, ["uv", "run", "--no-sync", "python", "-c", program])
    expect(result.returncode == 0, f"断言失败: {result.stderr[-500:]}")


main(check)
