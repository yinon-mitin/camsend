# Development

[Back to the project](../README.md)

## Layout

- `BarWidget.qml`: the bar icon and popup. It only shows state; all work is in `camsend`.
- `camsend`: the laptop side (Python, standard library only). `camsend --help`; `camsend start FILE...` works from a terminal and reads the same settings.
- `mini/camsend-worker`: the Mac side (bash 3.2, BSD tools), copied over at the start of every run.
- `nautilus/mac_mini_convert.py`: the menu item in Files.
- `i18n/`: texts, the same keys in every language.
- `docs/media/banner.py`: draws the banners.

## Tests

```bash
python3 -m unittest discover -s tests
omarchy plugin validate .
```

They run the real sender and worker on this machine, with `ssh`, ForgeFF and `ffprobe` faked. No Mac needed.

After changing QML run `omarchy-restart-shell`: a hot reload can keep the old widget.

## Talking to the widget

```bash
omarchy-shell yinon.camsend toggle
omarchy-shell yinon.camsend pick
omarchy-shell yinon.camsend convert '{"files": ["/absolute/path.mp4"]}'
omarchy-shell yinon.camsend saveTo /absolute/folder
```

## State

- `$XDG_RUNTIME_DIR/camsend/`: `job.json` (what the widget shows), the run lock, the SSH socket
- `~/.local/state/camsend/`: `wanted.json` (still to be brought back), `fetched.json`, `done.json`, `camsend.log`
- `<destination>/.camsend/` on the Mac: `inbox`, `work`, `failed`, `ledger.tsv` (what is done), `worker.log`

## Keep in mind

- Never write to an original, and delete a result on the Mac only through `drop`, after the checksum matched.
- Nothing unattended may open an SSH connection of its own: the key can require a touch.
- Every change to the README or the guide goes into both languages.
