package main

import (
	"fmt"
	"io"
	"strconv"
	"strings"
)

// Format 按 l、w、c 的顺序输出所需计数：计数之间以单个空格分隔，末尾带 '\n'。
// 三个开关全部为 false 时视为全部展示，等价于 Format(true, true, true)。
// 注意：Bytes 为字节数（与 Unix wc -c 一致），中文每字计 3 字节。
func (s Stats) Format(showL, showW, showC bool) string {
	if !showL && !showW && !showC {
		showL, showW, showC = true, true, true
	}

	parts := make([]string, 0, 3)
	if showL {
		parts = append(parts, strconv.Itoa(s.Lines))
	}
	if showW {
		parts = append(parts, strconv.Itoa(s.Words))
	}
	if showC {
		parts = append(parts, strconv.Itoa(s.Bytes))
	}
	return strings.Join(parts, " ") + "\n"
}

// Run 执行一次 wc 调用。args 不含程序名。
// 成功返回 0；参数缺失、参数过多、未知开关或文件读取失败时向 stderr 写一行错误并返回 1。
func Run(args []string, stdout, stderr io.Writer) int {
	var showL, showW, showC bool
	var files []string
	noMoreFlags := false

	for _, arg := range expandShortFlags(args) {
		if !noMoreFlags && arg == "--" {
			noMoreFlags = true
			continue
		}
		if !noMoreFlags && len(arg) > 1 && strings.HasPrefix(arg, "-") {
			switch arg {
			case "-l":
				showL = true
			case "-w":
				showW = true
			case "-c":
				showC = true
			default:
				fmt.Fprintf(stderr, "wc: unknown flag %q\n", arg)
				return 1
			}
			continue
		}
		files = append(files, arg)
	}

	switch {
	case len(files) == 0:
		fmt.Fprintln(stderr, "wc: missing file operand")
		return 1
	case len(files) > 1:
		fmt.Fprintf(stderr, "wc: too many file operands: %s\n", strings.Join(files, " "))
		return 1
	}

	stats, err := CountFile(files[0])
	if err != nil {
		fmt.Fprintf(stderr, "wc: cannot read %s: %v\n", files[0], err)
		return 1
	}

	if _, err := io.WriteString(stdout, stats.Format(showL, showW, showC)); err != nil {
		fmt.Fprintf(stderr, "wc: cannot write output: %v\n", err)
		return 1
	}
	return 0
}

// expandShortFlags 把 -lw 这类合并短开关预展开成 -l -w。
// 只有全部字符都是已知开关（l/w/c）时才展开，其余参数原样保留，
// 由 Run 统一做未知开关的报错处理。
func expandShortFlags(args []string) []string {
	expanded := make([]string, 0, len(args))
	for _, arg := range args {
		if !isMergedShortFlags(arg) {
			expanded = append(expanded, arg)
			continue
		}
		for i := 1; i < len(arg); i++ {
			expanded = append(expanded, "-"+string(arg[i]))
		}
	}
	return expanded
}

// isMergedShortFlags 判断 arg 是否形如 -lw（单短横线、长度 > 2、字符全部为 l/w/c）。
func isMergedShortFlags(arg string) bool {
	if len(arg) <= 2 || arg[0] != '-' || arg[1] == '-' {
		return false
	}
	for i := 1; i < len(arg); i++ {
		switch arg[i] {
		case 'l', 'w', 'c':
		default:
			return false
		}
	}
	return true
}
