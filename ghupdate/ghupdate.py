# -*- coding: utf-8 -*-
"""
ghupdate 入口：中文菜单 + 分发。

.bat 保持纯 ASCII 只负责「切到 UTF-8 代码页 + 找到 Python + 调用本脚本」，
所有中文（含菜单）都由 Python 打印，从根上避免 cmd 代码页错位导致的乱码。
"""

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402
from core import config as cfgmod  # noqa: E402
from core import events as _events  # noqa: E402
from core import housekeep  # noqa: E402
from core import locate  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

TARGETS = {
    "maa": ("update_maa.py", "MAA"),
    "maares": ("update_maa_res.py", "MAA 资源"),
    "maaend": ("update_maaend.py", "MaaEnd"),
}

KINDS = (("maa", "MAA"), ("maaend", "MaaEnd"))

#: 用于「检查更新」：按本体 -> 资源 -> MaaEnd 的顺序干跑
CHECK_SCRIPTS = ("update_maa.py", "update_maa_res.py", "update_maaend.py")

#: 用于「更新全部」：同样顺序。资源排在体后面 —— 本体全量包含 resource\，
#: 后跑资源能拿到最新的那份。
ALL_KEYS = ("maa", "maares", "maaend")

USAGE = """
------------------------------------------------------------
 安全提醒：本项目是第三方非官方工具，与 MAA / MaaEnd 开发组没有任何
 隶属关系。默认走 GitHub 直连；如需启用第三方镜像加速，请自行判断该
 镜像站是否可信（程序本体有官方 SHA256 兜底，资源包没有）。
 详见根目录《安全提醒与免责声明.md》。

 命令行用法（也可直接在 cmd 里执行）

   update-all.bat                          打开本菜单
   update-all.bat maa      [选项]          更新 MAA 程序本体
   update-all.bat maares   [选项]          更新 MAA 资源（关卡数据 / 模板图）
   update-all.bat maaend   [选项]          更新 MaaEnd
   update-all.bat all      [选项]          本体 -> 资源 -> MaaEnd 依次更新
   update-all.bat check                    三个都干跑
   update-all.bat clean   [--dry-run]      清理旧的备份与缓存（默认保留最近 1 份）

 安装目录（手动指定，不做自动探测）：
   --install DIR      指定安装目录（含 MAA.exe / MaaEnd.exe 的文件夹）。
                      MAA 资源也用这一个目录（资源就在它下面的 resource\）。
                      校验通过后会写进 config.json，下次免输。
   --no-save          配合 --install：只本次生效，不写配置
   --inspect [DIR]    检查目录是不是安装目录，并列出子目录候选
   --forget-install [maa|maaend|all]
                      清除已保存的安装路径

 镜像与配置：
   --mirror URL       本次启用镜像，并把它加到候选前缀里（可重复传多次）
   --no-mirror        本次强制直连 GitHub，忽略配置里已开启的镜像
   --config PATH      指定配置文件（默认 ghupdate\\config.json）
   --show-config      打印当前生效配置（含每项来源）后退出

 其他常用选项：
   --check            只检查不下载（干跑）
   --with-resource    （仅 maa）本体更新完接着更新资源，一条命令跑完
   --force            （仅 maares）版本号相同也逐文件比对并补齐差异
   --prune            （仅 MAA）按新 filelist 清理废弃程序文件
   --restart          更新完成后启动程序
   -y                 不再交互确认
   --no-backup        跳过备份（不建议）
   --proxy URL        显式使用代理，如 http://127.0.0.1:7890

 清理备份与缓存（每次更新都会留一份，MaaEnd 单份约 400 MB）：
   update-all.bat clean --dry-run    只列清单，不删任何东西
   update-all.bat clean              列清单 -> 确认 -> 删除
   update-all.bat clean --keep 3     这次按「每族保留 3 份」清理
   更新成功后也会按配置自动清理（behavior.auto_clean / backup_keep / cache_keep）

 回滚：每次更新前的备份在 _backup\\<程序>-<时间戳>\\ ，
       整个目录内容复制回安装目录即可。
------------------------------------------------------------
"""


# ---------------------------------------------------------------------------
# 菜单
# ---------------------------------------------------------------------------

def short_dir(path):
    path = (path or "").rstrip("\\/")
    return os.path.basename(path) if path else "(未指定)"


def resource_version(cfg):
    """读本机 MAA 资源的版本号（只读本地文件，不联网）。"""
    try:
        import update_maa_res
        return update_maa_res.read_local_version(cfg.install_path("maa"))
    except Exception:  # noqa: BLE001
        return ""


def mirror_text(cfg):
    if not cfg.mirror_enabled:
        return "未启用（直连 GitHub）"
    items = cfg.mirror_prefixes
    if not items:
        return "(未配置，等同直连)"
    text = items[0] + (" 等 %d 个" % len(items) if len(items) > 1 else "")
    return text if len(text) <= 32 else text[:29] + "..."


def render_menu(cfg):
    return """
============================================================
   MAA / MaaEnd 更新器            镜像：%s
   非官方工具 · 与 MAA / MaaEnd 开发组没有任何隶属关系
   零系统改动：不装证书 · 不改 hosts · 不写程序配置
------------------------------------------------------------
   MAA    : %s
            资源 %s
   MaaEnd : %s
============================================================

   1. 仅检查更新（干跑，不下载任何文件）
   2. 更新 MAA 程序本体
   3. 更新 MAA 资源（关卡数据 / 模板图）
   4. 更新 MaaEnd
   5. 更新全部（本体 + 资源 + MaaEnd）
   6. 更改安装目录 / 查看配置
   7. 查看用法 / 高级选项
   8. 清理旧备份与缓存（释放磁盘）
   0. 退出
""" % (mirror_text(cfg),
       short_dir(cfg.install_path("maa")),
       resource_version(cfg) or "(未指定安装目录)",
       short_dir(cfg.install_path("maaend")))


def show_brief(cfg):
    C.log("")
    C.log("  配置文件：%s%s" % (cfg.path, "" if cfg.exists else "   （尚不存在）"))
    C.log("  镜像    ：%s" % ("未启用（直连）" if not cfg.mirror_enabled
                             else "、".join(cfg.mirror_prefixes) or "(未配置)"))
    for kind, label in KINDS:
        C.log("  %-7s ：%s" % (label, cfg.install_path(kind) or "(未指定)"))


def set_install():
    """菜单里的「更改安装目录」。逐个询问，校验通过才写入配置。"""
    cfg = cfgmod.load()
    show_brief(cfg)
    C.log("")
    C.log("  下面逐个输入安装目录：直接回车 = 保持不变，输入 q = 放弃修改。")
    C.log("  提示：可以直接把文件夹从资源管理器拖进本窗口，再按回车。")

    while True:
        C.log("")
        C.log("   1. 指定 MAA     2. 指定 MaaEnd     3. 查看完整配置     0. 返回")
        try:
            ch = input("  请选择 [0-3]: ").strip()
        except (EOFError, KeyboardInterrupt):
            C.log("")
            return
        if ch == "0":
            return
        if ch == "3":
            C.log("")
            C.log(cfgmod.format_config(cfg))
            continue
        target = {"1": ("maa", "MAA"), "2": ("maaend", "MaaEnd")}.get(ch)
        if not target:
            C.log("  无效输入。")
            continue
        kind, label = target
        C.log("  %s 当前：%s" % (label, cfg.install_path(kind) or "(未指定)"))
        try:
            got = input("  新目录 > ").strip()
        except (EOFError, KeyboardInterrupt):
            C.log("")
            return
        if got.lower() in ("q", "quit", "exit"):
            return
        if not got:
            continue
        path = locate.normalize(got)
        good, why = locate.validate(kind, path)
        if not good:
            C.log("  [x] %s -> %s" % (path or got, why))
            content = locate.describe_dir(path)
            if content:
                C.log("      该目录内容：%s" % content)
            hits = locate.probe_children(kind, path)
            for child, ver in hits:
                C.log("      子目录候选：%s  %s" % (child, ver))
            continue
        cfg.set_install_path(kind, path)
        try:
            cfg.save()
            C.ok("%s -> %s（已写入 %s）" % (label, path, cfg.path))
        except OSError as exc:
            C.warn("校验通过，但写入配置失败：%s" % exc)


def menu():
    while True:
        C.log(render_menu(cfgmod.load()))
        try:
            ch = input("请选择 [0-8]: ").strip()
        except (EOFError, KeyboardInterrupt):
            C.log("")
            return 0
        if ch == "0":
            return 0
        elif ch == "1":
            check_all()
            C.log("")
            input("按回车返回菜单…")
        elif ch == "2":
            run_targets(["maa"], [])
            C.log("")
            input("按回车返回菜单…")
        elif ch == "3":
            run_targets(["maares"], [])
            C.log("")
            input("按回车返回菜单…")
        elif ch == "4":
            run_targets(["maaend"], [])
            C.log("")
            input("按回车返回菜单…")
        elif ch == "5":
            run_targets(list(ALL_KEYS), [])
            C.log("")
            input("按回车返回菜单…")
        elif ch == "6":
            set_install()
            input("按回车返回菜单…")
        elif ch == "7":
            C.log(USAGE)
            input("按回车返回菜单…")
        elif ch == "8":
            run_clean([])
            C.log("")
            input("按回车返回菜单…")
        else:
            C.log("  无效输入，请重新选择。")


# ---------------------------------------------------------------------------
# 分发
# ---------------------------------------------------------------------------

def run_script(script, extra):
    path = os.path.join(HERE, script)
    if not os.path.isfile(path):
        C.die("找不到 %s" % path)
    cmd = [sys.executable, path] + list(extra)
    return subprocess.call(cmd)


def run_targets(keys, extra):
    rc = 0
    for i, k in enumerate(keys):
        script, label = TARGETS[k]
        if i:
            C.log("\n" + "-" * 60 + "\n")
        r = run_script(script, extra)
        if r != 0:
            rc = r
    return rc


def check_all():
    """三个都干跑（本体 -> 资源 -> MaaEnd），不下载任何东西。"""
    rc = 0
    for i, script in enumerate(CHECK_SCRIPTS):
        if i:
            C.log("\n" + "-" * 60 + "\n")
        r = run_script(script, ["--check"])
        if r:
            rc = r
    return rc


def run_clean(argv):
    """清理旧的备份与缓存。默认先列清单再确认；--dry-run 只看不动。"""
    keep = None
    dry = False
    yes = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--dry-run", "-n"):
            dry = True
        elif a in ("-y", "--yes"):
            yes = True
        elif a == "--keep":
            i += 1
            keep = argv[i] if i < len(argv) else None
        elif a.startswith("--keep="):
            keep = a.split("=", 1)[1]
        else:
            C.log("[!] 忽略未知参数：%s" % a)
        i += 1

    cfg = cfgmod.load()
    kb = keep if keep is not None else cfg.get("behavior.backup_keep", 1)
    kc = keep if keep is not None else cfg.get("behavior.cache_keep", 1)

    C.log("")
    C.log("扫描 %s …" % HERE)
    todo = housekeep.plan(HERE, keep_backup=kb, keep_cache=kc)
    for line in housekeep.describe(todo):
        C.log(line)
    if todo.empty:
        return 0
    if dry:
        C.log("")
        C.log("（--dry-run：没有删除任何东西）")
        return 0
    if not (yes or C.confirm("\n确认删除以上 %d 项？" % len(todo.items))):
        C.log("已取消，未删除任何东西。")
        return 0

    done, failed, freed = housekeep.apply(todo.items)
    C.log("")
    C.ok("已清理 %d 项，释放 %s" % (done, housekeep.human(freed)))
    if failed:
        C.warn("%d 项没删掉（可能正被占用），稍后可再试" % failed)
        return 1
    return 0


def dispatch(args):
    t = args[0].lower()
    rest = args[1:]
    if t in TARGETS:
        return run_targets([t], rest)
    if t == "all":
        return run_targets(list(ALL_KEYS), rest)
    if t == "check":
        return check_all()
    if t in ("clean", "清理"):
        return run_clean(rest)
    if t in ("help", "-h", "--help", "/?"):
        C.log(USAGE)
        return 0

    raw = args[0].strip('"')
    if os.path.isdir(raw) or os.path.isfile(raw):
        C.log("[!] 收到一个路径，但没有说明是哪个程序：%s" % raw)
        C.log("")
        C.log("    想把它指定为安装目录的话，请这样写：")
        C.log('      update-all.bat maa    --install "%s"' % raw)
        C.log('      update-all.bat maaend --install "%s"' % raw)
        C.log("")
        C.log("    也可以先打开菜单（直接双击 update-all.bat），选 6 手工指定。")
        return 2

    C.log("[x] 未知参数：%s" % t)
    C.log(USAGE)
    return 2


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if not args:
        return menu()
    rc = dispatch(args)
    # 双击运行时让窗口留到最后（管道/重定向下 input() 会立即 EOF，不影响脚本调用）
    try:
        if sys.stdin.isatty():
            input("\n按回车关闭窗口…")
    except Exception:
        pass
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        C.log("\n已中断。")
        sys.exit(130)
    except _events.UpdateError as exc:
        sys.exit(exc.code)
