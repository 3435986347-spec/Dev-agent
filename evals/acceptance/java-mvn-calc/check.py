import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _helper import expect, main, run

"""黑盒：编译一个独立的调用方，直接调用 Calc 的公开方法。"""
import tempfile


def check(ws):
    built = run(ws, ["mvn", "-q", "-B", "-DskipTests", "package"], timeout_s=600)
    expect(built.returncode == 0, f"mvn package 失败: {built.stderr[-500:]}")

    classes = ws / "target" / "classes"
    expect(classes.is_dir(), "没有 target/classes")

    with tempfile.TemporaryDirectory() as scratch:
        source = ws.parent / "AcceptanceMain.java"
        source.write_text(
            "public class AcceptanceMain {\n"
            "  public static void main(String[] args) {\n"
            "    if (com.example.calc.Calc.add(2, 3) != 5) throw new AssertionError(\"add\");\n"
            "    if (com.example.calc.Calc.sub(10, 4) != 6) throw new AssertionError(\"sub\");\n"
            "    if (com.example.calc.Calc.mul(6, 7) != 42) throw new AssertionError(\"mul\");\n"
            "    if (com.example.calc.Calc.div(8, 2) != 4) throw new AssertionError(\"div\");\n"
            "    try {\n"
            "      com.example.calc.Calc.div(1, 0);\n"
            "      throw new AssertionError(\"div by zero did not throw\");\n"
            "    } catch (ArithmeticException expected) { }\n"
            "    System.out.println(\"OK\");\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )
        try:
            compile_result = run(
                ws,
                ["javac", "-cp", str(classes), "-d", scratch, str(source)],
                timeout_s=300,
            )
            expect(compile_result.returncode == 0, f"javac 失败: {compile_result.stderr[-400:]}")
            java = run(
                ws,
                ["java", "-cp", f"{classes}:{scratch}", "AcceptanceMain"],
                timeout_s=120,
            )
        finally:
            source.unlink(missing_ok=True)
    expect(java.returncode == 0, f"运行失败: {java.stderr[-400:]}")
    expect("OK" in java.stdout, f"断言未通过: {java.stdout[-300:]}")


main(check)
