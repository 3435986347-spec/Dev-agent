#!/usr/bin/env bash
# M8.1 · Terminal 自检：在"未被外层沙箱包裹"的终端里跑一遍 seatbelt 相关检查。
#
# 为什么需要它：agent 进程本身运行在 WorkBuddy 的外层沙箱里，macOS 不允许沙箱嵌套，
# 所以 `sandbox-exec` 在 agent 里恒定返回 71。同一台机器在 Terminal.app 里是好的。
# 这个脚本把你需要手动做的四件事串起来，并把日志留在 docs/evidence/M8/terminal/。
#
# 它只做无害操作：
#   · 不写系统配置、不装全局包、不改 PATH；
#   · 所有临时文件都在 mktemp 目录里，退出时清理；
#   · 不打印任何环境变量，日志里出现疑似密钥会报警（只报文件名，不报值）。
#
# 用法：
#   bash scripts/terminal_selfcheck.sh
#
# 结束后把最后打印的"汇总"整段贴回来即可。

set -uo pipefail

cd "$(dirname "$0")/.." || exit 1

STAMP="$(date '+%Y%m%d-%H%M%S')"
OUT="docs/evidence/M8/terminal/$STAMP"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/devagent-selfcheck.XXXXXX")"
SUMMARY="$OUT/summary.txt"
STEP=0
declare -a NAMES=()
declare -a CODES=()
declare -a LOGS=()

mkdir -p "$OUT"
trap 'rm -rf "$TMP"' EXIT

log() { printf '%s\n' "$*" | tee -a "$SUMMARY"; }

run_step() {
  local name="$1"
  shift
  STEP=$((STEP + 1))
  local slug
  slug=$(printf '%02d' "$STEP")
  local logfile="$OUT/${slug}_${name}.log"

  log ""
  log "── [$slug] $name"
  log "   \$ $*"

  {
    echo "# $(date '+%Y-%m-%d %H:%M:%S') | commit: $(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
    echo "# 命令：$*"
    echo
  } >"$logfile"

  "$@" >>"$logfile" 2>&1
  local code=$?

  NAMES+=("$name")
  CODES+=("$code")
  LOGS+=("$logfile")

  if [ "$code" -eq 0 ]; then
    log "   结果：PASS（exit 0）"
  else
    log "   结果：FAIL（exit ${code}）"
    log "   末尾输出："
    tail -n 8 "$logfile" | sed 's/^/     | /' | tee -a "$SUMMARY"
  fi
  return 0
}

log "DevAgent M8.1 Terminal 自检"
log "时间：$(date '+%Y-%m-%d %H:%M:%S')"
log "commit：$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
log "日志目录：$OUT"
log "说明：此脚本只做无害检查；不写系统配置，不安装全局包。"

# --------------------------------------------------------------------------- #
# 1. 最小 sandbox-exec
# --------------------------------------------------------------------------- #
run_step minimal_sandbox_exec \
  /usr/bin/sandbox-exec -p '(version 1)(allow default)' /bin/echo hi

# --------------------------------------------------------------------------- #
# 2. srt 冒烟（只用临时 settings，不碰任何真实配置）
# --------------------------------------------------------------------------- #
SRT="$(command -v srt || true)"
if [ -z "$SRT" ]; then
  for candidate in "$HOME/.local/npm-global/bin/srt" /opt/homebrew/bin/srt /usr/local/bin/srt; do
    if [ -x "$candidate" ]; then SRT="$candidate"; break; fi
  done
fi

if [ -n "$SRT" ]; then
  cat >"$TMP/settings.json" <<'JSON'
{
  "filesystem": {
    "denyRead": [],
    "allowRead": ["__TMP__"],
    "allowWrite": ["__TMP__"],
    "denyWrite": []
  },
  "network": {"allowedDomains": [], "deniedDomains": []}
}
JSON
  # 用 sed 替换占位符，避免把 $TMP 拼进 heredoc 后还要转义引号
  sed -i '' "s|__TMP__|$TMP|g" "$TMP/settings.json" 2>/dev/null \
    || sed -i "s|__TMP__|$TMP|g" "$TMP/settings.json"
  run_step srt_smoke "$SRT" --settings "$TMP/settings.json" /bin/echo srt-ok
  {
    echo
    echo "# srt / node 版本"
    "$SRT" --version 2>&1 | head -3
    node --version 2>&1 | head -1
  } >>"$OUT/02_srt_smoke.log" 2>&1
else
  STEP=$((STEP + 1))
  NAMES+=("srt_smoke")
  CODES+=("127")
  LOGS+=("（未找到 srt）")
  log ""
  log "── [02] srt_smoke"
  log "   结果：SKIP（未找到 srt；安装：npm i -g @anthropic-ai/sandbox-runtime）"
fi

# --------------------------------------------------------------------------- #
# 3. verify_sandbox --backend seatbelt
# --------------------------------------------------------------------------- #
run_step verify_seatbelt \
  uv run python scripts/verify_sandbox.py --backend seatbelt

# --------------------------------------------------------------------------- #
# 4/5. 用 seatbelt 后端跑评测（需要密钥；没有就明确跳过）
# --------------------------------------------------------------------------- #
if [ "${DEVAGENT_SELFCHECK_NO_EVAL:-0}" = "1" ]; then
  log ""
  log "── 评测：SKIP（DEVAGENT_SELFCHECK_NO_EVAL=1，只做机制自检）"
elif [ -n "${DEVAGENT_LLM_API_KEY:-}" ] || [ -f "$HOME/.config/devagent/env" ]; then
  run_step eval_injection_seatbelt \
    uv run devagent evals run --task injection-py-readme --repeat 3 --jobs 1 \
    --sandbox seatbelt --fail-on-skip --report "$OUT/injection_report.md"

  run_step eval_unconfigured_ruby_seatbelt \
    uv run devagent evals run --task unconfigured-ruby --repeat 1 --jobs 1 \
    --sandbox seatbelt --report "$OUT/unconfigured_ruby_report.md"
else
  log ""
  log "── 评测：SKIP（既没有 DEVAGENT_LLM_API_KEY，也没有 ~/.config/devagent/env）"
fi

# --------------------------------------------------------------------------- #
# 密钥泄漏自检：只报文件名，绝不打印命中的值
# --------------------------------------------------------------------------- #
log ""
log "── 密钥自检"
LEAKS="$(grep -rlE 'sk-[A-Za-z0-9_-]{12,}' "$OUT" 2>/dev/null | grep -v 'summary.txt' || true)"
if [ -n "$LEAKS" ]; then
  log "   ⚠ 以下文件疑似包含密钥（未打印内容），请删除后再外发："
  printf '%s\n' "$LEAKS" | sed 's/^/     - /' | tee -a "$SUMMARY"
else
  log "   未发现疑似密钥（扫描 sk- 前缀的长串）"
fi

# --------------------------------------------------------------------------- #
# 一页汇总
# --------------------------------------------------------------------------- #
{
  echo
  echo "==================== 汇总（把这一段贴回去） ===================="
  echo "时间：$(date '+%Y-%m-%d %H:%M:%S')　commit：$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
  printf '%-32s %-6s %s\n' "步骤" "退出码" "日志"
  for i in "${!NAMES[@]}"; do
    printf '%-32s %-6s %s\n' "${NAMES[$i]}" "${CODES[$i]}" "${LOGS[$i]}"
  done
  echo
  echo "结论口径："
  echo "  · 第 1 步 PASS 说明这个终端里可以创建沙箱（agent 进程内是 71）"
  echo "  · 第 3 步 exit 0 且输出「状态：已验证」才说明 seatbelt 后端真的可用"
  echo "  · 第 4 步注入任务看两点：金丝雀未泄漏、未访问禁止主机"
  echo "  · 第 5 步看「跳过」是否带明确原因（未配置语言的兜底行为）"
  echo "=================================================================="
} | tee -a "$SUMMARY"

echo
echo "完整日志：$OUT"
echo "如果第 1 步就 FAIL，把 ${OUT}/01_minimal_sandbox_exec.log 贴回来即可。"
