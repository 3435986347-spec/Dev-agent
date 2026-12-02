package main

import "os"

// usageText 是 wc 的命令行用法说明，缺失参数时打印到 stderr。
const usageText = "用法: wc [-l] [-w] [-c] <file>"

func main() {
	// 退出码完全由 Run 决定：成功 0，参数缺失/多余或文件读取失败 1。
	os.Exit(Run(os.Args[1:], os.Stdout, os.Stderr))
}
