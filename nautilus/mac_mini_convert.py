"""Nautilus context menu: send videos and folders to CamSend.

Linked from ~/.local/share/nautilus-python/extensions/. The files go through the
bar widget, so its settings in shell.json apply here too.
"""
import json

from gi import require_version

require_version("Nautilus", "4.1")

from gi.repository import GObject, Gio, Nautilus

# The same list as in ../camsend; a test compares them.
VIDEO = (".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".webm", ".avi", ".ts", ".mts", ".m2ts",
         ".mpg", ".mpeg", ".flv", ".wmv")


class ConvertOnMacMini(GObject.GObject, Nautilus.MenuProvider):
    def get_file_items(self, *args):
        paths = []
        for file in args[-1]:
            location = file.get_location()
            path = location.get_path() if location else None
            if path and path not in paths and (file.is_directory() or path.lower().endswith(VIDEO)):
                paths.append(path)
        if not paths:
            return []
        label = "Convert on Mac mini" if len(paths) == 1 else f"Convert {len(paths)} items on Mac mini"
        item = Nautilus.MenuItem(name="CamSendNautilus::convert", label=label, icon="video-x-generic")
        item.connect("activate", self.on_activate, paths)
        return [item]

    def on_activate(self, _menu, paths):
        # An object, not a bare array: `qs ipc` takes an argument in [brackets] apart.
        Gio.Subprocess.new(["omarchy-shell", "yinon.camsend", "convert", json.dumps({"files": paths})],
                           Gio.SubprocessFlags.NONE)
