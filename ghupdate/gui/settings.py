# -*- coding: utf-8 -*-
"""设置面板（独立 Toplevel）。

保存**复用 `core/config.py` 的原子写**，不另开一条保存路径 —— 否则界面存的
和命令行读的迟早会不一致。

四个分组对应命令行能配的全部开关：镜像 / 安装目录 / 网络 / 行为。
"""

from __future__ import annotations

import os
import queue
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_GH = os.path.dirname(_HERE)
if _GH not in sys.path:
    sys.path.insert(0, _GH)

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import config as cfgmod
from core import housekeep
from gui import theme

CHANNELS = ("stable", "beta", "alpha")


class SettingsDialog(tk.Toplevel):

    def __init__(self, master, cfg, fonts, on_saved=None):
        super().__init__(master)
        self.cfg = cfg
        self.fonts = fonts
        self.on_saved = on_saved
        self.saved = False

        self.title("设置")
        self.configure(bg=theme.BG)
        self.resizable(False, False)
        self.transient(master)

        self._make_vars()
        self._build()
        self._load()
        self._center_on_screen()
        self._start_disk_scan()

        self.grab_set()
        self.focus_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    # -- 位置 ---------------------------------------------------------------

    def _center_on_screen(self):
        """对话框按需求尺寸居中。加了「磁盘占用」后变高，靠父窗口定位容易出屏。"""
        self.update_idletasks()
        w = self.winfo_reqwidth()
        h = self.winfo_reqheight()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 30)
        self.geometry("+%d+%d" % (x, y))

    # -- 变量 ---------------------------------------------------------------

    def _make_vars(self):
        g = self.cfg.get
        b = tk.BooleanVar
        # 与 core/config.py 的 DEFAULTS 保持一致：镜像默认关闭（安全考量）
        self.var_mirror = b(value=bool(g("mirror.enabled", False)))
        self.var_fallback = b(value=bool(g("mirror.fallback_direct", True)))
        self.var_maa = tk.StringVar(value=self.cfg.install_path("maa"))
        self.var_maaend = tk.StringVar(value=self.cfg.install_path("maaend"))
        self.var_proxy = tk.StringVar(value=str(g("network.proxy") or ""))
        self.var_timeout = tk.StringVar(value=str(g("network.timeout", 30)))
        self.var_retries = tk.StringVar(value=str(g("network.retries", 3)))
        self.var_channel = tk.StringVar(value=str(g("channel", "stable") or "stable"))
        self.var_backup = b(value=bool(g("behavior.backup", True)))
        self.var_verify = b(value=bool(g("behavior.verify", True)))
        self.var_restart = b(value=bool(g("behavior.restart", False)))
        self.var_prune = b(value=bool(g("behavior.prune", False)))
        self.var_residue = b(value=bool(g("behavior.keep_residue", False)))
        self.var_probe = b(value=bool(g("locate.parent_probe", True)))
        # 新增：启动自动检查 / 自动清理 / 保留份数
        self.var_check_start = b(value=bool(g("behavior.check_on_start", True)))
        self.var_auto_clean = b(value=bool(g("behavior.auto_clean", True)))
        self.var_keep_backup = tk.StringVar(value=str(g("behavior.backup_keep", 1) or 1))
        self.var_keep_cache = tk.StringVar(value=str(g("behavior.cache_keep", 1) or 1))
        #: 磁盘统计结果与后台线程通道（界面不做 IO，见 _start_disk_scan）
        self._disk_q = None
        self._disk_summary = None

    # -- 构建 ---------------------------------------------------------------

    def _build(self):
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)

        row = 0
        row = self._group_mirror(body, row)
        row = self._group_dirs(body, row)
        row = self._group_network(body, row)
        row = self._group_behavior(body, row)
        row = self._group_disk(body, row)

        self.lbl_foot = ttk.Label(body, text="配置将写入：%s" % self.cfg.path,
                                  style="PageMuted.TLabel")
        self.lbl_foot.grid(row=row, column=0, sticky="w", pady=(10, 0))
        row += 1

        bar = ttk.Frame(body)
        bar.grid(row=row, column=0, sticky="we", pady=(8, 0))
        bar.columnconfigure(0, weight=1)
        ttk.Button(bar, text="恢复默认值", command=self._reset).grid(row=0, column=0, sticky="w")
        ttk.Button(bar, text="取消", command=self.destroy).grid(row=0, column=1, padx=(0, 6))
        ttk.Button(bar, text="保存", style="Accent.TButton",
                   command=self._save).grid(row=0, column=2)

    def _group_mirror(self, parent, row):
        box = ttk.LabelFrame(parent, text=" 镜像 ", padding=10)
        box.grid(row=row, column=0, sticky="we", pady=(0, 10))
        box.columnconfigure(0, weight=1)

        ttk.Checkbutton(box, text="启用镜像加速（默认关闭；开启后更快，但内容会经过第三方服务器）",
                        variable=self.var_mirror).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(box, text="镜像全部失败后，回退到 GitHub 直连（很慢，但能兜住）",
                        variable=self.var_fallback).grid(row=1, column=0, sticky="w", pady=(2, 4))

        ttk.Label(box,
                  text="注意：镜像站是第三方反向代理，能看到你请求的地址，也有能力替换内容。\n"
                       "程序本体有官方 SHA256 兜底、资源包没有。是否可信由你判断，详见免责声明。",
                  style="PageMuted.TLabel", justify="left").grid(
                      row=2, column=0, sticky="w", pady=(2, 8))

        ttk.Label(box, text="镜像地址（每行一个，按顺序尝试；留空等同直连）：",
                  style="PageMuted.TLabel").grid(row=3, column=0, sticky="w")
        self.txt_mirror = tk.Text(box, height=4, width=72, font=self.fonts.mono_body,
                                  bg=theme.LOG_BG, fg=theme.TEXT, relief="flat",
                                  highlightthickness=1, highlightbackground=theme.BORDER,
                                  padx=6, pady=4, wrap="none")
        self.txt_mirror.grid(row=4, column=0, sticky="we", pady=(3, 4))

        ttk.Label(box,
                  text="前缀式：https://ghfast.top/            （地址 = 前缀 + 完整 GitHub 地址）\n"
                       "模板式：https://例子.com/{url}         （{url} 会被替换成完整 GitHub 地址）",
                  style="PageMuted.TLabel", justify="left").grid(row=5, column=0, sticky="w")
        return row + 1

    def _group_dirs(self, parent, row):
        box = ttk.LabelFrame(parent, text=" 安装目录 ", padding=10)
        box.grid(row=row, column=0, sticky="we", pady=(0, 10))
        box.columnconfigure(1, weight=1)

        ttk.Label(box, text="MAA").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(box, textvariable=self.var_maa, width=62).grid(row=0, column=1, sticky="we")
        ttk.Button(box, text="浏览…", style="Tiny.TButton",
                   command=lambda: self._browse(self.var_maa)).grid(row=0, column=2, padx=(6, 0))

        ttk.Label(box, text="MaaEnd").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Entry(box, textvariable=self.var_maaend, width=62).grid(row=1, column=1, sticky="we",
                                                                    pady=(6, 0))
        ttk.Button(box, text="浏览…", style="Tiny.TButton",
                   command=lambda: self._browse(self.var_maaend)).grid(row=1, column=2,
                                                                       padx=(6, 0), pady=(6, 0))
        ttk.Label(box, text="填包含 MAA.exe / MaaEnd.exe 的那个文件夹；也可以直接填 exe 路径。",
                  style="PageMuted.TLabel").grid(row=2, column=0, columnspan=3, sticky="w",
                                                 pady=(6, 0))
        return row + 1

    def _group_network(self, parent, row):
        box = ttk.LabelFrame(parent, text=" 网络 ", padding=10)
        box.grid(row=row, column=0, sticky="we", pady=(0, 10))
        box.columnconfigure(1, weight=1)

        ttk.Label(box, text="代理").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(box, textvariable=self.var_proxy).grid(row=0, column=1, columnspan=3, sticky="we")
        ttk.Label(box, text="留空 = 直连；形如 http://127.0.0.1:7890",
                  style="PageMuted.TLabel").grid(row=1, column=1, columnspan=3, sticky="w")

        ttk.Label(box, text="超时").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Spinbox(box, from_=5, to=600, width=6, textvariable=self.var_timeout).grid(
            row=2, column=1, sticky="w", pady=(6, 0))
        ttk.Label(box, text="秒").grid(row=2, column=2, sticky="w", padx=(4, 16), pady=(6, 0))
        ttk.Label(box, text="重试").grid(row=2, column=3, sticky="e", padx=(0, 8), pady=(6, 0))
        ttk.Spinbox(box, from_=0, to=10, width=6, textvariable=self.var_retries).grid(
            row=2, column=4, sticky="w", pady=(6, 0))
        ttk.Label(box, text="次").grid(row=2, column=5, sticky="w", padx=(4, 0), pady=(6, 0))

        ttk.Label(box, text="更新通道").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=(6, 0))
        ttk.Combobox(box, values=CHANNELS, state="readonly", width=10,
                     textvariable=self.var_channel).grid(row=3, column=1, sticky="w", pady=(6, 0))
        ttk.Label(box, text="仅对 MAA 生效（stable / beta / alpha）",
                  style="PageMuted.TLabel").grid(row=3, column=2, columnspan=4, sticky="w",
                                                 padx=(8, 0), pady=(6, 0))
        return row + 1

    def _group_behavior(self, parent, row):
        box = ttk.LabelFrame(parent, text=" 行为 ", padding=10)
        box.grid(row=row, column=0, sticky="we")
        box.columnconfigure(0, weight=1)
        box.columnconfigure(1, weight=1)

        items = (
            (0, 0, "更新前自动备份（可回滚）", self.var_backup),
            (0, 1, "校验 SHA256（无官方摘要时中止）", self.var_verify),
            (1, 0, "更新完成后自动启动程序", self.var_restart),
            (1, 1, "按 filelist 清理废弃程序文件", self.var_prune),
            (2, 0, "保留 cache\\*.downloading 残骸", self.var_residue),
            (2, 1, "目录填错时，在直接子目录里找一层", self.var_probe),
            (3, 0, "启动时自动检查更新（只查不下载）", self.var_check_start),
            (3, 1, "更新成功后自动清理旧备份与缓存", self.var_auto_clean),
        )
        for r, c, text, var in items:
            ttk.Checkbutton(box, text=text, variable=var).grid(
                row=r, column=c, sticky="w", pady=(0 if r == 0 else 3, 0), padx=(0, 20))
        return row + 1

    def _group_disk(self, parent, row):
        """备份 / 缓存的占用与清理。统计走后台线程，界面线程只读队列。"""
        box = ttk.LabelFrame(parent, text=" 磁盘占用 ", padding=10)
        box.grid(row=row, column=0, sticky="we", pady=(10, 0))
        box.columnconfigure(5, weight=1)

        self.lbl_disk = ttk.Label(box, text="统计中…", style="PageMuted.TLabel")
        self.lbl_disk.grid(row=0, column=0, columnspan=6, sticky="w")

        ttk.Label(box, text="备份保留").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Spinbox(box, from_=1, to=50, width=5,
                    textvariable=self.var_keep_backup).grid(row=1, column=1, sticky="w", pady=(8, 0))
        ttk.Label(box, text="份").grid(row=1, column=2, sticky="w", padx=(4, 18), pady=(8, 0))

        ttk.Label(box, text="缓存保留").grid(row=1, column=3, sticky="w", pady=(8, 0))
        ttk.Spinbox(box, from_=1, to=50, width=5,
                    textvariable=self.var_keep_cache).grid(row=1, column=4, sticky="w", pady=(8, 0))
        ttk.Label(box, text="份").grid(row=1, column=5, sticky="w", padx=(4, 0), pady=(8, 0))

        self.btn_clean = ttk.Button(box, text="立即清理…", style="Tiny.TButton",
                                    command=self._cleanup)
        self.btn_clean.grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(box, text="每个族至少保留最新 1 份 —— 回滚要靠它，填 0 也按 1 算。",
                  style="PageMuted.TLabel").grid(row=2, column=2, columnspan=4, sticky="w",
                                                 padx=(10, 0), pady=(8, 0))
        return row + 1

    # -- 磁盘占用 -----------------------------------------------------------

    def _start_disk_scan(self):
        """后台统计两个目录的体积，主线程轮询队列刷新标签。"""
        self.lbl_disk.configure(text="统计中…")
        self.btn_clean.configure(state="disabled")
        self._disk_q = queue.Queue()
        threading.Thread(target=self._disk_worker, args=(self._disk_q,),
                         daemon=True).start()
        self.after(80, self._poll_disk)

    @staticmethod
    def _disk_worker(q):
        """工作线程 —— 只算体积，不碰任何 widget。"""
        try:
            q.put(("ok", housekeep.scan_summary(cfgmod.script_dir())))
        except Exception as exc:  # noqa: BLE001
            q.put(("err", "%s: %s" % (type(exc).__name__, exc)))

    def _poll_disk(self, attempt=0):
        if not self.winfo_exists():
            return
        try:
            status, payload = self._disk_q.get_nowait()
        except queue.Empty:
            if attempt < 400:           # 最多等约 32 秒（机械盘 + 大目录）
                self.after(80, lambda: self._poll_disk(attempt + 1))
            else:
                self.lbl_disk.configure(text="统计超时，可点「立即清理…」重试")
                self.btn_clean.configure(state="normal")
            return
        if status != "ok":
            self.lbl_disk.configure(text="统计失败：%s" % payload)
            self.btn_clean.configure(state="normal")
            return
        self._disk_summary = payload
        b_n, b_sz = payload["backup"]
        c_n, c_sz = payload["cache"]
        self.lbl_disk.configure(
            text="备份 %d 份 / %s      缓存 %d 项 / %s      合计 %s"
                 % (b_n, housekeep.human(b_sz), c_n, housekeep.human(c_sz),
                    housekeep.human(b_sz + c_sz)))
        self.btn_clean.configure(state="normal")

    def _cleanup(self):
        """列清单 -> 二次确认 -> 删除 -> 重新统计。删不掉只告警，不弹异常。"""
        here = cfgmod.script_dir()
        kb = max(1, self._int(self.var_keep_backup.get(), 1))
        kc = max(1, self._int(self.var_keep_cache.get(), 1))
        self.configure(cursor="watch")
        self.update_idletasks()
        try:
            todo = housekeep.plan(here, keep_backup=kb, keep_cache=kc)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("清理", "统计失败：\n%s" % exc, parent=self)
            return
        finally:
            self.configure(cursor="")
        if todo.empty:
            messagebox.showinfo("清理", "已经很干净了：每个族只剩最新的那一份。", parent=self)
            return

        body = "\n".join(housekeep.describe(todo, limit=12))
        if not messagebox.askyesno(
                "清理旧备份与缓存",
                "%s\n\n删除后无法还原（备份只用于回滚最近一次更新）。\n继续吗？" % body,
                parent=self):
            return

        self.configure(cursor="watch")
        self.update_idletasks()
        try:
            done, failed, freed = housekeep.apply(todo.items)
        finally:
            self.configure(cursor="")
        if failed:
            messagebox.showwarning(
                "清理", "已清理 %d 项，释放 %s。\n\n另有 %d 项没删掉（可能正被占用），稍后可再试。"
                        % (done, housekeep.human(freed), failed), parent=self)
        else:
            messagebox.showinfo(
                "清理", "已清理 %d 项，释放 %s。" % (done, housekeep.human(freed)), parent=self)
        self._start_disk_scan()

    # -- 载入 / 保存 ---------------------------------------------------------

    def _load(self):
        prefixes = self.cfg.mirror_prefixes or cfgmod.DEFAULTS["mirror"]["prefixes"]
        self.txt_mirror.delete("1.0", "end")
        self.txt_mirror.insert("1.0", "\n".join(prefixes))

    def _browse(self, var):
        cur = (var.get() or "").strip()
        if not os.path.isdir(cur):
            cur = None
        chosen = filedialog.askdirectory(parent=self, initialdir=cur,
                                         title="选择安装目录", mustexist=False)
        if chosen:
            var.set(os.path.normpath(chosen))

    @staticmethod
    def _int(text, default):
        try:
            return max(0, int(str(text).strip()))
        except (TypeError, ValueError):
            return default

    def _save(self):
        cfg = self.cfg
        src = cfgmod.SOURCE_FILE
        prefixes = [ln.strip() for ln in
                    self.txt_mirror.get("1.0", "end").splitlines() if ln.strip()]

        cfg.set("mirror.enabled", bool(self.var_mirror.get()), src)
        cfg.set("mirror.fallback_direct", bool(self.var_fallback.get()), src)
        cfg.set("mirror.prefixes", prefixes, src)
        cfg.set("install.maa.path", self.var_maa.get().strip(), src)
        cfg.set("install.maaend.path", self.var_maaend.get().strip(), src)
        cfg.set("network.proxy", self.var_proxy.get().strip(), src)
        cfg.set("network.timeout", self._int(self.var_timeout.get(), 30), src)
        cfg.set("network.retries", self._int(self.var_retries.get(), 3), src)
        cfg.set("channel", self.var_channel.get() or "stable", src)
        cfg.set("behavior.backup", bool(self.var_backup.get()), src)
        cfg.set("behavior.verify", bool(self.var_verify.get()), src)
        cfg.set("behavior.restart", bool(self.var_restart.get()), src)
        cfg.set("behavior.prune", bool(self.var_prune.get()), src)
        cfg.set("behavior.keep_residue", bool(self.var_residue.get()), src)
        cfg.set("locate.parent_probe", bool(self.var_probe.get()), src)
        cfg.set("behavior.check_on_start", bool(self.var_check_start.get()), src)
        cfg.set("behavior.auto_clean", bool(self.var_auto_clean.get()), src)
        cfg.set("behavior.backup_keep", max(1, self._int(self.var_keep_backup.get(), 1)), src)
        cfg.set("behavior.cache_keep", max(1, self._int(self.var_keep_cache.get(), 1)), src)

        try:
            cfg.save()
        except OSError as exc:
            messagebox.showerror("保存失败", "写入配置失败：\n%s" % exc, parent=self)
            return
        self.saved = True
        if self.on_saved:
            self.on_saved(cfg)
        self.destroy()

    def _reset(self):
        d = cfgmod.DEFAULTS
        self.var_mirror.set(bool(d["mirror"]["enabled"]))
        self.var_fallback.set(bool(d["mirror"]["fallback_direct"]))
        self.txt_mirror.delete("1.0", "end")
        self.txt_mirror.insert("1.0", "\n".join(d["mirror"]["prefixes"]))
        self.var_proxy.set(str(d["network"]["proxy"]))
        self.var_timeout.set(str(d["network"]["timeout"]))
        self.var_retries.set(str(d["network"]["retries"]))
        self.var_channel.set(str(d["channel"]))
        self.var_backup.set(bool(d["behavior"]["backup"]))
        self.var_verify.set(bool(d["behavior"]["verify"]))
        self.var_restart.set(bool(d["behavior"]["restart"]))
        self.var_prune.set(bool(d["behavior"]["prune"]))
        self.var_residue.set(bool(d["behavior"]["keep_residue"]))
        self.var_probe.set(bool(d["locate"]["parent_probe"]))
        self.var_check_start.set(bool(d["behavior"]["check_on_start"]))
        self.var_auto_clean.set(bool(d["behavior"]["auto_clean"]))
        self.var_keep_backup.set(str(d["behavior"]["backup_keep"]))
        self.var_keep_cache.set(str(d["behavior"]["cache_keep"]))
        # 安装目录不在默认值里（默认是空），不动它，避免误清用户填好的路径
        self.lbl_foot.configure(text="已恢复为内置默认值（安装目录保持不变，尚未保存）")
