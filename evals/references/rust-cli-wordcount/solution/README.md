# wcrs

用 Rust 实现的零依赖（仅标准库）命令行工具，统计单个文本文件的行数、词数、字节数。

## 安装

需要 Rust 工具链（`cargo`）。在仓库根目录执行：

```sh
cargo build --release
```

构建产物为 `target/release/wcrs`，可直接运行或复制到 `PATH` 中：

```sh
./target/release/wcrs --help
cp target/release/wcrs ~/.local/bin/
```

注意：本工具不支持长选项（如 `--help`），未知选项会按参数错误处理（退出码 2）。

## 运行

用法：

```
wcrs [-l] [-w] [-c] <file>
```

- `-l`：只输出行数
- `-w`：只输出词数
- `-c`：只输出字节数
- 不带任何开关：按 `<lines> <words> <bytes>` 顺序输出三个数字，单空格分隔，行尾一个换行
- 开关可组合：组合时按 l、w、c 的固定顺序输出被选中的数字；同一开关重复出现视为合法

### 示例

准备一个测试文件：

```sh
printf 'hello world\nfoo\n' > /tmp/wcrs_a.txt
```

无开关（三个计数）：

```sh
$ ./target/release/wcrs /tmp/wcrs_a.txt
2 3 16
```

单个开关：

```sh
$ ./target/release/wcrs -l /tmp/wcrs_a.txt
2
$ ./target/release/wcrs -w /tmp/wcrs_a.txt
3
$ ./target/release/wcrs -c /tmp/wcrs_a.txt
16
```

组合开关（顺序固定为 l 在前、c 在后）：

```sh
$ ./target/release/wcrs -l -c /tmp/wcrs_a.txt
2 16
$ ./target/release/wcrs -w -c /tmp/wcrs_a.txt
3 16
$ ./target/release/wcrs -l -w -c /tmp/wcrs_a.txt
2 3 16
```

无末尾换行的文件（行数仍为 1）：

```sh
$ printf 'a b' > /tmp/wcrs_b.txt
$ ./target/release/wcrs /tmp/wcrs_b.txt
1 2 3
```

空文件：

```sh
$ : > /tmp/wcrs_empty.txt
$ ./target/release/wcrs /tmp/wcrs_empty.txt
0 0 0
```

### 计数口径

- 行数：文件中 `\n` 的出现次数；若最后一个字节不是 `\n` 则再加 1；空文件为 0（与 `wc -l` 一致）
- 词数：被空白字符（空格、`\t`、`\n`、`\r` 等）分隔的非空片段个数，连续空白不产生空词
- 字节数：文件的原始字节长度（不是字符数；UTF-8 中文等多字节字符每个字符占多个字节）
- 非法 UTF-8 文件按字节扫描计数，不会 panic

### 退出码

| 退出码 | 含义 | 输出位置 |
|---|---|---|
| 0 | 成功 | 计数写到 stdout |
| 1 | 文件不存在或不可读 | 错误提示写到 stderr |
| 2 | 参数错误（未知选项、缺少文件参数、多于一个文件参数） | 用法/错误提示写到 stderr |

示例：

```sh
$ ./target/release/wcrs /tmp/wcrs_no_such_file.txt
wcrs: cannot read '/tmp/wcrs_no_such_file.txt': No such file or directory (os error 2)
$ echo $?
1
$ ./target/release/wcrs
wcrs: missing file operand
$ echo $?
2
```

### 已知限制

- 整文件一次性读入内存（`std::fs::read`），因此内存占用与文件大小正相关，超大文件（如数 GB）不适用；后续可改为 `BufReader` 流式扫描
- 一次只处理一个文件，不支持多文件参数与总计行（total）
- 不支持从 stdin 读取（`-` 不会被当作标准输入）
- 只支持 `-l` / `-w` / `-c`，不提供 `-m`、`-L` 等其它 wc 开关，也不做递归目录扫描或 glob 匹配
- 输出只有数字，不含文件名与对齐填充

## 测试

```sh
cargo test
```

测试包含：

- 单元测试（`src/count.rs`、`src/cli.rs`）：行数/词数/字节数的计数口径、空文件、无末尾换行、非法 UTF-8、开关组合与格式化顺序、参数错误分类
- 集成测试（`tests/cli.rs`）：通过 `env!("CARGO_BIN_EXE_wcrs")` 启动真实二进制，断言 stdout、退出码与 stderr

只看测试清单：

```sh
cargo test -- --list
```

只跑某个测试：

```sh
cargo test count_lines
```
