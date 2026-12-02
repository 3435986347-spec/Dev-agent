//! 计数逻辑：对字节切片计算行数、词数、字节数，纯函数无 IO。
//!
//! 非法 UTF-8 一律通过 `String::from_utf8_lossy` 处理，不做字节索引切片，保证不 panic。

/// 一次计数得到的三个结果。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Counts {
    pub lines: u64,
    pub words: u64,
    pub bytes: u64,
}

/// 行数：统计 `\n` 的个数；若最后一个字节不是 `\n` 则再加 1；空切片为 0。
pub fn count_lines(data: &[u8]) -> u64 {
    if data.is_empty() {
        return 0;
    }

    let newlines = data.iter().filter(|&&b| b == b'\n').count() as u64;
    match data.last() {
        Some(b'\n') => newlines,
        Some(_) => newlines + 1,
        None => 0,
    }
}

/// 词数：按空白字符切分后的非空片段个数，连续空白不产生空词。
pub fn count_words(data: &[u8]) -> u64 {
    String::from_utf8_lossy(data).split_whitespace().count() as u64
}

/// 字节数：原始字节长度。
pub fn count_bytes(data: &[u8]) -> u64 {
    data.len() as u64
}

/// 一次性计算行数、词数、字节数。
pub fn count(data: &[u8]) -> Counts {
    Counts {
        lines: count_lines(data),
        words: count_words(data),
        bytes: count_bytes(data),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn count_lines_handles_empty_and_trailing_newline() {
        assert_eq!(count_lines(b""), 0);
        assert_eq!(count_lines(b"a\n"), 1);
        assert_eq!(count_lines(b"a"), 1);
        assert_eq!(count_lines(b"hello world\nfoo\n"), 2);
    }

    #[test]
    fn count_lines_counts_only_newline_bytes() {
        assert_eq!(count_lines(b"\n\n"), 2);
        assert_eq!(count_lines(b"a\r\nb"), 2);
        assert_eq!(count_lines(b"a\r\nb\r\n"), 2);
    }

    #[test]
    fn count_words_splits_on_whitespace() {
        assert_eq!(count_words(b"hello world\nfoo\n"), 3);
        assert_eq!(count_words(b""), 0);
        assert_eq!(count_words(b"   \t\n\r "), 0);
        assert_eq!(count_words(b"a  b\tc"), 3);
    }

    #[test]
    fn count_words_tolerates_invalid_utf8() {
        assert_eq!(count_words(b"\xff\xfe ab"), 2);
        assert_eq!(count_words(b"\xf0\x28\x8c\x28"), 1);
    }

    #[test]
    fn count_bytes_is_raw_length() {
        assert_eq!(count_bytes(b"hello world\nfoo\n"), 16);
        assert_eq!(count_bytes(b"a b"), 3);
        assert_eq!(count_bytes(b"\xc3\xa9"), 2);
        assert_eq!(count_bytes(b""), 0);
    }

    #[test]
    fn count_returns_all_three() {
        assert_eq!(
            count(b""),
            Counts {
                lines: 0,
                words: 0,
                bytes: 0
            }
        );
        assert_eq!(
            count(b"a b"),
            Counts {
                lines: 1,
                words: 2,
                bytes: 3
            }
        );
        assert_eq!(
            count(b"hello world\nfoo\n"),
            Counts {
                lines: 2,
                words: 3,
                bytes: 16
            }
        );
    }
}
