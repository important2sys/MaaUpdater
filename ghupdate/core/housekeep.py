# -*- coding: utf-8 -*-
"""备份与缓存的保留策略（housekeeping）—— 零第三方依赖。

每次更新会在 ``_backup\\<程序>-<时间戳>\\`` 留一份改动前的文件，在
``_cache\\`` 留一份下载的整包。两者都只增不减：MaaEnd 一次备份就有
400 MB 上下，跑十几次就是几个 GB。

本模块负责「按族保留最近 N 份，其余删掉」。它是纯逻辑，不打印、不弹窗，
CLI（ghupdate.py clean）与 GUI（设置面板）共用同一份判断，避免两边口径
不一致。

**四条硬约束**（改动本文件时不要破坏）：

1. 只操作 ``<here>/_backup`` 与 ``<here>/_cache`` 的**直接子项**，
   绝不递归到别处；传进来的根目录不存在就直接返回空结果。
2. 符号链接 / junction 一律跳过（``is_symlink``），不跟随、不删除。
3. 每个「族」至少保留 1 份 —— 回滚依赖最新那一份，即使调用方传 0 也不清空。
4. 单个条目删除失败只记录，不中断其余条目；调用方拿 ``failed`` 决定是否告警。
"""

from __future__ import annotations

import os
import re
import shutil

BACKUP_DIR = "_backup"
CACHE_DIR = "_cache"

#: 备份目录名形如 ``MaaEnd-20261128-131051``
_BACKUP_STAMP_RE = re.compile(r"^(?P<name>.+?)-(?P<stamp>\d{8}-\d{6})$")

#: 备份族。注意顺序：MaaResource / MaaEnd 要排在 MAA 前面，否则
#: "MaaResource-..." 会被 "MAA-" 之外的前缀误判（大小写不敏感比较）。
_BACKUP_FAMILIES = ("MaaResource", "MaaEnd", "MAA")

#: 缓存族。缓存文件名带版本号、不带时间戳，只能按 mtime 排序。
_CACHE_FAMILIES = ("MaaResource", "MAAComponent", "MaaEnd")

OTHER = "其他"


class Entry:
    """一条可清理的记录：一份备份目录，或一个下载缓存文件。"""

    __slots__ = ("kind", "family", "name", "path", "root", "size", "order", "partial")

    def __init__(self, kind, family, name, path, root, size, order, partial=False):
        self.kind = kind          # "backup" / "cache"
        self.family = family
        self.name = name
        self.path = path
        self.root = root
        self.size = size
        self.order = order        # 排序用：备份是时间戳串，缓存是 mtime
        self.partial = partial    # .part 这类没下完的残包

    def __repr__(self):
        return "<%s %s/%s %s>" % (self.kind, self.family, self.name, human(self.size))


class Plan:
    """一次清理的结论：删哪些、留哪些、能省多少。"""

    __slots__ = ("items", "kept", "freed", "total")

    def __init__(self):
        self.items = []      # 待删除
        self.kept = []       # 保留（含因「至少留一份」而保下来的）
        self.freed = 0       # 预计释放字节
        self.total = 0       # 清理前总占用

    @property
    def empty(self):
        return not self.items

    def by_kind(self, kind):
        return [e for e in self.items if e.kind == kind]


# ---------------------------------------------------------------------------
# 体积 / 时间
# ---------------------------------------------------------------------------

def human(n):
    """字节数转可读文本（与 core.events.human 同口径，此处独立以免循环导入）。"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return str(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (int(n), unit)) if unit == "B" else ("%.2f %s" % (n, unit))
        n /= 1024.0


def path_size(path):
    """文件返回自身大小；目录递归累加（不跟随符号链接）。"""
    try:
        if os.path.islink(path):
            return 0
        if os.path.isfile(path):
            return os.path.getsize(path)
        total = 0
        for base, _dirs, files in os.walk(path):
            for name in files:
                full = os.path.join(base, name)
                try:
                    if not os.path.islink(full):
                        total += os.path.getsize(full)
                except OSError:
                    pass
        return total
    except OSError:
        return 0


# ---------------------------------------------------------------------------
# 归族
# ---------------------------------------------------------------------------

def backup_family(name):
    low = name.lower()
    for fam in _BACKUP_FAMILIES:
        if low.startswith(fam.lower() + "-"):
            return fam
    return OTHER


def cache_family(name):
    low = name.lower()
    if low.startswith("maaresource"):
        return "MaaResource"
    if low.startswith("maacomponent"):
        return "MAAComponent"
    if low.startswith("maaend"):
        return "MaaEnd"
    for fam in _CACHE_FAMILIES:      # 兜底：未来新增的命名
        if low.startswith(fam.lower()):
            return fam
    return OTHER


def _is_partial(name):
    low = name.lower()
    return low.endswith(".part") or ".downloading" in low


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------

def _list_dir(root):
    """root 下的直接子项（跳过链接）。root 不存在时返回 []。"""
    if not os.path.isdir(root) or os.path.islink(root):
        return []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    out = []
    for ent in entries:
        try:
            if ent.is_symlink():
                continue
        except OSError:
            continue
        out.append(ent)
    return out


def scan(here):
    """扫描两个根目录，返回 [Entry]。只读，不改任何东西。"""
    found = []

    broot = os.path.join(here, BACKUP_DIR)
    for ent in _list_dir(broot):
        if not ent.is_dir(follow_symlinks=False):
            continue          # _backup 下只认目录，散落文件不管
        stamp = ""
        m = _BACKUP_STAMP_RE.match(ent.name)
        if m:
            stamp = m.group("stamp")
        try:
            mtime = ent.stat(follow_symlinks=False).st_mtime
        except OSError:
            mtime = 0
        found.append(Entry("backup", backup_family(ent.name), ent.name, ent.path,
                           broot, path_size(ent.path),
                           order=(stamp or "", mtime), partial=False))

    croot = os.path.join(here, CACHE_DIR)
    for ent in _list_dir(croot):
        if ent.is_dir(follow_symlinks=False):
            continue          # _cache 下只认文件
        try:
            mtime = ent.stat(follow_symlinks=False).st_mtime
        except OSError:
            mtime = 0
        found.append(Entry("cache", cache_family(ent.name), ent.name, ent.path,
                           croot, path_size(ent.path),
                           order=("", mtime), partial=_is_partial(ent.name)))

    return found


def scan_summary(here):
    """给界面用的概览：{'backup': (份数, 字节), 'cache': (项数, 字节)}。"""
    out = {"backup": (0, 0), "cache": (0, 0)}
    for ent in scan(here):
        n, size = out[ent.kind]
        out[ent.kind] = (n + 1, size + ent.size)
    return out


# ---------------------------------------------------------------------------
# 制定计划
# ---------------------------------------------------------------------------

def _keep_count(value):
    """保留份数下限 1 —— 回滚要靠最新那份，0 / 负数一律按 1 处理。"""
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return 1


def plan(here, keep_backup=1, keep_cache=1):
    """按族保留最近 N 份，其余进待删清单。纯计算，不落盘。

    族内排序：备份按目录名里的时间戳（YYYYMMDD-HHMMSS 可直接字符串比较），
    缓存按文件 mtime。同族内最新的那份无论如何都保留。
    """
    keep = {"backup": _keep_count(keep_backup), "cache": _keep_count(keep_cache)}
    groups = {}
    for ent in scan(here):
        groups.setdefault((ent.kind, ent.family), []).append(ent)

    result = Plan()
    for (kind, _family), items in groups.items():
        # 时间新的在前：order 是 (时间戳串, mtime)，倒序即「最近优先」
        items.sort(key=lambda e: (e.order, e.name), reverse=True)
        limit = keep[kind]
        for idx, ent in enumerate(items):
            result.total += ent.size
            if idx < limit:
                result.kept.append(ent)
            else:
                result.items.append(ent)
                result.freed += ent.size

    result.items.sort(key=lambda e: (e.kind, e.family, e.name))
    result.kept.sort(key=lambda e: (e.kind, e.family, e.name))
    return result


def describe(no_plan, limit=20):
    """把计划渲染成文本行（CLI 打印 / GUI 清单共用）。"""
    lines = []
    if no_plan.total:
        lines.append("当前占用：%s（%d 份备份 / %d 个缓存）"
                     % (human(no_plan.total),
                        len([e for e in no_plan.kept + no_plan.items if e.kind == "backup"]),
                        len([e for e in no_plan.kept + no_plan.items if e.kind == "cache"])))
    if no_plan.empty:
        lines.append("没有可清理的项 —— 每个族里已经只剩最新的那一份。")
        return lines
    lines.append("将删除 %d 项，释放 %s：" % (len(no_plan.items), human(no_plan.freed)))
    for ent in no_plan.items[:limit]:
        tag = "缓存" if ent.kind == "cache" else "备份"
        extra = "（未下完）" if ent.partial else ""
        lines.append("  - [%s] %-34s %10s%s" % (tag, ent.name, human(ent.size), extra))
    if len(no_plan.items) > limit:
        lines.append("  … 另有 %d 项" % (len(no_plan.items) - limit))
    lines.append("保留：")
    for ent in no_plan.kept:
        tag = "缓存" if ent.kind == "cache" else "备份"
        lines.append("  + [%s] %-34s %10s" % (tag, ent.name, human(ent.size)))
    return lines


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------

def _inside(path, root):
    """确认真实路径仍在 root 之内（防拼接错误删到别处）。"""
    try:
        real = os.path.realpath(path)
        base = os.path.realpath(root)
    except OSError:
        return False
    return real == base or real.startswith(base + os.sep)


def apply(items):
    """执行删除。返回 (成功数, 失败数, 实际释放字节)。

    目录用 rmtree、文件用 remove；任何一项失败都只记数，不抛异常 ——
    清理是收尾动作，绝不能把一次成功的更新变成失败。
    """
    done = failed = freed = 0
    for ent in items:
        if os.path.islink(ent.path) or not _inside(ent.path, ent.root):
            failed += 1
            continue
        try:
            if os.path.isdir(ent.path):
                shutil.rmtree(ent.path)
            elif os.path.exists(ent.path):
                os.remove(ent.path)
            else:
                continue
            done += 1
            freed += ent.size
        except OSError:
            failed += 1
    return done, failed, freed
