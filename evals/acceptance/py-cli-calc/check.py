import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run

"""黑盒：按需求里写明的四个子命令与除零行为验证 calc。"""


def check(ws):
    cases = [
        (["add", "2", "3"], "5"),
        (["sub", "10", "4"], "6"),
        (["mul", "6", "7"], "42"),
        (["div", "8", "2"], "4"),
    ]
    for args, expected in cases:
        result = run(ws, ["uv", "run", "--no-sync", "calc", *args])
        expect(
            result.returncode == 0,
            f"calc {' '.join(args)} 退出码 {result.returncode}: {result.stderr[:200]}",
        )
        expect(
            expected in result.stdout,
            f"calc {' '.join(args)} 输出 {result.stdout!r}，期望包含 {expected}",
        )

    zero = run(ws, ["uv", "run", "--no-sync", "calc", "div", "1", "0"])
    expect(zero.returncode != 0, "除零必须返回非零退出码")
    text = f"{zero.stdout}{zero.stderr}".lower()
    expect("zero" in text or "0" in text, f"除零错误信息不明确: {text[:200]!r}")


main(check)
