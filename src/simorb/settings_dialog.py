"""Frost Porcelain light-mode Connection Settings dialog (multi-profile, ~/.ssh/config, test connection).

Security guarantee:
- Runtime passwords and private-key passphrases are kept strictly in RuntimeCredentials (memory only)
  and are NEVER persisted to settings.json or logs.
"""

from __future__ import annotations

import copy
import threading
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from simorb.collector import test_ssh_connection
from simorb.config import (
    AppConfig,
    RuntimeCredentials,
    ServerProfile,
    list_ssh_config_hosts,
    resolve_ssh_config_host,
)

# Frost Porcelain light palette
BG_PAGE = "#F8FAFC"
BG_CARD = "#FFFFFF"
BG_SOFT_BLUE = "#EFF6FF"
BG_SOFT_GREEN = "#ECFDF5"
BG_SOFT_RED = "#FEF2F2"
BG_SOFT_AMBER = "#FFFBEB"

BORDER_SUBTLE = "#E2E8F0"
BORDER_STRONG = "#CBD5E1"
TXT_MAIN = "#0F172A"
TXT_SUB = "#475569"
TXT_MUTED = "#64748B"

ACCENT_BLUE = "#2563EB"
ACCENT_BLUE_HOVER = "#1D4ED8"
ACCENT_GREEN = "#047857"
ACCENT_RED = "#DC2626"
ACCENT_AMBER = "#B45309"

AUTH_OPTIONS = [
    ("auto", "自动（私钥 / SSH Agent）"),
    ("key", "SSH 私钥文件"),
    ("agent", "SSH Agent（免填密钥）"),
    ("password", "密码登录（仅内存）"),
]
AUTH_LABEL_TO_CODE = {lbl: code for code, lbl in AUTH_OPTIONS}
AUTH_CODE_TO_LABEL = {code: lbl for code, lbl in AUTH_OPTIONS}


@dataclass
class SettingsDialogResult:
    saved: bool
    enter_demo: bool
    config: AppConfig
    credentials: RuntimeCredentials


class SettingsDialog:
    """Frost Porcelain light-mode GUI dialog for managing SSH server profiles."""

    def __init__(
        self,
        parent: Optional[tk.Misc],
        cfg: AppConfig,
        credentials: Optional[RuntimeCredentials] = None,
        icon_path: Optional[Path] = None,
        first_run: bool = False,
    ) -> None:
        self._owns_root = parent is None
        self._first_run = first_run
        self._orig_cfg = cfg
        self._working_cfg = copy.deepcopy(cfg)
        self._creds = RuntimeCredentials()
        if credentials is not None:
            for p in self._working_cfg.profiles:
                pw, pp = credentials.get(p.credential_key())
                if pw or pp:
                    self._creds.set(p.credential_key(), pw, pp)

        if not self._working_cfg.profiles:
            draft = ServerProfile(name="我的服务器", port=22, auth_method="auto", enable_eda_plugin=True)
            self._working_cfg.profiles.append(draft)
            self._working_cfg.active_profile = draft.name

        self._selected_idx = 0
        for idx, p in enumerate(self._working_cfg.profiles):
            if p.name == self._working_cfg.active_profile:
                self._selected_idx = idx
                break

        # Keep in-memory form secrets keyed by profile index during editing
        self._draft_secrets: Dict[int, tuple[str, str]] = {}
        for idx, p in enumerate(self._working_cfg.profiles):
            self._draft_secrets[idx] = self._creds.get(p.credential_key())

        self._result = SettingsDialogResult(
            saved=False,
            enter_demo=False,
            config=self._orig_cfg,
            credentials=credentials or RuntimeCredentials(),
        )
        self._testing = False
        self._closed = False
        self._syncing_form = False

        if self._owns_root:
            self.win = tk.Tk()
        else:
            self.win = tk.Toplevel(parent)
            self.win.transient(parent)

        self.win.title("SimOrb · 连接设置")
        self.win.configure(bg=BG_PAGE)
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self._on_cancel)

        if icon_path and icon_path.is_file():
            try:
                self.win.iconbitmap(str(icon_path))
            except Exception:
                pass

        self._setup_styles()
        self._build_ui()
        self._refresh_profile_list()
        self._load_form_from_index(self._selected_idx)
        self._center_window()

        if not self._owns_root:
            try:
                self.win.grab_set()
            except Exception:
                pass
            self.win.focus_force()

    def _setup_styles(self) -> None:
        style = ttk.Style(self.win)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Porcelain.TCombobox",
            fieldbackground=BG_CARD,
            background=BG_CARD,
            foreground=TXT_MAIN,
            bordercolor=BORDER_STRONG,
            lightcolor=BORDER_STRONG,
            darkcolor=BORDER_STRONG,
            arrowcolor=TXT_SUB,
            padding=4,
        )
        style.map(
            "Porcelain.TCombobox",
            fieldbackground=[("readonly", BG_CARD)],
            foreground=[("readonly", TXT_MAIN)],
        )

    def _center_window(self) -> None:
        self.win.update_idletasks()
        w = max(720, self.win.winfo_reqwidth())
        h = max(540, self.win.winfo_reqheight())
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        x = max(20, (sw - w) // 2)
        y = max(20, (sh - h) // 2 - 20)
        self.win.geometry(f"{w}x{h}+{x}+{y}")

    def _build_ui(self) -> None:
        font_title = ("Microsoft YaHei UI", 12, "bold")
        font_sub = ("Microsoft YaHei UI", 9)
        font_lbl = ("Microsoft YaHei UI", 9)
        font_bold = ("Microsoft YaHei UI", 9, "bold")
        font_mono = ("Consolas", 9)

        # Header Banner
        header = tk.Frame(self.win, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        header.pack(fill=tk.X, padx=14, pady=(12, 8))
        h_inner = tk.Frame(header, bg=BG_CARD)
        h_inner.pack(fill=tk.X, padx=14, pady=10)

        title_text = "欢迎使用 SimOrb — 配置远端 Linux 服务器" if self._first_run else "服务器连接设置"
        subtitle_text = (
            "单条只读 SSH 长连接 · 零服务端安装 · 凭据绝不明文落盘"
            if self._first_run
            else "管理多台服务器配置、认证方式与主机指纹校验策略"
        )
        tk.Label(h_inner, text=title_text, font=font_title, bg=BG_CARD, fg=TXT_MAIN).pack(anchor="w")
        tk.Label(h_inner, text=subtitle_text, font=font_sub, bg=BG_CARD, fg=TXT_MUTED).pack(anchor="w", pady=(2, 0))

        # Main split area: Left Profile List + Right Form Card
        body = tk.Frame(self.win, bg=BG_PAGE)
        body.pack(fill=tk.BOTH, expand=True, padx=14, pady=2)

        # --- Left Sidebar: Profiles & ~/.ssh/config Import ---
        left = tk.Frame(body, bg=BG_CARD, width=205, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        left.pack_propagate(False)

        tk.Label(left, text="服务器列表 (Profiles)", font=font_bold, bg=BG_CARD, fg=TXT_SUB).pack(
            anchor="w", padx=12, pady=(10, 6)
        )

        list_wrap = tk.Frame(left, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        list_wrap.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 8))

        self._profile_listbox = tk.Listbox(
            list_wrap,
            font=font_lbl,
            bg=BG_CARD,
            fg=TXT_MAIN,
            selectbackground=BG_SOFT_BLUE,
            selectforeground=ACCENT_BLUE_HOVER,
            activestyle="none",
            bd=0,
            highlightthickness=0,
            exportselection=False,
        )
        self._profile_listbox.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self._profile_listbox.bind("<<ListboxSelect>>", self._on_select_profile)

        pbtn_row = tk.Frame(left, bg=BG_CARD)
        pbtn_row.pack(fill=tk.X, padx=10, pady=(0, 10))
        self._make_btn(pbtn_row, "+ 新建", self._on_add_profile, primary=False, width=8).pack(side=tk.LEFT)
        self._make_btn(pbtn_row, "删除", self._on_delete_profile, primary=False, width=7).pack(side=tk.RIGHT)

        tk.Frame(left, bg=BORDER_SUBTLE, height=1).pack(fill=tk.X, padx=10, pady=(2, 8))
        tk.Label(left, text="从 ~/.ssh/config 导入", font=font_bold, bg=BG_CARD, fg=TXT_SUB).pack(
            anchor="w", padx=12, pady=(0, 4)
        )

        self._ssh_hosts = list_ssh_config_hosts()
        self._var_ssh_import = tk.StringVar(value=self._ssh_hosts[0] if self._ssh_hosts else "")
        self._cb_ssh = ttk.Combobox(
            left,
            textvariable=self._var_ssh_import,
            values=self._ssh_hosts,
            state="readonly" if self._ssh_hosts else "disabled",
            style="Porcelain.TCombobox",
            font=font_sub,
        )
        self._cb_ssh.pack(fill=tk.X, padx=10, pady=(0, 6))
        import_btn = self._make_btn(left, "导入选中主机", self._on_import_ssh_host, primary=False)
        import_btn.pack(fill=tk.X, padx=10, pady=(0, 10))
        if not self._ssh_hosts:
            import_btn.configure(state=tk.DISABLED)
            tk.Label(
                left,
                text="未检测到 ~/.ssh/config",
                font=("Microsoft YaHei UI", 8),
                bg=BG_CARD,
                fg=TXT_MUTED,
            ).pack(anchor="w", padx=12, pady=(0, 8))

        # --- Right Form Card ---
        right = tk.Frame(body, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        form = tk.Frame(right, bg=BG_CARD)
        form.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)
        form.columnconfigure(1, weight=1)

        self._var_name = tk.StringVar()
        self._var_host = tk.StringVar()
        self._var_port = tk.StringVar(value="22")
        self._var_user = tk.StringVar()
        self._var_auth = tk.StringVar(value=AUTH_CODE_TO_LABEL["auto"])
        self._var_key = tk.StringVar()
        self._password = tk.StringVar()
        self._passphrase = tk.StringVar()
        self._var_known_hosts = tk.StringVar()
        self._var_strict_kh = tk.BooleanVar(value=True)
        for var in (self._var_host, self._var_port, self._var_user, self._var_auth,
                    self._var_key, self._var_known_hosts):
            var.trace_add("write", self._target_changed)
        self._var_eda = tk.BooleanVar(value=True)

        row = 0
        self._add_label(form, "配置名称", row, font_lbl)
        self._entry_name = self._add_entry(form, self._var_name, row, font_lbl)
        row += 1

        self._add_label(form, "主机地址 / 端口", row, font_lbl)
        hp_frame = tk.Frame(form, bg=BG_CARD)
        hp_frame.grid(row=row, column=1, sticky="ew", pady=4)
        hp_frame.columnconfigure(0, weight=1)
        self._entry_host = self._styled_entry(hp_frame, self._var_host, font_mono)
        self._entry_host.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        tk.Label(hp_frame, text="端口", font=font_lbl, bg=BG_CARD, fg=TXT_MUTED).grid(row=0, column=1, padx=(0, 4))
        self._entry_port = self._styled_entry(hp_frame, self._var_port, font_mono, width=7)
        self._entry_port.grid(row=0, column=2)
        row += 1

        self._add_label(form, "SSH 用户名", row, font_lbl)
        self._entry_user = self._add_entry(form, self._var_user, row, font_mono)
        row += 1

        self._add_label(form, "认证方式", row, font_lbl)
        self._cb_auth = ttk.Combobox(
            form,
            textvariable=self._var_auth,
            values=[lbl for _, lbl in AUTH_OPTIONS],
            state="readonly",
            style="Porcelain.TCombobox",
            font=font_lbl,
        )
        self._cb_auth.grid(row=row, column=1, sticky="ew", pady=4)
        self._cb_auth.bind("<<ComboboxSelected>>", self._on_auth_changed)
        row += 1

        self._add_label(form, "SSH 私钥路径", row, font_lbl)
        key_frame = tk.Frame(form, bg=BG_CARD)
        key_frame.grid(row=row, column=1, sticky="ew", pady=4)
        key_frame.columnconfigure(0, weight=1)
        self._entry_key = self._styled_entry(key_frame, self._var_key, font_mono)
        self._entry_key.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._btn_browse_key = self._make_btn(key_frame, "浏览...", self._on_browse_key, primary=False, width=7)
        self._btn_browse_key.grid(row=0, column=1)
        row += 1

        self._lbl_secret = self._add_label(form, "密钥口令（可选）", row, font_lbl)
        sec_wrap = tk.Frame(form, bg=BG_CARD)
        sec_wrap.grid(row=row, column=1, sticky="ew", pady=4)
        sec_wrap.columnconfigure(0, weight=1)
        self._entry_secret = self._styled_entry(sec_wrap, self._passphrase, font_mono, show="•")
        self._entry_secret.grid(row=0, column=0, sticky="ew")
        self._lbl_sec_hint = tk.Label(
            sec_wrap,
            text="仅驻留内存，绝不写入 settings.json 或日志",
            font=("Microsoft YaHei UI", 8),
            bg=BG_CARD,
            fg=TXT_MUTED,
        )
        self._lbl_sec_hint.grid(row=1, column=0, sticky="w", pady=(2, 0))
        row += 1

        self._add_label(form, "known_hosts", row, font_lbl)
        kh_frame = tk.Frame(form, bg=BG_CARD)
        kh_frame.grid(row=row, column=1, sticky="ew", pady=4)
        kh_frame.columnconfigure(0, weight=1)
        self._entry_kh = self._styled_entry(kh_frame, self._var_known_hosts, font_mono)
        self._entry_kh.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._make_btn(kh_frame, "浏览...", self._on_browse_kh, primary=False, width=7).grid(row=0, column=1)
        tk.Label(
            kh_frame,
            text="留空默认使用 ~/.ssh/known_hosts",
            font=("Microsoft YaHei UI", 8),
            bg=BG_CARD,
            fg=TXT_MUTED,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))
        row += 1

        # Options Checkbuttons
        opt_frame = tk.Frame(form, bg=BG_CARD)
        opt_frame.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(6, 4))

        tk.Checkbutton(
            opt_frame,
            text="严格校验主机指纹（请先核实并加入 known_hosts）",
            state=tk.DISABLED,
            variable=self._var_strict_kh,
            font=font_sub,
            bg=BG_CARD,
            fg=TXT_MAIN,
            activebackground=BG_CARD,
            activeforeground=TXT_MAIN,
            selectcolor=BG_CARD,
        ).pack(anchor="w")

        tk.Checkbutton(
            opt_frame,
            text="启用 Cadence Spectre / Maestro 仿真进度与 ETA 插件（无仿真时自动展示活跃进程）",
            variable=self._var_eda,
            font=font_sub,
            bg=BG_CARD,
            fg=TXT_MAIN,
            activebackground=BG_CARD,
            activeforeground=TXT_MAIN,
            selectcolor=BG_CARD,
        ).pack(anchor="w", pady=(3, 0))
        row += 1

        # Test Connection Box
        test_box = tk.Frame(
            form,
            bg=BG_PAGE,
            highlightbackground=BORDER_SUBTLE,
            highlightthickness=1,
        )
        test_box.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 2))
        test_inner = tk.Frame(test_box, bg=BG_PAGE)
        test_inner.pack(fill=tk.X, padx=10, pady=8)

        self._btn_test = self._make_btn(
            test_inner, "一键测试连接", self._on_test_connection, primary=False, width=13
        )
        self._btn_test.pack(side=tk.LEFT, padx=(0, 10))

        self._lbl_test_status = tk.Label(
            test_inner,
            text="点击测试只读 SSH 连通性与远端 Python 3 环境",
            font=font_sub,
            bg=BG_PAGE,
            fg=TXT_MUTED,
            anchor="w",
            justify=tk.LEFT,
            wraplength=310,
        )
        self._lbl_test_status.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # --- Footer Bar ---
        footer = tk.Frame(self.win, bg=BG_PAGE)
        footer.pack(fill=tk.X, padx=14, pady=(10, 12))

        self._make_btn(
            footer, "进入离线演示 (--demo)", self._on_enter_demo, primary=False, width=19
        ).pack(side=tk.LEFT)

        self._make_btn(footer, "保存并连接", self._on_save, primary=True, width=12).pack(side=tk.RIGHT)
        self._make_btn(footer, "取消", self._on_cancel, primary=False, width=9).pack(side=tk.RIGHT, padx=(0, 8))

    def _add_label(self, parent: tk.Misc, text: str, row: int, font) -> tk.Label:
        lbl = tk.Label(parent, text=text, font=font, bg=BG_CARD, fg=TXT_SUB, anchor="w", width=13)
        lbl.grid(row=row, column=0, sticky="w", padx=(0, 8), pady=4)
        return lbl

    def _styled_entry(self, parent: tk.Misc, var: tk.StringVar, font, width: Optional[int] = None, show: str = "") -> tk.Entry:
        kwargs = dict(
            textvariable=var,
            font=font,
            bg=BG_CARD,
            fg=TXT_MAIN,
            insertbackground=ACCENT_BLUE,
            relief=tk.SOLID,
            bd=1,
            highlightthickness=1,
            highlightcolor=ACCENT_BLUE,
            highlightbackground=BORDER_STRONG,
        )
        if width is not None:
            kwargs["width"] = width
        if show:
            kwargs["show"] = show
        return tk.Entry(parent, **kwargs)

    def _add_entry(self, parent: tk.Misc, var: tk.StringVar, row: int, font) -> tk.Entry:
        ent = self._styled_entry(parent, var, font)
        ent.grid(row=row, column=1, sticky="ew", pady=4, ipady=2)
        return ent

    def _make_btn(
        self,
        parent: tk.Misc,
        text: str,
        command,
        primary: bool = False,
        width: Optional[int] = None,
    ) -> tk.Button:
        bg = ACCENT_BLUE if primary else BG_CARD
        fg = "#FFFFFF" if primary else TXT_MAIN
        abg = ACCENT_BLUE_HOVER if primary else BG_SOFT_BLUE
        afg = "#FFFFFF" if primary else ACCENT_BLUE_HOVER
        kwargs = dict(
            text=text,
            command=command,
            font=("Microsoft YaHei UI", 9, "bold" if primary else "normal"),
            bg=bg,
            fg=fg,
            activebackground=abg,
            activeforeground=afg,
            relief=tk.SOLID,
            bd=1,
            cursor="hand2",
            padx=10,
            pady=4,
            highlightthickness=0,
        )
        if width is not None:
            kwargs["width"] = width
        return tk.Button(parent, **kwargs)

    # ---------- Profile List & Form Synchronization ----------

    def _refresh_profile_list(self) -> None:
        self._profile_listbox.delete(0, tk.END)
        for p in self._working_cfg.profiles:
            label = p.display_name()
            if p.host and p.host != label:
                label = f"{label} ({p.host})"
            self._profile_listbox.insert(tk.END, label)
        if self._working_cfg.profiles:
            idx = max(0, min(self._selected_idx, len(self._working_cfg.profiles) - 1))
            self._selected_idx = idx
            self._profile_listbox.selection_clear(0, tk.END)
            self._profile_listbox.selection_set(idx)
            self._profile_listbox.activate(idx)

    def _save_form_to_index(self, idx: int) -> None:
        if self._syncing_form or not (0 <= idx < len(self._working_cfg.profiles)):
            return
        prof = self._working_cfg.profiles[idx]
        auth_code = AUTH_LABEL_TO_CODE.get(self._var_auth.get(), "auto")
        try:
            port_val = max(1, min(65535, int(self._var_port.get().strip() or "22")))
        except ValueError:
            port_val = 22

        prof.name = self._var_name.get().strip() or self._var_host.get().strip() or "未命名服务器"
        prof.ssh_config_host = ""
        prof.host = self._var_host.get().strip()
        prof.port = port_val
        prof.username = self._var_user.get().strip()
        prof.auth_method = auth_code
        prof.key_filename = self._var_key.get().strip()
        prof.known_hosts_path = self._var_known_hosts.get().strip()
        prof.strict_host_key = bool(self._var_strict_kh.get())
        prof.enable_eda_plugin = bool(self._var_eda.get())

        if auth_code == "password":
            self._draft_secrets[idx] = (self._password.get(), "")
        elif auth_code in ("key", "auto"):
            self._draft_secrets[idx] = ("", self._passphrase.get())
        else:
            self._draft_secrets[idx] = ("", "")

    def _load_form_from_index(self, idx: int) -> None:
        if not (0 <= idx < len(self._working_cfg.profiles)):
            return
        self._syncing_form = True
        try:
            prof = self._working_cfg.profiles[idx]
            self._var_name.set(prof.name)
            self._var_host.set(prof.host)
            self._var_port.set(str(prof.port))
            self._var_user.set(prof.username)
            self._var_auth.set(AUTH_CODE_TO_LABEL.get(prof.auth_method, AUTH_CODE_TO_LABEL["auto"]))
            self._var_key.set(prof.key_filename)
            self._var_known_hosts.set(prof.known_hosts_path)
            self._var_strict_kh.set(prof.strict_host_key)
            self._var_eda.set(prof.enable_eda_plugin)

            pw, pp = self._draft_secrets.get(idx, ("", ""))
            self._password.set(pw if prof.auth_method == "password" else "")
            self._passphrase.set(pp if prof.auth_method in ("auto", "key") else "")
            self._update_auth_field_states()
            self._set_test_status("点击测试只读 SSH 连通性与远端 Python 3 环境", TXT_MUTED)
        finally:
            self._syncing_form = False

    def _update_auth_field_states(self) -> None:
        code = AUTH_LABEL_TO_CODE.get(self._var_auth.get(), "auto")
        self._entry_secret.configure(textvariable=self._password if code == "password" else self._passphrase)
        if code == "password":
            self._entry_key.configure(state=tk.DISABLED)
            self._btn_browse_key.configure(state=tk.DISABLED)
            self._entry_secret.configure(state=tk.NORMAL)
            self._lbl_secret.configure(text="登录密码")
        elif code == "agent":
            self._entry_key.configure(state=tk.DISABLED)
            self._btn_browse_key.configure(state=tk.DISABLED)
            self._entry_secret.configure(state=tk.DISABLED)
            self._lbl_secret.configure(text="口令 / 密码")
        elif code == "key":
            self._entry_key.configure(state=tk.NORMAL)
            self._btn_browse_key.configure(state=tk.NORMAL)
            self._entry_secret.configure(state=tk.NORMAL)
            self._lbl_secret.configure(text="私钥口令（可选）")
        else:
            self._entry_key.configure(state=tk.NORMAL)
            self._btn_browse_key.configure(state=tk.NORMAL)
            self._entry_secret.configure(state=tk.NORMAL)
            self._lbl_secret.configure(text="私钥口令（可选）")

    # ---------- UI Event Handlers ----------

    def _on_select_profile(self, _event=None) -> None:
        sel = self._profile_listbox.curselection()
        if not sel:
            return
        new_idx = int(sel[0])
        if new_idx == self._selected_idx:
            return
        self._save_form_to_index(self._selected_idx)
        self._selected_idx = new_idx
        self._refresh_profile_list()
        self._load_form_from_index(new_idx)

    def _on_add_profile(self) -> None:
        self._save_form_to_index(self._selected_idx)
        idx = len(self._working_cfg.profiles) + 1
        prof = ServerProfile(name=f"服务器 {idx}", port=22, auth_method="auto", enable_eda_plugin=True)
        self._working_cfg.profiles.append(prof)
        self._selected_idx = len(self._working_cfg.profiles) - 1
        self._draft_secrets[self._selected_idx] = ("", "")
        self._refresh_profile_list()
        self._load_form_from_index(self._selected_idx)
        self._entry_name.focus_set()

    def _on_delete_profile(self) -> None:
        if len(self._working_cfg.profiles) <= 1:
            messagebox.showinfo("提示", "至少保留一个服务器配置项，您可以直接编辑当前项。", parent=self.win)
            return
        del self._working_cfg.profiles[self._selected_idx]
        # Re-index secrets map
        new_secrets: Dict[int, tuple[str, str]] = {}
        for old_i, val in self._draft_secrets.items():
            if old_i < self._selected_idx:
                new_secrets[old_i] = val
            elif old_i > self._selected_idx:
                new_secrets[old_i - 1] = val
        self._draft_secrets = new_secrets
        self._selected_idx = max(0, self._selected_idx - 1)
        self._refresh_profile_list()
        self._load_form_from_index(self._selected_idx)

    def _on_import_ssh_host(self) -> None:
        alias = self._var_ssh_import.get().strip()
        if not alias:
            return
        try:
            resolved = resolve_ssh_config_host(alias)
        except ValueError:
            self._set_test_status("无法安全解析 SSH 配置", ACCENT_AMBER)
            return
        self._target_changed()
        self._var_key.set("")
        self._var_known_hosts.set("")
        self._var_user.set("")
        self._var_name.set(alias)
        self._var_host.set(str(resolved.get("host") or alias))
        self._var_port.set(str(resolved.get("port") or 22))
        if resolved.get("username"):
            self._var_user.set(str(resolved["username"]))
        if resolved.get("key_filename"):
            self._var_key.set(str(resolved["key_filename"]))
            self._var_auth.set(AUTH_CODE_TO_LABEL["key"])
        else:
            self._var_auth.set(AUTH_CODE_TO_LABEL["auto"])
        if resolved.get("known_hosts_path"):
            self._var_known_hosts.set(str(resolved["known_hosts_path"]))
        self._update_auth_field_states()
        self._save_form_to_index(self._selected_idx)
        # Import a fixed snapshot. Future SSH config edits must not retarget credentials.
        self._refresh_profile_list()
        self._set_test_status(f"已从 ~/.ssh/config 导入主机 '{alias}'，可点击测试连接", ACCENT_BLUE)

    def _target_changed(self, *_args) -> None:
        if not self._syncing_form:
            self._password.set("")
            self._passphrase.set("")
            self._draft_secrets[self._selected_idx] = ("", "")

    def _on_auth_changed(self, _event=None) -> None:
        self._update_auth_field_states()

    def _on_browse_key(self) -> None:
        ssh_dir = Path.home() / ".ssh"
        initial = str(ssh_dir) if ssh_dir.is_dir() else str(Path.home())
        chosen = filedialog.askopenfilename(
            parent=self.win,
            title="选择 SSH 私钥文件",
            initialdir=initial,
            filetypes=[("SSH 私钥", "*"), ("PEM 文件", "*.pem"), ("PPK/Key", "*.key")],
        )
        if chosen:
            self._var_key.set(chosen)

    def _on_browse_kh(self) -> None:
        ssh_dir = Path.home() / ".ssh"
        initial = str(ssh_dir) if ssh_dir.is_dir() else str(Path.home())
        chosen = filedialog.askopenfilename(
            parent=self.win,
            title="选择 known_hosts 文件",
            initialdir=initial,
        )
        if chosen:
            self._var_known_hosts.set(chosen)

    def _set_test_status(self, text: str, fg: str) -> None:
        if not self._closed:
            self._lbl_test_status.configure(text=text, fg=fg)

    def _on_test_connection(self) -> None:
        if self._testing:
            return
        self._save_form_to_index(self._selected_idx)
        prof = copy.deepcopy(self._working_cfg.profiles[self._selected_idx])
        pw, pp = self._draft_secrets.get(self._selected_idx, ("", ""))

        if not prof.host or not prof.username:
            self._set_test_status("请先填写主机地址和 SSH 用户名", ACCENT_AMBER)
            return

        self._testing = True
        self._btn_test.configure(state=tk.DISABLED, text="测试中...")
        self._set_test_status("正在建立只读 SSH 连接并检查远端 Python 3...", ACCENT_BLUE)

        def _worker() -> None:
            ok, msg = test_ssh_connection(prof, password=pw, passphrase=pp, timeout=8.0)

            def _finish() -> None:
                self._testing = False
                if self._closed:
                    return
                self._btn_test.configure(state=tk.NORMAL, text="一键测试连接")
                self._set_test_status(msg, ACCENT_GREEN if ok else ACCENT_RED)

            try:
                self.win.after(0, _finish)
            except Exception:
                pass

        threading.Thread(target=_worker, name="simorb-test-ssh", daemon=True).start()

    def _on_save(self) -> None:
        self._save_form_to_index(self._selected_idx)
        active = self._working_cfg.profiles[self._selected_idx]
        if not active.is_configured():
            messagebox.showwarning(
                "信息不完整",
                "当前选中的服务器必须填写「主机地址」与「SSH 用户名」。",
                parent=self.win,
            )
            return

        # Rebuild credentials keyed by final normalized profile names
        self._working_cfg.active_profile = active.display_name()
        self._working_cfg.normalize()

        creds = RuntimeCredentials()
        for idx, prof in enumerate(self._working_cfg.profiles):
            pw, pp = self._draft_secrets.get(idx, ("", ""))
            if pw or pp:
                creds.set(prof.credential_key(), password=pw, passphrase=pp)

        self._result = SettingsDialogResult(
            saved=True,
            enter_demo=False,
            config=self._working_cfg,
            credentials=creds,
        )
        self._close()

    def _on_enter_demo(self) -> None:
        self._result = SettingsDialogResult(
            saved=False,
            enter_demo=True,
            config=self._orig_cfg,
            credentials=self._creds,
        )
        self._close()

    def _on_cancel(self) -> None:
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._password.set("")
        self._passphrase.set("")
        self._draft_secrets.clear()
        try:
            if not self._owns_root:
                self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass

    def show(self) -> SettingsDialogResult:
        if self._owns_root:
            self.win.mainloop()
        else:
            self.win.wait_window()
        return self._result


def show_settings_dialog(
    parent: Optional[tk.Misc],
    cfg: AppConfig,
    credentials: Optional[RuntimeCredentials] = None,
    icon_path: Optional[Path] = None,
    first_run: bool = False,
) -> SettingsDialogResult:
    """Open the Frost Porcelain Connection Settings dialog and return the user's decision."""
    dlg = SettingsDialog(
        parent=parent,
        cfg=cfg,
        credentials=credentials,
        icon_path=icon_path,
        first_run=first_run,
    )
    return dlg.show()
