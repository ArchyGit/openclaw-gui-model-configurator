#!/usr/bin/env python3
"""Headless GUI smoke test: builds the real App with a fake SSH backend
and exercises connect -> select -> edit -> save -> add -> delete -> default.

Run under Xvfb:  xvfb-run -a python3 tests/test_gui_smoke.py
"""

import io
import json
import os
import sys
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import openclaw_model_configurator as mod  # noqa: E402

CONFIG_JSON = json.dumps({
    "models": {
        "mode": "merge",
        "providers": {
            "testprov": {
                "baseUrl": "http://10.0.0.9:1234/v1",
                "api": "openai-completions",
                "models": [
                    {"id": "alpha", "name": "alpha", "input": ["text"],
                     "contextWindow": 32768, "maxTokens": 4096},
                    {"id": "beta", "name": "beta", "input": ["text", "image"],
                     "contextWindow": 200000, "maxTokens": 8192},
                ],
            },
        },
    },
    "agents": {"defaults": {"model": "testprov/alpha"}},
}, indent=2)

SAVED = {}
BACKUPS = []


class FakeSFTP:
    files = {}

    def open(self, path, mode):
        files = FakeSFTP.files
        if "r" in mode:
            if path not in files:
                raise IOError(f"no such file: {path}")
            return io.BytesIO(files[path].encode())
        buf = io.BytesIO()

        class W:
            def write(self, data):
                buf.write(data if isinstance(data, bytes) else data.encode())

            def __enter__(self):
                return self

            def __exit__(self, *a):
                files[path] = buf.getvalue().decode()
                SAVED[path] = files[path]

        return W()

    def stat(self, path):
        if path not in FakeSFTP.files:
            raise IOError(path)

        class A:
            st_mode = 0o600
        return A()

    def chmod(self, path, mode):
        pass

    def rename(self, src, dst):
        FakeSFTP.files[dst] = FakeSFTP.files.pop(src)
        SAVED[dst] = FakeSFTP.files[dst]

    def close(self):
        pass


class FakeSSH:
    def __init__(self, *args, **kwargs):
        self.commands = []
        self.commands = []

    def load_system_host_keys(self):
        pass

    def set_missing_host_key_policy(self, policy):
        pass

    def connect(self, **kwargs):
        pass

    def open_sftp(self):
        return FakeSFTP()

    def exec_command(self, command, timeout=None):
        self.commands.append(command)

        class Ch:
            def recv_exit_status(self):
                return 0

        out = io.BytesIO()
        err = io.BytesIO()
        if "echo $HOME" in command:
            out.write(b"/home/tester\n")
        elif "OPENCLAW_CONFIG_PATH" in command:
            out.write(b"/home/tester/.openclaw/openclaw.json\n")
        elif "gateway restart" in command:
            out.write(b"Gateway restarted.\n")
        out.channel = Ch()
        return io.BytesIO(), out, io.BytesIO()

    def close(self):
        pass


def main():
    FakeSFTP.files = {"/home/tester/.openclaw/openclaw.json": CONFIG_JSON}

    class FakeParamiko:
        SSHClient = FakeSSH

        class AutoAddPolicy:
            pass

    mod.paramiko = FakeParamiko
    # silence modal popups
    mod.messagebox.showinfo = lambda *a, **k: print("[info]", a[1] if len(a) > 1 else a)
    mod.messagebox.showerror = lambda *a, **k: (_ for _ in ()).throw(AssertionError(a))
    mod.messagebox.showwarning = lambda *a, **k: print("[warn]", a)
    mod.messagebox.askyesno = lambda *a, **k: True

    # no stale prefs from previous runs may exist
    try:
        os.remove(mod.PREFS_FILE)
    except OSError:
        pass
    app = mod.App()
    # fields must start empty (no hardcoded host/user)
    assert app.conn_var.get() == "", repr(app.conn_var.get())
    assert app.user_var.get() == "", repr(app.user_var.get())
    app.conn_var.set("fakehost")
    app.user_var.set("tester")

    app.on_connect()
    assert app.remote is not None, "connect failed"
    assert app.provider_var.get() == "testprov"
    items = app.tree.get_children()
    assert items == ("testprov/alpha", "testprov/beta"), items

    # select beta, change context + type, apply
    app.tree.selection_set("testprov/beta")
    app.on_select()
    assert app.ed_ctx.get() == "200000"
    assert app.ed_in_image.get() is True
    app.ed_ctx.set("512000")
    app.ed_in_image.set(False)
    app.on_apply()
    saved = json.loads(SAVED["/home/tester/.openclaw/openclaw.json"])
    beta = [m for m in saved["models"]["providers"]["testprov"]["models"] if m["id"] == "beta"][0]
    assert beta["contextWindow"] == 512000, beta
    assert beta["input"] == ["text"], beta

    # set default to alpha
    app.tree.selection_set("testprov/alpha")
    app.on_set_default()
    saved = json.loads(SAVED["/home/tester/.openclaw/openclaw.json"])
    assert saved["agents"]["defaults"]["model"] == "testprov/alpha"

    # add a model through the helper path (dialog needs real input; use direct call)
    prov = mod.get_providers(app.cfg)["testprov"]
    mod.add_model(app.cfg, "testprov", prov, "gamma", context_window=65536,
                  max_tokens=8192, input_types=("text",))
    app.save_changes("added gamma")
    app.refresh_providers()
    assert "testprov/gamma" in app.tree.get_children()

    # delete gamma
    app.tree.selection_set("testprov/gamma")
    app.on_delete()
    app.refresh_providers()
    assert "testprov/gamma" not in app.tree.get_children()

    # backups exist
    assert any(".bak-modelconfigurator-" in p for p in FakeSFTP.files), \
        list(FakeSFTP.files)

    # log tab exists and receives entries
    assert app.nb.index("current") == 0
    app.log("test log line")
    app.log_text.config(state="normal")
    assert "test log line" in app.log_text.get("1.0", "end")
    app.log_text.config(state="disabled")
    app._clear_log()
    app.log_text.config(state="normal")
    assert app.log_text.get("1.0", "end").strip() == ""
    app.log_text.config(state="disabled")

    # restart spy (used by both the manual button and the after-save restart)
    restart_cmds = []
    orig_run = app.remote.run
    def spy_run(cmd, timeout=60):
        restart_cmds.append(cmd)
        return orig_run(cmd, timeout=timeout)
    app.remote.run = spy_run

    # manual restart button is enabled while connected and works
    assert str(app.btn_restart["state"]) == "normal"
    app.on_restart_gateway()  # askyesno stubbed True
    assert any("gateway restart" in c for c in restart_cmds), restart_cmds

    # restart gateway path
    app.restart_var.set(True)
    app.tree.selection_set("testprov/beta")
    app.on_select()
    app.ed_ctx.set("262144")
    app.on_apply()
    assert any("gateway restart" in c for c in restart_cmds), restart_cmds
    app.on_disconnect()
    assert app.remote is None

    print("GUI SMOKE TEST OK")
    app.destroy()


if __name__ == "__main__":
    main()