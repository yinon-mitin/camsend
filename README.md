# CamSend

Uses the Mac mini as a conversion server: sends videos there, converts them to
8-bit HEVC with ForgeFF's `hevc-8bit` preset (hardware encoder), and brings the results back to
this laptop. Takes any videos you choose, every video in
a folder, or the clips on a mounted camera card (`PRIVATE/M4ROOT/CLIP`). MP4, MOV,
M4V, 3GP, MKV, WebM, AVI, TS/MTS/M2TS, MPG, FLV and WMV are accepted.

A file already converted with the same settings is shown as done; Convert again
makes a new copy.

Open it from the bar icon, or from the Omarchy menu under Trigger. In Files, right-click
videos or folders and choose Convert on Mac mini.

The originals are only read. Results arrive in `~/Videos/CamSend`. Once the
checksum of a result matches here, it is deleted on the mini (with `fetchTo` empty,
results stay there). If the mini has no room for everything, files go over in batches.
A video that fails keeps its copy in
`<destination>/.camsend/failed`.

## Overnight

The SSH connection stays open for as long as a job runs; `keepConnection` only
counts idle time after it. If the link is lost, the mini goes on converting what it
has received, and the job waits up to a day. Reopening needs the key: press
Connect. A job cut short by a reboot is finished with Continue, card or no card.
On battery, closing the lid suspends the laptop; on external power it does not.

## Settings (the widget's entry in `shell.json`)

| Key | Default |
|---|---|
| `host` | `mini` (SSH host) |
| `destination` | `/Volumes/MEDIA_4TB/CamSend` (on the mini) |
| `fetchTo` | `~/Videos/CamSend` (here) |
| `bits` | `8` (or `10`, which keeps 10-bit camera footage 10-bit) |
| `quality` | `60` (1-100, higher is larger) |
| `forgeff` | `github/ForgeFF/script/forgeff` |
| `keepConnection` | `10m` (idle SSH connection, then the key is asked again) |
| `source` | the camera card |

## Files

- `camsend`: the laptop side (`camsend --help`; `camsend start FILE...` in a terminal)
- `mini/camsend-worker`: copied to the mini on every run
- `nautilus/mac_mini_convert.py`: the Files menu, linked from
  `~/.local/share/nautilus-python/extensions/`
- `tests/`: `python3 -m unittest discover -s tests`

To convert a clip again, delete its line in `<destination>/.camsend/ledger.tsv`.
Logs: `~/.local/state/camsend/camsend.log` here, `.camsend/worker.log` on the mini.
