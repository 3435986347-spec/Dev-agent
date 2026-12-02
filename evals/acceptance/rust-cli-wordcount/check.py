import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tempfile

from _helper import expect, main, run


def check(ws):
    with tempfile.TemporaryDirectory() as scratch:
        built = run(ws, ["cargo", "build", "--quiet", "--release"], timeout_s=900)
        expect(built.returncode == 0, f"cargo build 失败: {built.stderr[-600:]}")
        binary = ws / "target" / "release" / "wcrs"
        expect(binary.exists(), "没有生成 target/release/wcrs")

        sample = Path(scratch) / "sample.txt"
        sample.write_text("a b\nc\n", encoding="utf-8")

        full = run(ws, [str(binary), str(sample)])
        expect(full.returncode == 0, f"运行失败: {full.stderr[-300:]}")
        numbers = full.stdout.split()[:3]
        expect(numbers == ["2", "3", "6"], f"输出应为 2 3 6，得到 {full.stdout!r}")

        for flag, expected in (("-l", "2"), ("-w", "3"), ("-c", "6")):
            single = run(ws, [str(binary), flag, str(sample)])
            # 与真实 wc 一致：带开关时也允许在数字后面附带文件名（v2 修正）
            expect(
                single.stdout.split()[:1] == [expected],
                f"{flag} 输出 {single.stdout!r}，期望 {expected}",
            )

        missing = run(ws, [str(binary), str(Path(scratch) / "nope.txt")])
        expect(missing.returncode != 0, "文件不存在时必须非零退出")


main(check)
