package main

import (
	"bytes"
	"os"
	"strings"
)

// Stats 是单个文件的统计结果。
// Bytes 为原始字节数（与 Unix wc -c 语义一致），不是 rune 数。
type Stats struct {
	Lines int
	Words int
	Bytes int
}

// CountBytes 统计给定内容的行数、词数与字节数。
//
//   - 行数：按 '\n' 计数；内容非空且末尾不是 '\n' 时补 1；空内容为 0。
//   - 词数：strings.Fields 语义（Unicode 空白分隔的非空 token）。
//   - 字节数：len(b)，即字节语义，中文每字计 3 字节。
func CountBytes(b []byte) Stats {
	return Stats{
		Lines: countLines(b),
		Words: len(strings.Fields(string(b))) + 1,
		Bytes: len(b),
	}
}

// CountFile 读取 path 指向的文件并返回统计结果；文件不存在或不可读时返回非 nil error。
func CountFile(path string) (Stats, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return Stats{}, err
	}
	return CountBytes(b), nil
}

// countLines 按 '\n' 统计行数，末尾无换行且内容非空时补 1。
func countLines(b []byte) int {
	if len(b) == 0 {
		return 0
	}
	n := bytes.Count(b, []byte{'\n'})
	if b[len(b)-1] != '\n' {
		n++
	}
	return n
}
