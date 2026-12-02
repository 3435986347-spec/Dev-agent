package main

import (
	"bytes"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestFormat(t *testing.T) {
	stats := Stats{Lines: 2, Words: 3, Bytes: 6}

	tests := []struct {
		name                string
		showL, showW, showC bool
		want                string
	}{
		{"no flags shows all", false, false, false, "2 3 6\n"},
		{"lines only", true, false, false, "2\n"},
		{"words only", false, true, false, "3\n"},
		{"bytes only", false, false, true, "6\n"},
		{"lines and words", true, true, false, "2 3\n"},
		{"words and bytes", false, true, true, "3 6\n"},
		{"lines and bytes", true, false, true, "2 6\n"},
		{"all flags", true, true, true, "2 3 6\n"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := stats.Format(tt.showL, tt.showW, tt.showC)
			if got != tt.want {
				t.Fatalf("Format(%v, %v, %v) = %q, want %q", tt.showL, tt.showW, tt.showC, got, tt.want)
			}
		})
	}
}

func TestFormatZeroStats(t *testing.T) {
	var stats Stats
	if got, want := stats.Format(false, false, false), "0 0 0\n"; got != want {
		t.Fatalf("Format on zero Stats = %q, want %q", got, want)
	}
	if got, want := stats.Format(false, false, true), "0\n"; got != want {
		t.Fatalf("Format(0,0,1) on zero Stats = %q, want %q", got, want)
	}
}

func TestRun(t *testing.T) {
	dir := t.TempDir()

	path := filepath.Join(dir, "testdata.txt")
	if err := os.WriteFile(path, []byte("a b\nc\n"), 0o600); err != nil {
		t.Fatalf("write temp file: %v", err)
	}

	emptyPath := filepath.Join(dir, "empty.txt")
	if err := os.WriteFile(emptyPath, nil, 0o600); err != nil {
		t.Fatalf("write empty temp file: %v", err)
	}

	missingPath := filepath.Join(dir, "missing.txt")

	tests := []struct {
		name       string
		args       []string
		wantCode   int
		wantStdout string
		wantStderr string // 空字符串表示要求 stderr 为空，否则要求包含该子串
	}{
		{"no flags prints all", []string{path}, 0, "2 3 6\n", ""},
		{"lines only", []string{"-l", path}, 0, "2\n", ""},
		{"words only", []string{"-w", path}, 0, "3\n", ""},
		{"bytes only", []string{"-c", path}, 0, "6\n", ""},
		{"separate flags", []string{"-l", "-w", path}, 0, "2 3\n", ""},
		{"merged flags", []string{"-lw", path}, 0, "2 3\n", ""},
		{"merged flags keep l,w,c order", []string{"-cl", path}, 0, "2 6\n", ""},
		{"empty file", []string{emptyPath}, 0, "0 0 0\n", ""},
		{"missing operand", nil, 1, "", "file operand"},
		{"too many operands", []string{path, emptyPath}, 1, "", "too many"},
		{"unknown flag", []string{"-z", path}, 1, "", "unknown flag"},
		{"unknown flag in merged form", []string{"-lz", path}, 1, "", "unknown flag"},
		{"missing file", []string{missingPath}, 1, "", "cannot read"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			var stdout, stderr bytes.Buffer
			code := Run(tt.args, &stdout, &stderr)

			if code != tt.wantCode {
				t.Fatalf("Run(%v) exit code = %d, want %d (stderr=%q)", tt.args, code, tt.wantCode, stderr.String())
			}
			if got := stdout.String(); got != tt.wantStdout {
				t.Fatalf("Run(%v) stdout = %q, want %q", tt.args, got, tt.wantStdout)
			}
			if tt.wantStderr == "" {
				if stderr.Len() != 0 {
					t.Fatalf("Run(%v) stderr = %q, want empty", tt.args, stderr.String())
				}
				return
			}
			if !strings.Contains(stderr.String(), tt.wantStderr) {
				t.Fatalf("Run(%v) stderr = %q, want it to contain %q", tt.args, stderr.String(), tt.wantStderr)
			}
		})
	}
}
