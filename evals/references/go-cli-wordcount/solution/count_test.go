package main

import (
	"os"
	"path/filepath"
	"testing"
)

// assertStats 比对统计结果，不一致时直接失败。
func assertStats(t *testing.T, got, want Stats) {
	t.Helper()
	if got != want {
		t.Fatalf("CountBytes 结果不符：got %+v, want %+v", got, want)
	}
}

func TestCountBytesNormalFile(t *testing.T) {
	got := CountBytes([]byte("a b\nc\n"))
	assertStats(t, got, Stats{Lines: 2, Words: 3, Bytes: 6})
}

func TestCountBytesEmptyFile(t *testing.T) {
	got := CountBytes([]byte(""))
	assertStats(t, got, Stats{Lines: 0, Words: 0, Bytes: 0})
}

func TestCountBytesNoTrailingNewline(t *testing.T) {
	got := CountBytes([]byte("abc"))
	assertStats(t, got, Stats{Lines: 1, Words: 1, Bytes: 3})

	// 多行且末尾无换行：最后一行仍计入。
	got = CountBytes([]byte("a b\nc"))
	assertStats(t, got, Stats{Lines: 2, Words: 3, Bytes: 5})
}

func TestCountBytesMultipleBlankLines(t *testing.T) {
	got := CountBytes([]byte("a\n\n\nb\n"))
	assertStats(t, got, Stats{Lines: 4, Words: 2, Bytes: 6})
}

func TestCountBytesUnicode(t *testing.T) {
	content := "你好 世界\n"
	got := CountBytes([]byte(content))
	// 中文每字 3 字节：3 + 3 + 1 + 3 + 3 + 1 = 14
	assertStats(t, got, Stats{Lines: 1, Words: 2, Bytes: 14})
	if got.Bytes != len(content) {
		t.Fatalf("字节数应为 len(content)=%d，实际 %d", len(content), got.Bytes)
	}
}

func TestCountFileReadsContent(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "sample.txt")
	if err := os.WriteFile(path, []byte("a b\nc\n"), 0o644); err != nil {
		t.Fatalf("写临时文件失败: %v", err)
	}

	got, err := CountFile(path)
	if err != nil {
		t.Fatalf("CountFile 返回意外错误: %v", err)
	}
	assertStats(t, got, Stats{Lines: 2, Words: 3, Bytes: 6})
}

func TestCountFileMissing(t *testing.T) {
	path := filepath.Join(t.TempDir(), "missing.txt")

	got, err := CountFile(path)
	if err == nil {
		t.Fatalf("文件不存在时应返回 error，实际得到 %+v", got)
	}
	if got != (Stats{}) {
		t.Fatalf("出错时应返回零值 Stats，实际 %+v", got)
	}
}
