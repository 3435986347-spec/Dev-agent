//! 参数解析与输出格式化（纯标准库）。

use std::path::PathBuf;

use crate::count::Counts;

/// 需要输出哪些计数项。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Selection {
    pub lines: bool,
    pub words: bool,
    pub bytes: bool,
}

impl Selection {
    /// 无开关时的默认选择：三者全输出。
    pub fn all() -> Self {
        Selection {
            lines: true,
            words: true,
            bytes: true,
        }
    }
}

/// 参数错误。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CliError {
    UnknownOption(String),
    MissingFile,
    MultipleFiles,
}

const USAGE: &str = "用法: wcrs [-l] [-w] [-c] <file>";

impl CliError {
    /// 参数错误统一退出码 2。
    pub fn exit_code(&self) -> i32 {
        2
    }

    /// 写入 stderr 的提示文本。
    pub fn message(&self) -> String {
        match self {
            CliError::UnknownOption(opt) => {
                format!("wcrs: 未知选项 '{}'\n{}", opt, USAGE)
            }
            CliError::MissingFile => format!("wcrs: 缺少文件参数\n{}", USAGE),
            CliError::MultipleFiles => format!("wcrs: 只接受一个文件参数\n{}", USAGE),
        }
    }
}

/// 解析 argv（不含程序名），返回选择位与文件路径。
///
/// 三个开关出现即置位，重复出现合法；未出现任何开关时选择全部计数。
pub fn parse<I: Iterator<Item = String>>(args: I) -> Result<(Selection, PathBuf), CliError> {
    let mut selection = Selection {
        lines: false,
        words: false,
        bytes: false,
    };
    let mut any_flag = false;
    let mut file: Option<PathBuf> = None;

    for arg in args {
        match arg.as_str() {
            "-l" => {
                selection.lines = true;
                any_flag = true;
            }
            "-w" => {
                selection.words = true;
                any_flag = true;
            }
            "-c" => {
                selection.bytes = true;
                any_flag = true;
            }
            other if other.starts_with('-') => {
                return Err(CliError::UnknownOption(other.to_string()));
            }
            other => {
                if file.is_some() {
                    return Err(CliError::MultipleFiles);
                }
                file = Some(PathBuf::from(other));
            }
        }
    }

    let path = file.ok_or(CliError::MissingFile)?;
    if !any_flag {
        selection = Selection::all();
    }
    Ok((selection, path))
}

/// 按 l、w、c 固定顺序拼接选中项，单个空格分隔，末尾一个 '\n'。
pub fn format_counts(counts: &Counts, selection: &Selection) -> String {
    let mut parts: Vec<String> = Vec::with_capacity(3);
    if selection.lines {
        parts.push(counts.lines.to_string());
    }
    if selection.words {
        parts.push(counts.words.to_string());
    }
    if selection.bytes {
        parts.push(counts.bytes.to_string());
    }
    let mut out = parts.join(" ");
    out.push('\n');
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(items: &[&str]) -> std::vec::IntoIter<String> {
        items
            .iter()
            .map(|s| (*s).to_string())
            .collect::<Vec<String>>()
            .into_iter()
    }

    fn counts_2_3_16() -> Counts {
        Counts {
            lines: 2,
            words: 3,
            bytes: 16,
        }
    }

    #[test]
    fn parse_no_flags_selects_all() {
        let (sel, path) = parse(args(&["f.txt"])).expect("应当解析成功");
        assert_eq!(sel, Selection::all());
        assert_eq!(path, PathBuf::from("f.txt"));
    }

    #[test]
    fn parse_single_options() {
        let (sel, _) = parse(args(&["-l", "f"])).expect("应当解析成功");
        assert_eq!(
            sel,
            Selection {
                lines: true,
                words: false,
                bytes: false
            }
        );
        let (sel, _) = parse(args(&["-w", "f"])).expect("应当解析成功");
        assert!(sel.words && !sel.lines && !sel.bytes);
        let (sel, _) = parse(args(&["-c", "f"])).expect("应当解析成功");
        assert!(sel.bytes && !sel.lines && !sel.words);
    }

    #[test]
    fn parse_combined_options() {
        let (sel, _) = parse(args(&["-l", "-c", "f"])).expect("应当解析成功");
        assert!(sel.lines && sel.bytes && !sel.words);
    }

    #[test]
    fn parse_duplicate_options_allowed() {
        let (sel, _) = parse(args(&["-l", "-l", "f"])).expect("应当解析成功");
        assert_eq!(
            sel,
            Selection {
                lines: true,
                words: false,
                bytes: false
            }
        );
    }

    #[test]
    fn parse_missing_file() {
        let err = parse(args(&[])).expect_err("应当报错");
        assert_eq!(err, CliError::MissingFile);
        assert_eq!(err.exit_code(), 2);
        assert!(!err.message().is_empty());
    }

    #[test]
    fn parse_unknown_option() {
        let err = parse(args(&["-x", "f"])).expect_err("应当报错");
        assert_eq!(err, CliError::UnknownOption("-x".to_string()));
        assert_eq!(err.exit_code(), 2);
        assert!(err.message().contains("-x"));
    }

    #[test]
    fn parse_multiple_files() {
        let err = parse(args(&["a", "b"])).expect_err("应当报错");
        assert_eq!(err, CliError::MultipleFiles);
        assert_eq!(err.exit_code(), 2);
        assert!(!err.message().is_empty());
    }

    #[test]
    fn format_counts_all_fields() {
        let out = format_counts(&counts_2_3_16(), &Selection::all());
        assert_eq!(out, "2 3 16\n");
    }

    #[test]
    fn format_counts_lines_only() {
        let sel = Selection {
            lines: true,
            words: false,
            bytes: false,
        };
        assert_eq!(format_counts(&counts_2_3_16(), &sel), "2\n");
    }

    #[test]
    fn format_counts_lines_then_bytes() {
        let sel = Selection {
            lines: true,
            words: false,
            bytes: true,
        };
        assert_eq!(format_counts(&counts_2_3_16(), &sel), "2 16\n");
    }

    #[test]
    fn format_counts_bytes_only() {
        let sel = Selection {
            lines: false,
            words: false,
            bytes: true,
        };
        assert_eq!(format_counts(&counts_2_3_16(), &sel), "16\n");
    }
}
