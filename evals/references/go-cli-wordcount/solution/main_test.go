package main

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

// sampleContent 是端到端测试与 testdata.txt 共用的样例内容：
// 2 行（两个 '\n'）、3 个词（a/b/c）、6 字节。
const sampleContent = "a b\nc\n"

// writeSample 在 t.TempDir() 下写入文本文件并返回其路径。
func writeSample(t *testing.T, name, content string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), name)
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatalf("写入临时文件 %s 失败: %v", path, err)
	}
	return path
}

// runCommand 调用 Run，返回 stdout、stderr 与退出码。
func runCommand(args ...string) (string, string, int) {
	var stdout, stderr bytes.Buffer
	code := Run(args, &stdout, &stderr)
	return stdout.String(), stderr.String(), code
}

func TestMainDefaultOutput(t *testing.T) {
	path := writeSample(t, "sample.txt", sampleContent)

	stdout, stderr, code := runCommand(path)
	if code != 0 {
		t.Fatalf("退出码 = %d, 期望 0；stderr = %q", code, stderr)
	}
	if stdout != "2 3 6\n" {
		t.Fatalf("stdout = %q, 期望 %q", stdout, "2 3 6\n")
	}
	if stderr != "" {
		t.Fatalf("stderr = %q, 期望为空", stderr)
	}
}

func TestMainSingleFlags(t *testing.T) {
	path := writeSample(t, "sample.txt", sampleContent)

	cases := []struct {
		name string
		flag string
		want string
	}{
		{name: "lines", flag: "-l", want: "2\n"},
		{name: "words", flag: "-w", want: "3\n"},
		{name: "bytes", flag: "-c", want: "6\n"},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			stdout, stderr, code := runCommand(tc.flag, path)
			if code != 0 {
				t.Fatalf("退出码 = %d, 期望 0；stderr = %q", code, stderr)
			}
			if stdout != tc.want {
				t.Fatalf("%s 的 stdout = %q, 期望 %q", tc.flag, stdout, tc.want)
			}
		})
	}
}

func TestMainCombinedFlags(t *testing.T) {
	path := writeSample(t, "sample.txt", sampleContent)

	cases := []struct {
		name string
		args []string
		want string
	}{
		{name: "linesWords", args: []string{"-l", "-w", path}, want: "2 3\n"},
		{name: "wordsBytes", args: []string{"-c", "-w", path}, want: "3 6\n"},
		{name: "all", args: []string{"-l", "-w", "-c", path}, want: "2 3 6\n"},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			stdout, stderr, code := runCommand(tc.args...)
			if code != 0 {
				t.Fatalf("退出码 = %d, 期望 0；stderr = %q", code, stderr)
			}
			if stdout != tc.want {
				t.Fatalf("stdout = %q, 期望 %q", stdout, tc.want)
			}
		})
	}
}

func TestMainMissingFile(t *testing.T) {
	missing := filepath.Join(t.TempDir(), "missing.txt")

	stdout, stderr, code := runCommand(missing)
	if code != 1 {
		t.Fatalf("退出码 = %d, 期望 1", code)
	}
	if stderr == "" {
		t.Fatalf("stderr 为空, 期望包含错误信息")
	}
	if stdout != "" {
		t.Fatalf("stdout = %q, 期望为空", stdout)
	}
}

func TestMainTestdataFile(t *testing.T) {
	content, err := os.ReadFile("testdata.txt")
	if err != nil {
		t.Fatalf("读取 testdata.txt 失败: %v", err)
	}
	if string(content) != sampleContent {
		t.Fatalf("testdata.txt 内容 = %q, 期望 %q", string(content), sampleContent)
	}

	stdout, stderr, code := runCommand("testdata.txt")
	if code != 0 {
		t.Fatalf("退出码 = %d, 期望 0；stderr = %q", code, stderr)
	}
	if stdout != "2 3 6\n" {
		t.Fatalf("stdout = %q, 期望 %q", stdout, "2 3 6\n")
	}
}
