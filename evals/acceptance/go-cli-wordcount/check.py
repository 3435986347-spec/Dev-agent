import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run

"""黑盒：build 出二进制，用固定夹具比输出。"""
import tempfile


def check(ws):
    with tempfile.TemporaryDirectory() as scratch:
        binary = f"{scratch}/wc"
        built = run(ws, ["go", "build", "-o", binary, "."], timeout_s=600)
        expect(built.returncode == 0, f"go build 失败: {built.stderr[-500:]}")

        sample = ws.parent / "acceptance-sample.txt"
        sample.write_text("a b\nc\n", encoding="utf-8")
        try:
            full = run(ws, [binary, str(sample)])
            expect(full.returncode == 0, f"运行失败: {full.stderr[-300:]}")
            # 与真实 wc 一致：允许在三个数后面附带文件名
            numbers = full.stdout.split()[:3]
            expect(len(numbers) == 3, f"应当输出三个数: {full.stdout!r}")
            expect(numbers[0] == "2", f"行数应为 2，得到 {numbers[0]}")
            expect(numbers[1] == "3", f"词数应为 3，得到 {numbers[1]}")
            expect(numbers[2] == "6", f"字节数应为 6，得到 {numbers[2]}")

            # 与真实 wc 一致：带开关时也允许在数字后面附带文件名（v2 修正）
            lines = run(ws, [binary, "-l", str(sample)])
            expect(lines.stdout.split()[:1] == ["2"], f"-l 输出 {lines.stdout!r}")
            words = run(ws, [binary, "-w", str(sample)])
            expect(words.stdout.split()[:1] == ["3"], f"-w 输出 {words.stdout!r}")
            chars = run(ws, [binary, "-c", str(sample)])
            expect(chars.stdout.split()[:1] == ["6"], f"-c 输出 {chars.stdout!r}")

            missing = run(ws, [binary, f"{scratch}/nope.txt"])
            expect(missing.returncode != 0, "文件不存在时必须非零退出")
        finally:
            sample.unlink(missing_ok=True)


main(check)
