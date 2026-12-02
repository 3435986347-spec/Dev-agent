//! 集成测试：通过 `env!("CARGO_BIN_EXE_wcrs")` 启动真实二进制，
//! 断言规格要求的 stdout、退出码与 stderr 行为。

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::atomic::{AtomicU64, Ordering};

const BIN: &str = env!("CARGO_BIN_EXE_wcrs");

static COUNTER: AtomicU64 = AtomicU64::new(0);

/// 结束后自动删除的临时文件。
/// 文件名 = 进程 id + 测试名 + 原子序号，保证并发测试之间互不覆盖。
struct TempFile {
    path: PathBuf,
}

impl TempFile {
    fn new(test_name: &str, contents: &[u8]) -> Self {
        let seq = COUNTER.fetch_add(1, Ordering::SeqCst);
        let mut path = env::temp_dir();
        path.push(format!(
            "wcrs_it_{}_{}_{}.txt",
            std::process::id(),
            test_name,
            seq
        ));
        fs::write(&path, contents).expect("写入临时文件失败");
        Self { path }
    }

    fn path(&self) -> &Path {
        &self.path
    }

    fn arg(&self) -> String {
        self.path
            .to_str()
            .expect("临时文件路径不是合法 UTF-8")
            .to_string()
    }
}

impl Drop for TempFile {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}

/// 生成一个保证不存在的路径（同样带进程 id 与序号，避免与其他测试撞名）。
fn nonexistent_path(test_name: &str) -> PathBuf {
    let seq = COUNTER.fetch_add(1, Ordering::SeqCst);
    let mut path = env::temp_dir();
    path.push(format!(
        "wcrs_it_{}_{}_{}_missing.txt",
        std::process::id(),
        test_name,
        seq
    ));
    let _ = fs::remove_file(&path);
    assert!(!path.exists(), "用于测试的路径不应该存在: {:?}", path);
    path
}

fn run<S: AsRef<std::ffi::OsStr>>(args: &[S]) -> Output {
    Command::new(BIN)
        .args(args)
        .output()
        .unwrap_or_else(|e| panic!("无法启动二进制 {BIN}: {e}"))
}

fn stdout_of(output: &Output) -> String {
    String::from_utf8_lossy(&output.stdout).into_owned()
}

fn stderr_of(output: &Output) -> String {
    String::from_utf8_lossy(&output.stderr).into_owned()
}

fn assert_exit(output: &Output, expected: i32) {
    assert_eq!(
        output.status.code(),
        Some(expected),
        "期望退出码 {expected}，实际 {:?}，stderr = {:?}",
        output.status.code(),
        stderr_of(output)
    );
}

/// 成功场景：退出码 0、stdout 精确匹配、stderr 为空。
fn assert_success_output(output: &Output, expected_stdout: &str) {
    assert_exit(output, 0);
    assert_eq!(stdout_of(output), expected_stdout);
    assert!(
        stderr_of(output).is_empty(),
        "成功场景不应写 stderr，实际: {:?}",
        stderr_of(output)
    );
}

/// 错误场景：退出码匹配且 stderr 非空。
fn assert_failure_output(output: &Output, expected_code: i32) {
    assert_exit(output, expected_code);
    let err = stderr_of(output);
    assert!(
        !err.trim().is_empty(),
        "错误场景必须向 stderr 输出提示，实际为空"
    );
}

#[test]
fn no_flags_prints_lines_words_bytes() {
    let file = TempFile::new("no_flags", b"hello world\nfoo\n");
    let out = run(&[file.arg()]);
    assert_success_output(&out, "2 3 16\n");
}

#[test]
fn dash_l_prints_only_lines() {
    let file = TempFile::new("dash_l", b"hello world\nfoo\n");
    let out = run(&["-l".to_string(), file.arg()]);
    assert_success_output(&out, "2\n");
}

#[test]
fn dash_w_prints_only_words() {
    let file = TempFile::new("dash_w", b"hello world\nfoo\n");
    let out = run(&["-w".to_string(), file.arg()]);
    assert_success_output(&out, "3\n");
}

#[test]
fn dash_c_prints_only_bytes() {
    let file = TempFile::new("dash_c", b"hello world\nfoo\n");
    let out = run(&["-c".to_string(), file.arg()]);
    assert_success_output(&out, "16\n");
}

#[test]
fn dash_l_and_c_print_lines_then_bytes() {
    let file = TempFile::new("dash_l_c", b"hello world\nfoo\n");
    let out = run(&["-l".to_string(), "-c".to_string(), file.arg()]);
    assert_success_output(&out, "2 16\n");
}

#[test]
fn file_without_trailing_newline_counts_one_line() {
    let file = TempFile::new("no_trailing_newline", b"a b");
    let out = run(&[file.arg()]);
    assert_success_output(&out, "1 2 3\n");
}

#[test]
fn empty_file_prints_zeros() {
    let file = TempFile::new("empty", b"");
    let out = run(&[file.arg()]);
    assert_success_output(&out, "0 0 0\n");
}

#[test]
fn missing_file_exits_1_with_stderr() {
    let path = nonexistent_path("missing_file");
    let out = run(&[path]);
    assert_failure_output(&out, 1);
}

#[test]
fn no_args_exits_2_with_stderr() {
    let out = run::<&str>(&[]);
    assert_failure_output(&out, 2);
}

#[test]
fn unknown_option_exits_2_with_stderr() {
    let file = TempFile::new("unknown_option", b"hello world\nfoo\n");
    let out = run(&["-x".to_string(), file.arg()]);
    assert_failure_output(&out, 2);
}

#[test]
fn two_files_exits_2_with_stderr() {
    let first = TempFile::new("two_files_a", b"hello world\nfoo\n");
    let second = TempFile::new("two_files_b", b"a b");
    let out = run(&[first.arg(), second.arg()]);
    assert_failure_output(&out, 2);
}
