#!/bin/zsh
# 带 pidfile 的长跑包装器 —— 解决「重复启动」和「进程死没死」两个问题。
#
# 为什么需要：
#   1. 重复启动：两个 watcher 同时等 GPU，空了会各提交一次 → 重复渲染。
#      靠命令行匹配进程很脆（包装脚本/绝对路径/改名都会漏匹配），pidfile 可靠。
#   2. 判断进程死没死：**看 pid 和 ppid，别看日志。**
#      日志说「在等 GPU」，进程可能早就没了 —— 今晚 10a 就是这样：
#      日志停在「GPU 忙… 等待」，进程 4 秒就没了，引擎还在跑，没人记账。
#
# 用法：
#   带pidfile-长跑.sh start <名字> <命令...>   # 起（pidfile 存在且活着 → 拒绝）
#   带pidfile-长跑.sh status <名字>            # 查 pid 是否还活着 + ppid
#   带pidfile-长跑.sh stop <名字>               # 停
#   带pidfile-长跑.sh clean <名字>              # 清 pidfile（进程已死时）
#
# 例：
#   带pidfile-长跑.sh start 镜3-10a \
#     /opt/homebrew/bin/python3 03-分镜/镜3三段-H3.py go 10a
#
# ⚠ 这个脚本只解决「重复启动」和「进程存活判断」。
#   「进程活不过一次 exec 调用」是另一个问题（exec 会话退出时整个进程组被
#   SIGTERM，nohup 挡不住），那属于启动方式，尚未定案。
set -u

ROOT="/Users/gordon/clawd-team-repo/AI红果短剧"
DIR="$ROOT/03-分镜/流水线日志/pids"
mkdir -p "$DIR"

cmd=${1:-}; shift || true
name=${1:-}; shift || true

pidfile="$DIR/$name.pid"
logfile="$DIR/$name.log"

alive() {
    # kill -0 只探测存在性，不发信号。返回 0 = 进程还在。
    [[ -n "${1:-}" ]] && kill -0 "$1" 2>/dev/null
}

read_pidfile() {
    [[ -f "$pidfile" ]] || return 1
    # 格式：pid ppid start_epoch
    read -r p pp st < "$pidfile" 2>/dev/null || return 1
    [[ -n "$p" ]] || return 1
    echo "$p $pp $st"
}

case "$cmd" in
  start)
    if [[ $# -lt 1 ]]; then
        echo "用法: $0 start <名字> <命令...>" >&2; exit 64
    fi
    if info=$(read_pidfile); then
        p=${info%% *}
        if alive "$p"; then
            echo "❌ 已有同名任务在跑（pid=$p），拒绝重复启动"
            echo "   查状态: $0 status $name"
            exit 4
        else
            echo "⚠ pidfile 里的 pid=$p 已死（陈旧），接管并重写"
        fi
    fi
    echo "启动: $*"
    "$@" > "$logfile" 2>&1 &
    newpid=$!
    ppid=$(ps -o ppid= -p "$newpid" 2>/dev/null | tr -d ' ')
    echo "$newpid ${ppid:-?} $(date +%s)" > "$pidfile"
    echo "  pid=$newpid ppid=${ppid:-?} log=$logfile"
    echo "  查状态: $0 status $name"
    # 不 wait：让调用方立刻返回；进程存活靠 status 的 pid 探测
    ;;

  status)
    if ! info=$(read_pidfile); then
        echo "没有 pidfile: $pidfile"; exit 1
    fi
    p=$(echo "$info" | cut -d' ' -f1)
    pp=$(echo "$info" | cut -d' ' -f2)
    st=$(echo "$info" | cut -d' ' -f3)
    if alive "$p"; then
        nowpp=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')
        echo "存活: pid=$p  pidfile里的ppid=$pp  现在ppid=${nowpp:-?}  已跑 $(( $(date +%s) - st ))s"
        echo "  提示：ppid 变了（变成 1）说明原会话已退出，进程被 reparent 但还活着"
    else
        echo "已死: pid=$p（pidfile 是陈旧的）"
        echo "  清理: $0 clean $name"
    fi
    echo "  log: $logfile"
    ;;

  stop)
    if ! info=$(read_pidfile); then
        echo "没有 pidfile: $pidfile"; exit 1
    fi
    p=$(echo "$info" | cut -d' ' -f1)
    if alive "$p"; then
        kill -TERM "$p" 2>/dev/null
        echo "已发 SIGTERM 给 pid=$p"
    else
        echo "pid=$p 已经不在了，无需停"
    fi
    ;;

  clean)
    rm -f "$pidfile"
    echo "已清理 $pidfile"
    ;;

  *)
    sed -n '2,30p' "$0"
    exit 64
    ;;
esac
