#!/usr/bin/env python3
"""OpenClaw GUI Model Configurator.

Connect over SSH to any OpenClaw server and manage its model configuration:
add / delete models, set the default model, change context window,
change model type (text / image).

Works on Windows and Linux. Dependencies: pip install paramiko
"""

from __future__ import annotations

import getpass
import json
import os
import platform
import posixpath
import shutil
import stat
import subprocess
import sys
import tkinter as tk
import webbrowser
from datetime import datetime, timezone
from tkinter import messagebox, scrolledtext, ttk

try:
    import paramiko
except ImportError:  # pragma: no cover
    paramiko = None

APP_TITLE = "OpenClaw GUI Model Configurator"
REMOTE_CONFIG = "~/.openclaw/openclaw.json"
DEFAULT_SSH_PORT = 22
PREFS_FILE = os.path.join(
    os.environ.get("APPDATA" if os.name == "nt" else os.path.expanduser("~"),
                   ".openclaw-gui-model-configurator.json")
    if os.name == "nt" else
    os.path.join(os.path.expanduser("~"), ".openclaw-gui-model-configurator.json"))

# API dialects OpenClaw understands for custom providers.
API_CHOICES = [
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
]
CONTEXT_CHOICES = [
    8192, 16384, 32768, 65536, 128000, 131072, 200000, 256000,
    262144, 512000, 1000000, 1048576, 2000000,
]
MAXTOKEN_CHOICES = [4096, 8192, 16384, 32768, 65536, 131072]


# --------------------------------------------------------------------------
# Remote operations (SSH/SFTP)
# --------------------------------------------------------------------------

class RemoteError(Exception):
    pass


class RemoteConfig:
    """Read/write openclaw.json on a remote host over SSH."""

    def __init__(self, host, port, user, password=None, key_path=None,
                 remote_config=REMOTE_CONFIG):
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.key_path = key_path or None
        self.remote_config = remote_config
        self.client = None
        self.sftp = None

    # -- connection ---------------------------------------------------------

    def connect(self):
        if paramiko is None:
            raise RemoteError("paramiko is not installed. Run: pip install paramiko")
        self.client = paramiko.SSHClient()
        self.client.load_system_host_keys()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs = dict(
            hostname=self.host,
            port=self.port,
            username=self.user,
            timeout=15,
            allow_agent=True,
            look_for_keys=True,
        )
        if self.password:
            kwargs["password"] = self.password
        if self.key_path:
            kwargs["key_filename"] = self.key_path
        try:
            self.client.connect(**kwargs)
        except Exception as exc:
            self.client = None
            raise RemoteError(f"SSH connection failed: {exc}") from exc
        self.sftp = self.client.open_sftp()

    def close(self):
        for handle in (self.sftp, self.client):
            try:
                if handle:
                    handle.close()
            except Exception:
                pass
        self.sftp = None
        self.client = None

    def run(self, command, timeout=60):
        """Run a command on the remote host; return (exit_code, stdout, stderr)."""
        if self.client is None:
            raise RemoteError("Not connected.")
        stdin, stdout, stderr = self.client.exec_command(command, timeout=timeout)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        code = stdout.channel.recv_exit_status()
        return code, out, err

    # -- config file --------------------------------------------------------

    def resolve_config_path(self):
        """Find the config file, honoring OPENCLAW_CONFIG_PATH when set."""
        code, out, _ = self.run(
            "sh -c 'p=${OPENCLAW_CONFIG_PATH:-}; if [ -n \"$p\" ]; then echo \"$p\"; "
            "else echo %s; fi'" % self.remote_config
        )
        if code != 0:
            raise RemoteError("Could not resolve remote config path.")
        path = out.strip()
        path = path.replace("~", self._home(), 1) if path.startswith("~") else path
        try:
            self.sftp.stat(path)
        except IOError:
            # Fallback: default location.
            path = self._join_home(self.remote_config)
            self.sftp.stat(path)
        return path

    def _home(self):
        code, out, _ = self.run("sh -c 'echo $HOME'")
        return out.strip() or f"/home/{self.user}"

    def _join_home(self, rel):
        rel = rel.lstrip("~/")
        return posixpath.join(self._home(), rel)

    def load(self):
        path = self.resolve_config_path()
        with self.sftp.open(path, "r") as fh:
            raw = fh.read().decode("utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RemoteError(f"{path} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise RemoteError(f"{path} does not contain a JSON object at top level.")
        return data, raw, path

    def backup(self, path, raw):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_path = f"{path}.bak-modelconfigurator-{stamp}"
        with self.sftp.open(backup_path, "w") as fh:
            fh.write(raw.encode("utf-8"))
        return backup_path

    def save(self, path, data):
        payload = json.dumps(data, indent=2) + "\n"
        # Write directly to the target file. A caller must have created a
        # backup first (see backup()). A single open(path, "w") truncates and
        # rewrites in place, which avoids the temp-file + chmod + rename dance
        # that fails on some SFTP servers / permission setups.
        with self.sftp.open(path, "w") as fh:
            fh.write(payload.encode("utf-8"))

    def restart_gateway(self):
        code, out, err = self.run("openclaw gateway restart", timeout=90)
        return code, (out + err).strip()


# --------------------------------------------------------------------------
# Pure config helpers (unit-testable, no GUI/SSH needed)
# --------------------------------------------------------------------------

def model_ref(provider, model_id):
    return f"{provider}/{model_id}"


def get_providers(cfg):
    prov = cfg.get("models", {}).get("providers")
    if not isinstance(prov, dict):
        prov = {}
    return prov


def iter_models(cfg):
    """Yield (provider_name, provider_dict, model_dict) for every configured model."""
    for pname, pval in get_providers(cfg).items():
        if not isinstance(pval, dict):
            continue
        models = pval.get("models")
        if not isinstance(models, list):
            continue
        for m in models:
            if isinstance(m, dict):
                yield pname, pval, m


def get_default_model(cfg):
    """Return the default model ref (str) or None."""
    val = cfg.get("agents", {}).get("defaults", {}).get("model")
    if isinstance(val, dict):
        val = val.get("primary")
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def set_default_model(cfg, ref):
    cfg.setdefault("agents", {}).setdefault("defaults", {})["model"] = ref


def add_model(cfg, provider, provider_cfg, model_id, display_name=None,
             api=None, context_window=32768, max_tokens=4096,
             input_types=("text",), reasoning=False):
    """Add a model entry to provider_cfg['models'] (mutates in place)."""
    models = provider_cfg.get("models")
    if not isinstance(models, list):
        models = []
        provider_cfg["models"] = models
    if any(isinstance(m, dict) and m.get("id") == model_id for m in models):
        raise ValueError(f"Model '{model_id}' already exists in provider '{provider}'.")
    entry = {
        "id": model_id,
        "name": display_name or f"{model_id} (Custom Provider)",
        "contextWindow": int(context_window),
        "maxTokens": int(max_tokens),
        "input": list(input_types),
        "reasoning": bool(reasoning),
    }
    if api:
        entry["api"] = api
    models.append(entry)
    return entry


def delete_model(cfg, provider_name, model_id):
    """Remove a model entry; returns True if it existed."""
    providers = get_providers(cfg)
    pval = providers.get(provider_name)
    if not isinstance(pval, dict):
        return False
    models = pval.get("models")
    if not isinstance(models, list):
        return False
    for i, m in enumerate(models):
        if isinstance(m, dict) and m.get("id") == model_id:
            del models[i]
            return True
    return False


def update_model(cfg, provider_name, model_id, **changes):
    """Update fields of a model entry. Supported: contextWindow, maxTokens,
    input, reasoning, name, api."""
    for pname, pval, m in iter_models(cfg):
        if pname == provider_name and m.get("id") == model_id:
            for key in ("contextWindow", "maxTokens", "name", "api", "reasoning"):
                if key in changes and changes[key] is not None:
                    m[key] = changes[key]
            if changes.get("input") is not None:
                m["input"] = list(changes["input"])
            return True
    return False


def find_model(cfg, ref):
    """Find (provider_name, model_dict) by 'provider/model_id' ref."""
    if "/" not in ref:
        return None, None
    pname, mid = ref.split("/", 1)
    for pn, pval, m in iter_models(cfg):
        if pn == pname and m.get("id") == mid:
            return pn, m
    return None, None


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("980x640")
        self.minsize(860, 560)

        self.remote = None
        self.config_path = None
        self.cfg = {}

        self.conn_var = tk.StringVar(value="")
        self.port_var = tk.StringVar(value=str(DEFAULT_SSH_PORT))
        self.rconfig_var = tk.StringVar(value=REMOTE_CONFIG)
        self.restart_var = tk.BooleanVar(value=False)
        self.user_var = tk.StringVar(value="")
        self.pass_var = tk.StringVar()
        self.key_var = tk.StringVar()

        self.provider_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Not connected")

        self._build()
        self._load_prefs()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _load_prefs(self):
        try:
            with open(PREFS_FILE, "r", encoding="utf-8") as fh:
                prefs = json.load(fh)
            self.conn_var.set(prefs.get("host", ""))
            self.port_var.set(str(prefs.get("port", DEFAULT_SSH_PORT)))
            self.user_var.set(prefs.get("user", ""))
        except Exception:
            pass

    def _save_prefs(self):
        try:
            with open(PREFS_FILE, "w", encoding="utf-8") as fh:
                json.dump({"host": self.conn_var.get().strip(),
                           "port": self.port_var.get().strip(),
                           "user": self.user_var.get().strip()}, fh)
        except Exception:
            pass

    # -- layout -------------------------------------------------------------

    def _build(self):
        style = ttk.Style(self)
        try:
            if "clam" in style.theme_names():
                style.theme_use("clam")
        except tk.TclError:
            pass

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        # Connection bar ----------------------------------------------------
        conn = ttk.Frame(self, padding=(10, 8, 10, 0))
        conn.grid(row=0, column=0, sticky="ew")
        bar = conn
        for col, (label, var, width) in enumerate((
            ("Host", self.conn_var, 16), ("Port", self.port_var, 6),
            ("User", self.user_var, 12), ("Password", self.pass_var, 16),
            ("SSH key (optional)", self.key_var, 22),
        )):
            ttk.Label(bar, text=label).grid(row=0, column=col * 2, sticky="e", padx=(6, 2))
            entry = ttk.Entry(bar, textvariable=var, width=width)
            if label == "Password":
                entry.config(show="*")
            entry.grid(row=0, column=col * 2 + 1, sticky="w")
        bar.columnconfigure(9, weight=1)
        self.btn_connect = ttk.Button(bar, text="Connect", command=self.on_connect)
        self.btn_connect.grid(row=0, column=10, padx=(10, 0))
        self.btn_disconnect = ttk.Button(bar, text="Disconnect", command=self.on_disconnect, state="disabled")
        self.btn_disconnect.grid(row=0, column=11, padx=(4, 0))

        adv = ttk.Frame(self, padding=(10, 2, 10, 4))
        adv.grid(row=1, column=0, sticky="ew")
        ttk.Label(adv, text="Remote config path:").grid(row=0, column=0, sticky="e", padx=(0, 4))
        ttk.Entry(adv, textvariable=self.rconfig_var, width=34).grid(row=0, column=1, sticky="w")
        adv.columnconfigure(2, weight=1)

        # Main area: Config / Log tabs -----------------------------------------
        self.nb = ttk.Notebook(self)
        self.nb.grid(row=2, column=0, sticky="nsew", padx=10, pady=4)
        cfg_tab = ttk.Frame(self.nb)
        log_tab = ttk.Frame(self.nb)
        self.nb.add(cfg_tab, text=" Config ")
        self.nb.add(log_tab, text=" Log ")

        self.log_text = scrolledtext.ScrolledText(log_tab, state="disabled",
                                                  wrap="word", height=12)
        self.log_text.pack(fill="both", expand=True, padx=6, pady=6)
        lbtns = ttk.Frame(log_tab)
        lbtns.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(lbtns, text="Clear log", command=self._clear_log).pack(side="right")

        # Main panes (inside Config tab)
        main = ttk.Panedwindow(cfg_tab, orient="horizontal")
        main.pack(fill="both", expand=True)

        left = ttk.Labelframe(main, text=" Models ", padding=8)
        right = ttk.Labelframe(main, text=" Details / Edit ", padding=8)
        main.add(left, weight=3)
        main.add(right, weight=2)

        # Left: provider + model table
        prow = ttk.Frame(left)
        prow.pack(fill="x", pady=(0, 6))
        ttk.Label(prow, text="Provider:").pack(side="left")
        self.provider_combo = ttk.Combobox(prow, textvariable=self.provider_var,
                                           state="readonly", width=28)
        self.provider_combo.pack(side="left", padx=6)
        self.provider_combo.bind("<<ComboboxSelected>>", lambda e: self.refresh_model_list())

        cols = ("model", "type", "context", "default")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        for cid, text, width, anchor in (
            ("model", "Model", 260, "w"),
            ("type", "Type", 120, "w"),
            ("context", "Context", 100, "e"),
            ("default", "Default", 70, "center"),
        ):
            self.tree.heading(cid, text=text)
            self.tree.column(cid, width=width, anchor=anchor)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.on_select())

        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=(6, 0))
        self.btn_add = ttk.Button(btns, text="Add model…", command=self.on_add, state="disabled")
        self.btn_add.pack(side="left")
        self.btn_del = ttk.Button(btns, text="Delete model", command=self.on_delete, state="disabled")
        self.btn_del.pack(side="left", padx=6)
        self.btn_default = ttk.Button(btns, text="Set as default", command=self.on_set_default, state="disabled")
        self.btn_default.pack(side="left", padx=6)
        self.btn_reload = ttk.Button(btns, text="Reload", command=self.on_reload, state="disabled")
        self.btn_reload.pack(side="right")

        # Right: editor
        self.ed = ttk.Frame(right)
        self.ed.pack(fill="both", expand=True)
        self.ed_id = tk.StringVar()
        self.ed_name = tk.StringVar()
        self.ed_api = tk.StringVar()
        self.ed_ctx = tk.StringVar()
        self.ed_maxtok = tk.StringVar()
        self.ed_in_text = tk.BooleanVar()
        self.ed_in_image = tk.BooleanVar()
        self.ed_reasoning = tk.BooleanVar()
        self.ed_hint = tk.StringVar(
            value="Connect to a server, then select a model to edit it.\n"
                  "Changes are written to openclaw.json (a timestamped backup is created first).")

        rows = [
            ("Model id", ttk.Entry(self.ed, textvariable=self.ed_id, width=34)),
            ("Display name", ttk.Entry(self.ed, textvariable=self.ed_name, width=34)),
            ("API", ttk.Combobox(self.ed, textvariable=self.ed_api, values=API_CHOICES, width=32)),
            ("Context window", ttk.Combobox(self.ed, textvariable=self.ed_ctx, values=CONTEXT_CHOICES, width=32)),
            ("Max output tokens", ttk.Combobox(self.ed, textvariable=self.ed_maxtok, values=MAXTOKEN_CHOICES, width=32)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(self.ed, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 8))
            widget.grid(row=i, column=1, sticky="ew", pady=4)
        self.ed.columnconfigure(1, weight=1)

        r = len(rows)
        ttk.Label(self.ed, text="Type").grid(row=r, column=0, sticky="w", pady=4, padx=(0, 8))
        tf = ttk.Frame(self.ed)
        tf.grid(row=r, column=1, sticky="w", pady=4)
        ttk.Checkbutton(tf, text="text", variable=self.ed_in_text).pack(side="left")
        ttk.Checkbutton(tf, text="image", variable=self.ed_in_image).pack(side="left", padx=(10, 0))
        ttk.Checkbutton(self.ed, text="Reasoning model", variable=self.ed_reasoning).grid(
            row=r + 1, column=1, sticky="w", pady=4)

        self.btn_apply = ttk.Button(self.ed, text="Apply changes", command=self.on_apply, state="disabled")
        self.btn_apply.grid(row=r + 2, column=0, columnspan=2, sticky="ew", pady=(12, 4))
        ttk.Label(self.ed, textvariable=self.ed_hint, foreground="#666", wraplength=300,
                  justify="left").grid(row=r + 3, column=0, columnspan=2, sticky="w")

        # Advanced row + status
        bottom = ttk.Frame(self, padding=(10, 2, 10, 8))
        bottom.grid(row=3, column=0, sticky="ew")
        ttk.Checkbutton(bottom, text="Restart OpenClaw gateway after save",
                        variable=self.restart_var).pack(side="left")
        self.btn_restart = ttk.Button(bottom, text="Restart gateway",
                                      command=self.on_restart_gateway, state="disabled")
        self.btn_restart.pack(side="right", padx=(8, 0))
        ttk.Label(bottom, textvariable=self.status_var, anchor="e").pack(side="right")

    # -- helpers -------------------------------------------------------------

    def set_connected(self, connected):
        self.btn_connect.config(state="disabled" if connected else "normal")
        self.btn_disconnect.config(state="normal" if connected else "disabled")
        for w in (self.btn_add, self.btn_del, self.btn_default, self.btn_reload,
                  self.btn_restart):
            w.config(state="normal" if connected else "disabled")
        self.btn_apply.config(state="disabled")
        self.provider_combo.config(state="readonly" if connected else "disabled")

    def log(self, msg):
        self.status_var.set(msg)
        try:
            stamp = datetime.now().strftime("%H:%M:%S")
            self.log_text.config(state="normal")
            self.log_text.insert("end", f"[{stamp}] {msg}\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")
        except Exception:
            pass
        self.update_idletasks()

    def _clear_log(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

    def current_ref(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return sel[0]  # tree item id == "provider/model_id"

    # -- connection actions ---------------------------------------------------

    def on_connect(self):
        host = self.conn_var.get().strip()
        user = self.user_var.get().strip()
        if not host or not user:
            messagebox.showerror(APP_TITLE, "Host and User are required.")
            return
        self.log(f"Connecting to {user}@{host}:{self.port_var.get()} …")
        remote = RemoteConfig(
            host=host,
            port=self.port_var.get() or DEFAULT_SSH_PORT,
            user=user,
            password=self.pass_var.get() or None,
            key_path=self.key_var.get().strip() or None,
            remote_config=self.rconfig_var.get().strip() or REMOTE_CONFIG,
        )
        try:
            remote.connect()
            self.cfg, raw, self.config_path = remote.load()
        except RemoteError as exc:
            remote.close()
            self.log("Connection failed")
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.remote = remote
        self._save_prefs()
        self.set_connected(True)
        self.refresh_providers()
        self.log(f"Connected — {self.config_path}")
        self.btn_apply.config(state="disabled")

    def on_disconnect(self):
        if self.remote:
            self.remote.close()
            self.remote = None
        self.cfg = {}
        self.provider_var.set("")
        self.provider_combo["values"] = []
        self.tree.delete(*self.tree.get_children())
        self.set_connected(False)
        self.ed_id.set(""); self.ed_name.set(""); self.ed_api.set("")
        self.ed_ctx.set(""); self.ed_maxtok.set("")
        self.ed_in_text.set(False); self.ed_in_image.set(False); self.ed_reasoning.set(False)
        self.log("Disconnected")

    def on_reload(self):
        if not self.remote:
            return
        try:
            self.cfg, _raw, self.config_path = self.remote.load()
        except RemoteError as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.refresh_providers()
        self.log("Reloaded config from server")

    # -- listing ---------------------------------------------------------------

    def refresh_providers(self):
        providers = sorted(get_providers(self.cfg).keys())
        # Providers with zero models still appear if they are dict entries.
        self.provider_combo["values"] = providers
        current = self.provider_var.get()
        if current in providers:
            self.provider_combo.set(current)
        elif providers:
            self.provider_combo.set(providers[0])
        else:
            self.provider_var.set("")
        self.refresh_model_list()

    def refresh_model_list(self):
        self.tree.delete(*self.tree.get_children())
        default = get_default_model(self.cfg)
        pname = self.provider_var.get()
        for npn, pval, m in iter_models(self.cfg):
            if pname and npn != pname:
                continue
            ref = model_ref(npn, m.get("id", ""))
            inputs = m.get("input") or []
            types = "+".join(t for t in ("text", "image") if t in inputs) or "text"
            ctx = m.get("contextWindow")
            self.tree.insert("", "end", iid=ref,
                             values=(m.get("id", ""), types,
                                     f"{ctx:,}" if isinstance(ctx, int) else "—",
                                     "★" if ref == default else ""))

    def on_select(self):
        ref = self.current_ref()
        if not ref:
            return
        pname, m = find_model(self.cfg, ref)
        if m is None:
            return
        self.ed_id.set(m.get("id", ""))
        self.ed_name.set(m.get("name", ""))
        self.ed_api.set(m.get("api", "") or "")
        self.ed_ctx.set(str(m.get("contextWindow", "")) if m.get("contextWindow") is not None else "")
        self.ed_maxtok.set(str(m.get("maxTokens", "")) if m.get("maxTokens") is not None else "")
        inputs = m.get("input") or []
        self.ed_in_text.set("text" in inputs)
        self.ed_in_image.set("image" in inputs)
        self.ed_reasoning.set(bool(m.get("reasoning")))
        self.btn_apply.config(state="normal")

    # -- CRUD actions ----------------------------------------------------------

    def on_add(self):
        pname = self.provider_var.get().strip()
        if not pname or not self.remote:
            messagebox.showerror(APP_TITLE, "Select a provider first.")
            return
        dlg = AddModelDialog(self, pname)
        if not dlg.result:
            return
        try:
            pval = get_providers(self.cfg).setdefault(pname, {})
            add_model(self.cfg, pname, pval, **dlg.result)
        except ValueError as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.save_changes(f"Added model {pname}/{dlg.result['model_id']}")
        self.refresh_providers()

    def on_delete(self):
        ref = self.current_ref()
        if not ref:
            return
        pname, mid = ref.split("/", 1)
        if not messagebox.askyesno(APP_TITLE, f"Delete model {ref}?"):
            return
        delete_model(self.cfg, pname, mid)
        self.save_changes(f"Deleted model {ref}")
        self.refresh_providers()

    def on_set_default(self):
        ref = self.current_ref()
        if not ref:
            return
        set_default_model(self.cfg, ref)
        self.save_changes(f"Default model set to {ref}")
        self.refresh_model_list()

    def on_apply(self):
        ref = self.current_ref()
        if not ref:
            return
        pname, mid = ref.split("/", 1)
        inputs = []
        if self.ed_in_text.get():
            inputs.append("text")
        if self.ed_in_image.get():
            inputs.append("image")
        if not inputs:
            messagebox.showerror(APP_TITLE, "Pick at least one type: text or image.")
            return
        try:
            ctx = int(self.ed_ctx.get())
            maxtok = int(self.ed_maxtok.get()) if self.ed_maxtok.get().strip() else None
        except ValueError:
            messagebox.showerror(APP_TITLE, "Context window and max tokens must be numbers.")
            return
        changes = dict(contextWindow=ctx, input=inputs,
                       reasoning=bool(self.ed_reasoning.get()),
                       name=self.ed_name.get().strip() or None,
                       api=self.ed_api.get().strip() or None)
        if maxtok is not None:
            changes["maxTokens"] = maxtok
        update_model(self.cfg, pname, mid, **changes)
        self.save_changes(f"Updated model {ref}")
        self.refresh_model_list()

    # -- persistence -------------------------------------------------------------

    def save_changes(self, what):
        if not self.remote:
            return
        try:
            backup = self.remote.backup(self.config_path, self._raw_snapshot())
        except Exception as exc:
            self.log("Backup failed — changes NOT saved")
            messagebox.showerror(APP_TITLE, f"Could not create backup; aborting save.\n{exc}")
            return
        try:
            self.remote.save(self.config_path, self.cfg)
        except Exception as exc:
            messagebox.showerror(
                APP_TITLE,
                f"Could not write config to {self.config_path}.\n\n"
                f"{type(exc).__name__}: {exc}")
            return
        self.log(f"Saved ({backup})")
        if self.restart_var.get():
            self._do_restart()
        messagebox.showinfo(APP_TITLE, f"{what}\nSaved to {self.config_path}\nBackup: {backup}")

    def on_restart_gateway(self):
        if not self.remote:
            return
        if messagebox.askyesno(APP_TITLE, "Restart the OpenClaw gateway now?"):
            self._do_restart()

    def _do_restart(self):
        """Run `openclaw gateway restart`; stream all output to the Log tab."""
        if not self.remote:
            return
        self.nb.select(1)  # switch to the Log tab so output is visible
        self.log("Restarting gateway…")
        try:
            code, out = self.remote.restart_gateway()
        except Exception as exc:
            self.log(f"Gateway restart FAILED: {type(exc).__name__}: {exc}")
            return
        for line in (out or "").splitlines():
            self.log(line)
        if code == 0:
            self.log("Gateway restarted successfully.")
        else:
            self.log(f"Gateway restart exited with code {code} (see lines above).")

    def _raw_snapshot(self):
        """Re-fetch the current remote file content for an accurate backup."""
        try:
            with self.remote.sftp.open(self.config_path, "r") as fh:
                return fh.read().decode("utf-8")
        except Exception:
            return json.dumps(self.cfg, indent=2)

    def _on_close(self):
        if self.remote:
            self.remote.close()
        self.destroy()


class AddModelDialog(tk.Toplevel):
    """Modal dialog to add a new model to a provider."""

    def __init__(self, parent, provider):
        super().__init__(parent)
        self.title(f"Add model — {provider}")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.result = None

        self.model_id = tk.StringVar()
        self.display_name = tk.StringVar()
        self.api = tk.StringVar(value="openai-completions")
        self.ctx = tk.StringVar(value="32768")
        self.maxtok = tk.StringVar(value="4096")
        self.in_text = tk.BooleanVar(value=True)
        self.in_image = tk.BooleanVar(value=False)
        self.reasoning = tk.BooleanVar(value=False)

        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        rows = [
            ("Model id *", ttk.Entry(body, textvariable=self.model_id, width=36)),
            ("Display name", ttk.Entry(body, textvariable=self.display_name, width=36)),
            ("API", ttk.Combobox(body, textvariable=self.api, values=API_CHOICES, width=34)),
            ("Context window", ttk.Combobox(body, textvariable=self.ctx, values=CONTEXT_CHOICES, width=34)),
            ("Max output tokens", ttk.Combobox(body, textvariable=self.maxtok, values=MAXTOKEN_CHOICES, width=34)),
        ]
        for i, (label, widget) in enumerate(rows):
            ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 8))
            widget.grid(row=i, column=1, sticky="ew", pady=4)
        r = len(rows)
        ttk.Label(body, text="Type").grid(row=r, column=0, sticky="w", pady=4, padx=(0, 8))
        tf = ttk.Frame(body)
        tf.grid(row=r, column=1, sticky="w", pady=4)
        ttk.Checkbutton(tf, text="text", variable=self.in_text).pack(side="left")
        ttk.Checkbutton(tf, text="image", variable=self.in_image).pack(side="left", padx=(10, 0))
        ttk.Checkbutton(body, text="Reasoning model", variable=self.reasoning).grid(
            row=r + 1, column=1, sticky="w", pady=4)

        btns = ttk.Frame(body)
        btns.grid(row=r + 2, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left")
        ttk.Button(btns, text="Add", command=self._ok).pack(side="left", padx=(8, 0))

        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())

    def _ok(self):
        mid = self.model_id.get().strip()
        if not mid:
            messagebox.showerror(self.title(), "Model id is required.", parent=self)
            return
        try:
            ctx = int(self.ctx.get())
            maxtok = int(self.maxtok.get())
        except ValueError:
            messagebox.showerror(self.title(), "Context window / max tokens must be numbers.", parent=self)
            return
        inputs = []
        if self.in_text.get():
            inputs.append("text")
        if self.in_image.get():
            inputs.append("image")
        if not inputs:
            messagebox.showerror(self.title(), "Pick at least one type: text or image.", parent=self)
            return
        self.result = dict(
            model_id=mid,
            display_name=self.display_name.get().strip() or None,
            api=self.api.get().strip() or None,
            context_window=ctx,
            max_tokens=maxtok,
            input_types=tuple(inputs),
            reasoning=bool(self.reasoning.get()),
        )
        self.destroy()


def main():
    if paramiko is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            APP_TITLE,
            "paramiko is required.\n\nInstall it with:\n  pip install paramiko\n"
            "(Windows: py -m pip install paramiko)")
        return 1
    app = App()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())