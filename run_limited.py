#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""受限运行器：降低重负载 Python 任务对宿主（WorkBuddy / 整机）的冲击。

为什么需要它
------------
本仓库跑 Python 测试/脚本（尤其全量 pytest、PyInstaller 打包）时，曾因占用
过多内存导致 WorkBuddy 崩溃、甚至整机黑屏。本脚本提供两层真正有用的保护：

1. 优先级降级：把子进程优先级设为 idle / below_normal，降低对整机 CPU 的抢占，
   缓解"卡死"体感。用户可接受更慢的运行以换取不崩溃。（本机制在所有平台有效。）

2. 分批执行（--batch N）：把一整个 pytest 调用拆成每批 N 个用例、用独立子进程
   顺序跑，批与批之间由 OS 回收内存。这是本环境下**唯一能真正约束峰值内存**的
   手段——避免"一口气跑 177 个重 fixture 用例"把内存撑爆。

⚠️ 关于「内存硬上限」的重要说明（实测结论）
------------------------------------------
本沙箱（WorkBuddy 托管进程）里，**跨进程读取子进程内存的 API 被虚拟化**：
`GetProcessMemoryInfo` 对任意子进程都返回 1MB/8MB 的假值（同进程内直读则是
真实值），而 Windows JobObject 的「逐进程提交内存上限」在本嵌套 job 环境下
创建/指派均失败。因此「超限即杀」式的内存看门狗在此环境**无法真正生效**——
它只能作为尽力而为的兜底，绝不能依赖它来防止黑屏。要真正防止崩溃，请用
「--batch 小批 + 空闲时运行」策略，而非指望内存上限。

全程**仅依赖标准库**（ctypes + subprocess），不引入新依赖。Windows / Linux /
macOS 通用。

用法
----
  python run_limited.py <命令> [参数...]            # 单批运行（仅降级优先级）
  python run_limited.py --batch 20 python -m pytest tests/foo.py -q
                                                  # 每 20 个用例一批，分批跑

可选环境变量
------------
  OMNI_CPU_PRIORITY    子进程优先级，默认 below_normal
                        （idle 最安全但最慢；below_normal 折中）。
  OMNI_FORCE_SAFE_DEL  是否强制给子进程注入 CODEBUDDY_SAFE_DELETE_SANDBOX=0，
                        默认 1（本仓库 pytest/打包需要，避免 safe-delete 垫片中断）。

退出码
------
  子进程/分批全部正常：0。
  任一批次失败：沿用其退出码。
  参数错误：2。
"""

from __future__ import annotations

import os
import sys
import subprocess

# --------------------------------------------------------------------------
# 配置（来自环境变量）
# --------------------------------------------------------------------------
CPU_PRIORITY = os.environ.get("OMNI_CPU_PRIORITY", "below_normal").lower()
FORCE_SAFE_DEL = os.environ.get("OMNI_FORCE_SAFE_DEL", "1") == "1"

_PRIORITY_MAP = {
    "idle": 0x00000040,         # IDLE_PRIORITY_CLASS
    "low": 0x00000040,
    "below_normal": 0x00004000,  # BELOW_NORMAL_PRIORITY_CLASS
    "normal": 0x00000020,        # NORMAL_PRIORITY_CLASS
    "above_normal": 0x00008000,  # ABOVE_NORMAL_PRIORITY_CLASS
}


def _log(msg: str) -> None:
    sys.stderr.write(f"[run_limited] {msg}\n")
    sys.stderr.flush()


# --------------------------------------------------------------------------
# 优先级降级（真实生效）
# --------------------------------------------------------------------------
def _apply_priority_downgrade() -> None:
    """把当前（亦即未来子进程的）优先级降级。"""
    if sys.platform.startswith("win"):
        try:
            import ctypes

            klass = _PRIORITY_MAP.get(CPU_PRIORITY, _PRIORITY_MAP["below_normal"])
            ctypes.windll.kernel32.SetPriorityClass(
                ctypes.windll.kernel32.GetCurrentProcess(), klass
            )
        except Exception as exc:  # pragma: no cover
            _log(f"设置进程优先级失败（忽略）：{exc}")
    else:
        nice_map = {
            "idle": 19, "low": 19, "below_normal": 10,
            "normal": 0, "above_normal": -5,
        }
        try:
            os.nice(nice_map.get(CPU_PRIORITY, 10))
        except Exception as exc:  # pragma: no cover
            _log(f"设置 nice 失败（忽略）：{exc}")


# --------------------------------------------------------------------------
# 分批执行（真正能约束峰值内存的手段）
# --------------------------------------------------------------------------
def _collect_nodes(cmd: list[str]) -> list[str]:
    """用 pytest --co -q 收集所有用例 node id。失败返回 []。"""
    # 先剥掉已有的 -q/-v，否则 pytest 会输出压缩格式（"file: N"）而不逐行列用例
    clean = [a for a in cmd if a not in ("-q", "-v", "--quiet", "--verbose")]
    collect = subprocess.run(
        clean + ["--co", "-q"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    nodes = [ln.strip() for ln in collect.stdout.splitlines() if "::" in ln]
    return nodes


def _partition_cmd(cmd: list[str]) -> list[str]:
    """返回去掉「测试目标参数」后的命令骨架。分批时仅用 node id 切片替换目标，
    避免原命令里的 file::Class 与切片取并集导致整文件被反复执行。

    支持两种调用形态：
      1) <解释器> -m pytest <目标> [flags]
      2) pytest <目标> [flags]
    目标可以是单文件(*.py)、node id(含 ::) 或**目录**(不以 .py 结尾)。

    ⚠️ 修复记录：原判定为「非选项参数 且 (.py 结尾 或 含 ::)」，**目录目标**两者
    皆不满足 → target_idx=None → 原样保留目录 → 分批时变成
    `pytest <目录> <nodeid 切片>`，pytest 以目录为准跑全量、切片被忽略，
    于是「每批都跑全部用例」× 批数，灾难性重复（393 用例 ×197 批）。
    改为按调用形态跳过解释器与 `-m` 模块名后取第一个非选项参数，目录亦可识别。
    """
    i = 1  # cmd[0] 是解释器或 pytest 本体，跳过
    if i < len(cmd) and cmd[i] == "-m":
        i += 2  # 跳过 "-m" 及其模块名（如 pytest）
    while i < len(cmd):
        if not cmd[i].startswith("-"):
            # 第一个非选项参数即测试目标（文件 / 目录 / node id）
            return cmd[:i] + cmd[i + 1:]
        i += 1
    return list(cmd)


def _run_batched(cmd: list[str], batch: int) -> int:
    nodes = _collect_nodes(cmd)
    if not nodes:
        _log("未收集到任何用例（或 --co 不可用），退化为单批原样执行。")
        return subprocess.run(cmd).returncode

    opts = _partition_cmd(cmd)
    total = len(nodes)
    n_chunks = (total + batch - 1) // batch
    _log(f"分批模式：共 {total} 个用例，每批 {batch} 个，分 {n_chunks} 批执行。")
    for i in range(0, total, batch):
        chunk = nodes[i:i + batch]
        idx = i // batch + 1
        _log(f"── 批次 {idx}/{n_chunks}：执行 {len(chunk)} 个用例 ──")
        rc = subprocess.run(opts + chunk).returncode
        if rc != 0:
            _log(f"批次 {idx} 失败（退出码 {rc}），中止后续批次。")
            return rc
    _log("分批执行全部通过。")
    return 0


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def main(argv: list[str]) -> int:
    # 解析 --batch N（从参数中取出，剩余部分作为子命令）
    batch = 0
    rest: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--batch":
            if i + 1 >= len(argv):
                _log("--batch 需要一个数字参数")
                return 2
            batch = int(argv[i + 1])
            i += 2
            continue
        rest.append(a)
        i += 1

    if not rest:
        _log("用法：python run_limited.py [--batch N] <命令> [参数...]")
        return 2

    cmd = rest
    if FORCE_SAFE_DEL:
        os.environ["CODEBUDDY_SAFE_DELETE_SANDBOX"] = "0"

    _apply_priority_downgrade()
    _log(
        f"启动受限运行：优先级降级={CPU_PRIORITY} "
        f"{'批大小=' + str(batch) if batch else '(单批，无内存上限保护)'}"
    )

    if batch > 0:
        return _run_batched(cmd, batch)
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
