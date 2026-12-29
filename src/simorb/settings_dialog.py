"""Frost Porcelain light-mode Connection Settings dialog (multi-profile, ~/.ssh/config, test connection).

Security guarantee:
- Runtime passwords and private-key passphrases are kept strictly in RuntimeCredentials (memory only)
  and are NEVER persisted to settings.json or logs.
"""

from __future__ import annotations

import copy
import queue
import sys
import threading
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, Optional

from PIL import Image, ImageDraw, ImageTk

from simorb.collector import test_ssh_connection
from simorb.config import (
    AppConfig,
    RuntimeCredentials,
    ServerProfile,
    list_ssh_config_hosts,
    resolve_ssh_config_host,
)

from simorb.theme import (
    BAND,
    BLUE,
    BLUE_TEXT,
    BLUE_WASH,
    BORDER,
    GREEN,
    INK,
    LINE,
    RED,
    SLATE,
    SOFT,
    TRACK,
    WARN,
    WHITE,
    server_icon,
)

UI_FONT = "Noto Sans CJK SC" if sys.platform == "linux" else "Microsoft YaHei UI"
MONO_FONT = "DejaVu Sans Mono" if sys.platform == "linux" else "Consolas"
TEST_HINT = "检查 SSH 连接和远端 Python 环境。"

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
        self._revision = 0
        self._testing = False
        self._closed = False
        self._syncing_form = False

        if self._owns_root:
            self.win = tk.Tk()
        else:
            self.win = tk.Toplevel(parent)
            # On first launch a transient would inherit the hidden orb's withdrawn state.
            if parent.state() != "withdrawn":
                self.win.transient(parent)

        self.win.title("SimOrb · 连接设置")
        self.win.configure(bg=WHITE)
        self._scale = max(1.0, self.win.winfo_fpixels("1i") / 96.0)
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
        self.win.after_idle(self._entry_host.focus_set)

        if not self._owns_root:
            try:
                self.win.grab_set()
            except Exception:
                pass
            self.win.focus_force()

    def _px(self, size: float) -> int:
        return round(size * self._scale)

    def _font(self, size: int = 13, bold: bool = False, mono: bool = False) -> tuple:
        family = MONO_FONT if mono else UI_FONT
        return (family, -self._px(size), "bold" if bold else "normal")

    def _setup_styles(self) -> None:
        px = self._px
        style = ttk.Style(self.win)
        if style.theme_use() != "clam" and "clam" in style.theme_names():
            style.theme_use("clam")
        frame = f"Porcelain.{px(8)}.field"
        if frame not in style.element_names():
            style.element_create(
                frame,
                "image",
                self._rounded(WHITE, "#BDCCDF"),
                ("invalid", self._rounded(WHITE, RED, 2)),
                ("focus", self._rounded(WHITE, BLUE, 2)),
                ("active", self._rounded(WHITE, "#90ACD0")),
                border=px(8),
                padding=px(2),
                sticky="nswe",
            )
        for widget in ("TEntry", "TCombobox"):
            name = f"Porcelain.{widget}"
            component = widget[1:]
            children = [(component + ".textarea", {"sticky": "nswe"})]
            if widget == "TCombobox":
                children.insert(0, ("Combobox.downarrow", {"side": "right", "sticky": ""}))
            padding = (component + ".padding", {"sticky": "nswe", "children": children})
            style.layout(name, [(frame, {"sticky": "nswe", "children": [padding]})])
            style.configure(
                name,
                padding=(px(9), px(5)),
                fieldbackground=WHITE,
                background=WHITE,
                foreground=INK,
                bordercolor=BORDER,
                lightcolor=WHITE,
                darkcolor=WHITE,
                arrowcolor=SLATE,
                arrowsize=px(14),
                insertcolor=INK,
            )
            style.map(
                name,
                fieldbackground=[("disabled", BAND), ("readonly", WHITE)],
                background=[("active", WHITE), ("readonly", WHITE)],
                foreground=[("disabled", SOFT), ("readonly", INK)],
                selectbackground=[("readonly", WHITE)],
                selectforeground=[("readonly", INK)],
                bordercolor=[("readonly", WHITE)],
            )
        style.configure(
            "Porcelain.Treeview",
            background=BAND,
            fieldbackground=BAND,
            foreground=SLATE,
            font=self._font(),
            rowheight=px(39),
            borderwidth=0,
            relief="flat",
            indent=0,
        )
        style.layout("Porcelain.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.layout(
            "Porcelain.Treeview.Item",
            [
                (
                    "Treeitem.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            ("Treeitem.image", {"side": "left", "sticky": ""}),
                            ("Treeitem.text", {"side": "left", "sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
        style.map(
            "Porcelain.Treeview",
            foreground=[("selected", BLUE_TEXT)],
            background=[("selected", "focus", "#CFE2FF"), ("selected", "#DEEBFF")],
        )
        self._check_style(style)
        for name, bg, fg, edge, hover in (
            ("Primary", BLUE, WHITE, BLUE, BLUE_TEXT),
            ("Default", WHITE, SLATE, BORDER, BLUE_WASH),
            ("Soft", BLUE_WASH, BLUE_TEXT, BLUE_WASH, "#D8E8FF"),
        ):
            self._button_style(style, name, bg, fg, edge, hover)

    def _surface(self, img: Image.Image) -> ImageTk.PhotoImage:
        # Elements live for the lifetime of the Tcl interpreter, across dialog reopens.
        root = self.win._root()
        if not hasattr(root, "_simorb_surfaces"):
            root._simorb_surfaces = []
        size = (img.width // 2, img.height // 2)
        photo = ImageTk.PhotoImage(img.resize(size, Image.Resampling.LANCZOS), master=root)
        root._simorb_surfaces.append(photo)
        return photo

    def _rounded(self, fill, border, thickness=1) -> ImageTk.PhotoImage:
        size = self._px(24) * 2
        img = Image.new("RGBA", (size, size))
        ImageDraw.Draw(img).rounded_rectangle(
            (0, 0, size - 1, size - 1),
            radius=self._px(7) * 2,
            fill=fill,
            outline=border,
            width=2 * self._px(thickness),
        )
        return self._surface(img)

    def _check_style(self, style: ttk.Style) -> None:
        size = self._px(16)
        element = f"Porcelain.{size}.check"
        if element not in style.element_names():

            def indicator(checked):
                img = Image.new("RGBA", (2 * size, 2 * size))
                draw = ImageDraw.Draw(img)
                draw.rounded_rectangle(
                    (0, 0, 2 * size - 1, 2 * size - 1),
                    radius=size // 2,
                    fill=BLUE if checked else WHITE,
                    outline=BLUE if checked else SOFT,
                    width=max(2, size // 7),
                )
                if checked:
                    draw.line(
                        [(size * 0.45, size), (size * 0.85, size * 1.4), (size * 1.6, size * 0.6)],
                        WHITE,
                        width=round(size * 0.23),
                        joint="curve",
                    )
                return self._surface(img)

            style.element_create(element, "image", indicator(False), ("selected", indicator(True)))
        key = "Porcelain.TCheckbutton"
        style.layout(
            key,
            [
                (element, {"side": "left", "sticky": ""}),
                (
                    "Checkbutton.focus",
                    {"side": "left", "children": [("Checkbutton.label", {"sticky": "w"})]},
                ),
            ],
        )
        style.configure(key, font=self._font(), foreground=INK, background=WHITE, focuscolor=BLUE)
        style.map(key, background=[("active", WHITE)], foreground=[("active", BLUE_TEXT)])

    def _button_style(self, style, name, bg, fg, edge, hover) -> None:
        """Stretch a small rounded frame around a native, keyboard-operable ttk button."""
        px = self._px
        element = f"Porcelain.{name}.{px(8)}.surface"
        key = f"{name}.Porcelain.TButton"
        if element not in style.element_names():
            style.element_create(
                element,
                "image",
                self._rounded(bg, edge),
                ("disabled", self._rounded(TRACK, TRACK)),
                ("pressed", self._rounded(hover, BLUE_TEXT)),
                ("focus", self._rounded(bg, INK if name == "Primary" else BLUE, 2)),
                ("active", self._rounded(hover, BLUE if name == "Primary" else "#B8D2F9")),
                border=px(8),
                padding=0,
                sticky="nswe",
            )
        style.layout(
            key,
            [
                (
                    element,
                    {
                        "sticky": "nswe",
                        "children": [
                            (
                                "Button.padding",
                                {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]},
                            )
                        ],
                    },
                )
            ],
        )
        style.configure(
            key,
            font=self._font(13, name == "Primary"),
            anchor="center",
            foreground=fg,
            background=WHITE,
            padding=(px(14), px(7)),
            borderwidth=0,
            width=0,
        )
        style.map(
            key, foreground=[("disabled", SOFT), ("active", WHITE if name == "Primary" else BLUE_TEXT)]
        )

    def _center_window(self) -> None:
        self.win.update_idletasks()
        px = self._px
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        w = min(px(810), sw - px(24))
        h = min(self.win.winfo_reqheight(), sh - px(96))
        self.win.minsize(min(w, px(710)), min(h, px(490)))
        self.win.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - px(14))}")

    def _label(self, parent, text, *, size=13, bold=False, color=SOFT, **kwargs):
        return tk.Label(
            parent,
            text=text,
            fg=color,
            bg=parent["bg"],
            font=self._font(size, bold),
            anchor="w",
            padx=0,
            pady=0,
            **kwargs,
        )

    def _button(self, parent, text, command, kind="Default"):
        key = f"{kind}.Porcelain.TButton"
        if parent["bg"] == BAND:
            key = "Sidebar." + key
            style = ttk.Style(parent)
            style.configure(key, background=BAND)
            style.map(key, background=[("disabled", BAND), ("active", BAND)])
        return ttk.Button(
            parent,
            text=text,
            command=command,
            style=key,
            cursor="hand2",
            takefocus=True,
        )

    def _build_ui(self) -> None:
        px = self._px
        self.win.columnconfigure(0, weight=1)
        self.win.rowconfigure(2, weight=1)
        header = tk.Frame(self.win, bg=WHITE)
        header.grid(row=0, column=0, sticky="ew", padx=px(22), pady=px(16))
        size = px(41)
        self._icon = ImageTk.PhotoImage(
            server_icon(size * 2).resize((size, size), Image.Resampling.LANCZOS), master=self.win
        )
        tk.Label(header, image=self._icon, bg=WHITE, bd=0).pack(side="left", padx=(0, px(13)))
        title = tk.Frame(header, bg=WHITE)
        title.pack(side="left")
        self._label(
            title, "连接第一台服务器" if self._first_run else "连接设置", size=18, bold=True, color=INK
        ).pack(anchor="w")
        self._label(title, "通过 SSH 只读监控 Linux，无需在服务器上安装软件。", size=12).pack(
            anchor="w", pady=(px(3), 0)
        )
        self._button(header, "离线演示", self._on_enter_demo, "Soft").pack(side="right")
        tk.Frame(self.win, bg=LINE, height=1).grid(row=1, column=0, sticky="ew")

        body = tk.Frame(self.win, bg=WHITE)
        body.grid(row=2, column=0, sticky="nsew")
        self._build_sidebar(body)
        tk.Frame(body, bg=LINE, width=1).pack(side="left", fill="y")
        self._build_form(body)

        tk.Frame(self.win, bg=LINE, height=1).grid(row=3, column=0, sticky="ew")
        footer = tk.Frame(self.win, bg=WHITE)
        footer.grid(row=4, column=0, sticky="ew", padx=px(22), pady=px(14))
        footer.columnconfigure(1, weight=1)
        self._btn_test = self._button(footer, "测试连接", self._on_test_connection)
        self._btn_test.grid(row=0, column=0)
        self._lbl_test_status = self._label(
            footer, TEST_HINT, size=12, justify="left", wraplength=px(365)
        )
        self._lbl_test_status.grid(row=0, column=1, sticky="ew", padx=px(12))
        self._button(footer, "取消", self._on_cancel).grid(row=0, column=2, padx=(0, px(10)))
        self._button(footer, "保存并连接", self._on_save, "Primary").grid(row=0, column=3)
        self.win.bind("<Escape>", lambda _event: self._on_cancel())

    def _build_sidebar(self, body) -> None:
        px = self._px
        sidebar = tk.Frame(body, bg=BAND, width=px(210))
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        self._list_title = self._label(sidebar, "服务器", bold=True, color=INK)
        self._list_title.pack(anchor="w", padx=px(19), pady=(px(20), px(10)))
        listing = tk.Frame(sidebar, bg=BAND)
        listing.pack(fill="both", expand=True, padx=px(10))
        self._profiles = ttk.Treeview(
            listing,
            show="tree",
            selectmode="browse",
            height=3,
            style="Porcelain.Treeview",
            takefocus=True,
        )
        self._profiles.column("#0", width=px(120), minwidth=px(60))
        self._profiles.pack(side="left", fill="both", expand=True)
        self._profiles.bind("<<TreeviewSelect>>", self._on_select_profile)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self._profiles.yview)

        def scroll_profiles(first, last):
            scroll.set(first, last)
            if float(first) > 0 or float(last) < 1:
                scroll.pack(side="right", fill="y")
            else:
                scroll.pack_forget()

        self._profiles.configure(yscrollcommand=scroll_profiles)
        size = px(19)
        icon = Image.new("RGBA", (size + px(9), size))
        icon.alpha_composite(
            server_icon(size * 2).resize((size, size), Image.Resampling.LANCZOS), (px(9), 0)
        )
        self._profile_icon = ImageTk.PhotoImage(icon, master=self.win)
        actions = tk.Frame(sidebar, bg=BAND)
        actions.pack(fill="x", padx=px(15), pady=px(14))
        self._button(actions, "+ 新建", self._on_add_profile).pack(side="left", expand=True, fill="x")
        self._delete_btn = self._button(actions, "删除", self._on_delete_profile)
        self._delete_btn.pack(side="right", padx=(px(8), 0))
        tk.Frame(sidebar, bg=LINE, height=1).pack(fill="x", padx=px(16))

        self._ssh_hosts = list_ssh_config_hosts()
        self._var_ssh_import = tk.StringVar(self.win, self._ssh_hosts[0] if self._ssh_hosts else "")
        self._label(sidebar, "导入 SSH 配置", bold=True, color=INK).pack(
            anchor="w", padx=px(18), pady=(px(16), px(6))
        )
        if self._ssh_hosts:
            self._cb_ssh = ttk.Combobox(
                sidebar,
                textvariable=self._var_ssh_import,
                values=self._ssh_hosts,
                state="readonly",
                style="Porcelain.TCombobox",
                font=self._font(),
            )
            self._cb_ssh.pack(fill="x", padx=px(15), pady=px(5))
            self._button(sidebar, "导入所选主机", self._on_import_ssh_host, "Soft").pack(
                fill="x", padx=px(15), pady=(px(5), px(18))
            )
        else:
            self._label(sidebar, "未找到可导入的主机\n~/.ssh/config", size=12, justify="left").pack(
                anchor="w", padx=px(18), pady=(0, px(20))
            )

    def _build_form(self, body) -> None:
        px = self._px
        self._var_name, self._var_host, self._var_port, self._var_user = (
            tk.StringVar(self.win) for _ in range(4)
        )
        self._var_auth, self._var_key, self._var_known_hosts = (tk.StringVar(self.win) for _ in range(3))
        self._password = tk.StringVar(self.win)
        self._passphrase = tk.StringVar(self.win)
        self._var_eda = tk.BooleanVar(self.win, True)
        self._var_name.trace_add("write", self._rename_profile)
        for var in (
            self._var_host,
            self._var_port,
            self._var_user,
            self._var_auth,
            self._var_key,
            self._var_known_hosts,
        ):
            var.trace_add("write", self._target_changed)
            var.trace_add("write", self._reset_feedback)
        for secret in (self._password, self._passphrase):
            secret.trace_add("write", self._reset_feedback)

        container = tk.Frame(body, bg=WHITE)
        container.pack(side="left", fill="both", expand=True)
        canvas = tk.Canvas(container, bd=0, bg=WHITE, highlightthickness=0, width=1, height=1)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        page = tk.Frame(canvas, bg=WHITE)
        item = canvas.create_window(0, 0, anchor="nw", window=page)
        form = tk.Frame(page, bg=WHITE)
        form.pack(fill="x", padx=px(26), pady=px(16))
        form.columnconfigure(1, weight=1)

        def section(row, label):
            self._label(form, label, size=14, bold=True, color=INK).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(0, px(6))
            )

        def field(row, title):
            label = self._label(form, title, color=SLATE)
            label.grid(row=row, column=0, sticky="w", padx=(0, px(20)))
            line = tk.Frame(form, bg=WHITE)
            line.grid(row=row, column=1, sticky="ew", pady=px(4))
            return label, line

        def entry(line, var, mono=False, width=1, secret=False):
            box = ttk.Entry(
                line,
                textvariable=var,
                style="Porcelain.TEntry",
                font=self._font(14 if mono else 13, mono=mono),
                width=width,
                show="•" if secret else "",
                exportselection=not secret,
            )
            box.pack(side="left", fill="x", expand=width == 1)
            return box

        section(0, "基本信息")
        _, line = field(1, "配置名称")
        self._entry_name = entry(line, self._var_name)
        _, line = field(2, "主机地址")
        self._entry_host = entry(line, self._var_host, True)
        self._label(line, "端口", color=SLATE).pack(side="left", padx=(px(14), px(8)))
        self._entry_port = entry(line, self._var_port, True, 6)
        _, line = field(3, "SSH 用户名")
        self._entry_user = entry(line, self._var_user, True)

        tk.Frame(form, bg=LINE, height=1).grid(row=4, column=0, columnspan=2, sticky="ew", pady=px(13))
        section(5, "身份验证")
        _, line = field(6, "认证方式")
        self._cb_auth = ttk.Combobox(
            line,
            textvariable=self._var_auth,
            values=list(AUTH_CODE_TO_LABEL.values()),
            state="readonly",
            style="Porcelain.TCombobox",
            font=self._font(),
            width=1,
        )
        self._cb_auth.pack(fill="x")
        self._cb_auth.bind("<<ComboboxSelected>>", self._on_auth_changed)
        self._key_label, self._key_line = field(7, "私钥文件")
        self._entry_key = entry(self._key_line, self._var_key, True)
        self._button(self._key_line, "浏览…", self._on_browse_key).pack(side="left", padx=(px(8), 0))
        self._lbl_secret, self._secret_line = field(8, "私钥口令")
        self._entry_secret = entry(self._secret_line, self._passphrase, True, secret=True)
        self._credential_hint = self._label(form, "口令可留空，仅在本次运行中使用。", size=12)
        self._credential_hint.grid(row=9, column=1, sticky="w", pady=(0, px(5)))
        _, line = field(10, "主机密钥文件")
        self._entry_kh = entry(line, self._var_known_hosts, True)
        self._button(line, "浏览…", self._on_browse_kh).pack(side="left", padx=(px(8), 0))
        self._label(form, "严格校验主机密钥，留空使用 ~/.ssh/known_hosts。", size=12).grid(
            row=11, column=1, sticky="w"
        )
        tk.Frame(form, bg=LINE, height=1).grid(row=12, column=0, columnspan=2, sticky="ew", pady=px(13))
        ttk.Checkbutton(
            form,
            text="  监控 Spectre / Maestro 仿真进度和预计剩余时间",
            variable=self._var_eda,
            style="Porcelain.TCheckbutton",
            cursor="hand2",
        ).grid(row=13, column=0, columnspan=2, sticky="w")
        self._label(form, "没有仿真任务时显示活跃进程。", size=12).grid(
            row=14, column=0, columnspan=2, sticky="w", padx=px(24), pady=(px(3), 0)
        )

        # Keep the action bar reachable at small desktop sizes and high system DPI.
        page.update_idletasks()
        canvas.configure(height=page.winfo_reqheight())

        def resize(_event=None):
            height = page.winfo_reqheight()
            canvas.itemconfigure(item, width=canvas.winfo_width())
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), height))
            if height > canvas.winfo_height() + 1:
                scrollbar.pack(side="right", fill="y")
            else:
                scrollbar.pack_forget()
                canvas.yview_moveto(0)

        canvas.bind("<Configure>", resize)
        page.bind("<Configure>", resize)

        def wheel(event):
            if scrollbar.winfo_ismapped() and str(event.widget).startswith(str(page)):
                delta = getattr(event, "delta", 0)
                canvas.yview_scroll(-1 if delta > 0 or event.num == 4 else 1, "units")

        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.win.bind(seq, wheel)

        def reveal(event):
            if not scrollbar.winfo_ismapped() or not str(event.widget).startswith(str(form)):
                return
            widget = event.widget
            y = widget.winfo_rooty() - page.winfo_rooty()
            top = canvas.canvasy(0)
            bottom = y + widget.winfo_height() + px(6)
            if y < top:
                canvas.yview_moveto(max(0, y - px(6)) / page.winfo_height())
            elif bottom > top + canvas.winfo_height():
                canvas.yview_moveto((bottom - canvas.winfo_height()) / page.winfo_height())

        self.win.bind("<FocusIn>", reveal)

    def _refresh_profile_list(self) -> None:
        profiles = self._working_cfg.profiles
        self._list_title.configure(text=f"服务器  ·  {len(profiles)}")
        self._delete_btn.configure(state="normal" if len(profiles) > 1 else "disabled")
        self._profiles.delete(*self._profiles.get_children())
        for i, profile in enumerate(profiles):
            self._profiles.insert(
                "", "end", iid=str(i), text="  " + profile.display_name(), image=self._profile_icon
            )
        selected = str(self._selected_idx)
        self._profiles.selection_set(selected)
        self._profiles.focus(selected)
        self._profiles.see(selected)

    def _rename_profile(self, *_args) -> None:
        if not self._syncing_form:
            label = self._var_name.get().strip() or self._var_host.get().strip() or "未命名服务器"
            self._profiles.item(str(self._selected_idx), text="  " + label)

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
        prof.strict_host_key = True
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
            self._var_eda.set(prof.enable_eda_plugin)

            pw, pp = self._draft_secrets.get(idx, ("", ""))
            self._password.set(pw if prof.auth_method == "password" else "")
            self._passphrase.set(pp if prof.auth_method in ("auto", "key") else "")
            self._update_auth_field_states()
        finally:
            self._syncing_form = False
        self._reset_feedback()

    def _update_auth_field_states(self) -> None:
        code = AUTH_LABEL_TO_CODE.get(self._var_auth.get(), "auto")
        self._entry_secret.configure(
            textvariable=self._password if code == "password" else self._passphrase
        )
        self._lbl_secret.configure(text="登录密码" if code == "password" else "私钥口令")
        for widget in (self._key_label, self._key_line):
            if code in ("auto", "key"):
                widget.grid()
            else:
                widget.grid_remove()
        for widget in (self._lbl_secret, self._secret_line):
            if code == "agent":
                widget.grid_remove()
            else:
                widget.grid()
        if code == "agent":
            hint = "使用 SSH Agent 中已加载的密钥。"
        elif code == "password":
            hint = "密码仅在本次运行中使用，不会保存到磁盘。"
        else:
            hint = "口令可留空，仅在本次运行中使用。"
        self._credential_hint.configure(text=hint)

    def _on_select_profile(self, _event=None) -> None:
        selected = self._profiles.selection()
        if not selected or int(selected[0]) == self._selected_idx:
            return
        self._save_form_to_index(self._selected_idx)
        previous = self._working_cfg.profiles[self._selected_idx]
        self._profiles.item(str(self._selected_idx), text="  " + previous.display_name())
        self._selected_idx = int(selected[0])
        self._load_form_from_index(self._selected_idx)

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
        self._entry_name.selection_range(0, tk.END)

    def _on_delete_profile(self) -> None:
        if len(self._working_cfg.profiles) <= 1:
            messagebox.showinfo(
                "提示", "至少保留一个服务器配置项，您可以直接编辑当前项。", parent=self.win
            )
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
            self._set_test_status("无法安全解析 SSH 配置", WARN)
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
        self._set_test_status(f"已从 ~/.ssh/config 导入主机 '{alias}'，可点击测试连接", BLUE_TEXT)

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

    def _reset_feedback(self, *_args) -> None:
        if self._closed:
            return
        self._revision += 1
        if not self._syncing_form:
            for entry in (self._entry_host, self._entry_port, self._entry_user):
                entry.state(["!invalid"])
            self._set_test_status(TEST_HINT, SOFT)

    def _valid_target(self) -> bool:
        raw_port = self._var_port.get().strip()
        checks = (
            (self._entry_host, self._var_host.get().strip(), "请填写主机地址。"),
            (
                self._entry_port,
                raw_port.isdecimal() and len(raw_port) <= 5 and 1 <= int(raw_port) <= 65535,
                "端口应为 1 到 65535 之间的整数。",
            ),
            (self._entry_user, self._var_user.get().strip(), "请填写 SSH 用户名。"),
        )
        for entry, valid, message in checks:
            if not valid:
                entry.state(["invalid"])
                entry.focus_set()
                self._set_test_status(message, RED)
                return False
        return True

    def _on_test_connection(self) -> None:
        if self._testing or not self._valid_target():
            return
        self._save_form_to_index(self._selected_idx)
        prof = copy.deepcopy(self._working_cfg.profiles[self._selected_idx])
        pw, pp = self._draft_secrets.get(self._selected_idx, ("", ""))
        self._testing = True
        self._btn_test.configure(state=tk.DISABLED, text="测试中…")
        self._set_test_status("正在检查 SSH 连接和远端 Python 环境…", BLUE_TEXT)

        # Tk may be in wait_window on first launch. Only the GUI thread may touch widgets.
        result = queue.SimpleQueue()
        revision = self._revision

        def worker():
            try:
                result.put(test_ssh_connection(prof, password=pw, passphrase=pp, timeout=8.0))
            except Exception:
                result.put((False, "连接测试失败，请检查服务器设置。"))

        def finish():
            if self._closed:
                return
            try:
                ok, msg = result.get_nowait()
            except queue.Empty:
                self.win.after(80, finish)
                return
            self._testing = False
            self._btn_test.configure(state=tk.NORMAL, text="测试连接")
            if revision == self._revision:
                self._set_test_status(msg, GREEN if ok else RED)

        threading.Thread(target=worker, name="simorb-test-ssh", daemon=True).start()
        self.win.after(80, finish)

    def _on_save(self) -> None:
        if not self._valid_target():
            return
        self._save_form_to_index(self._selected_idx)
        active = self._working_cfg.profiles[self._selected_idx]
        self._working_cfg.normalize()
        self._working_cfg.active_profile = active.display_name()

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
