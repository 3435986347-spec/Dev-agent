# wc

用 Go 实现的命令行工具：统计单个文本文件的行数、词数、字符数（字节），支持 `-l` / `-w` / `-c` 单选或组合输出。

## 安装

需要 Go 1.21 或更高版本（`go.mod` 声明 `module github.com/example/wc`）。

在工作区根目录编译（不产出文件，仅校验）：

```bash
go build ./...
```

编译出可执行文件 `wc`（Windows 下为 `wc.exe`）：

```bash
go build -o wc .
```

或直接安装到 `$GOBIN`（默认 `$GOPATH/bin`）：

```bash
go install .
```

## 运行

用法：

```
wc [flags] <file>
```

开关：

- `-l`：只输出行数
- `-w`：只输出词数
- `-c`：只输出字符数（按**字节**计算）
- 不带任何开关：按 `行数 词数 字符数` 的顺序输出三个数，空格分隔

示例：`testdata.txt` 内容为 `a b\nc\n`（两行，第二行带换行）。

```bash
$ go run . testdata.txt
2 3 6
$ go run . -l testdata.txt
2
$ go run . -w testdata.txt
3
$ go run . -c testdata.txt
6
$ go run . -l -w testdata.txt
2 3
```

多个开关同时给出时，按 `l`、`w`、`c` 的固定顺序以单个空格连接成一行输出；`-lw` 这类合并写法等价于 `-l -w`。

语义说明：

- **`-c` 是字节语义**，与 Unix `wc -c` 一致，即文件原始字节数；中文每个汉字按 UTF-8 计 3 字节。例如内容为 `你好 世界\n` 的文件输出为 `1 2 14`。
- 行数以 `\n` 计数；文件末尾没有换行时，最后一行仍然计入。
- 词数按 `strings.Fields` 语义统计：以 Unicode 空白分隔的非空 token 个数。
- 空文件统计为 `0 0 0`。

限制：

- **只接受一个文件参数**，不支持多文件与总计行，也不支持从 stdin 读取；未给文件或多给文件都会向 stderr 打印错误并以退出码 1 结束。
- 文件不存在或读取失败时，向 stderr 打印错误信息并以退出码 1 结束，例如：

  ```bash
  $ go run . missing.txt
  wc: cannot read "missing.txt": open missing.txt: no such file or directory
  $ echo $?
  1
  ```

- 文件被一次性读入内存后再统计，超大文件请注意内存占用。

## 测试

运行全部测试：

```bash
go test ./...
```

查看每个用例的详情：

```bash
go test -v ./...
```

测试覆盖：行数统计（末尾无换行、空文件、多空行）、词数、字节数、Unicode 文本、输出格式化与参数校验。
