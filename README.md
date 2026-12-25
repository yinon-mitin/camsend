# CamSend

An [Omarchy](https://omarchy.org) bar plugin that uses a Mac mini as a conversion server: sends videos there, converts them to
8-bit HEVC with ForgeFF's `hevc-8bit` preset (hardware encoder), and brings the results back to
this laptop. Takes any videos you choose, every video in
a folder, or the clips on a mounted camera card (`PRIVATE/M4ROOT/CLIP`). MP4, MOV,
M4V, 3GP, MKV, WebM, AVI, TS/MTS/M2TS, MPG, FLV and WMV are accepted.

A file already converted with the same settings is shown as done; Convert again
makes a new copy.

Open it from the bar icon, or with `omarchy-shell yinon.camsend toggle`. In Files,
right-click videos or folders and choose Convert on Mac mini.

The originals are only read. Results arrive in `~/Videos/CamSend`. Once the
checksum of a result matches here, it is deleted on the mini (with `fetchTo` empty,
results stay there). If the mini has no room for everything, files go over in batches.
A video that fails keeps its copy in
`<destination>/.camsend/failed`.

## Requirements

- Here: Omarchy, `rsync`, `ssh`, and a name for the Mac in `~/.ssh/config`
- On the Mac (Apple silicon): Homebrew `ffmpeg` and ForgeFF

### ForgeFF compatibility

CamSend converts with the command line tool of
[ForgeFF](https://github.com/yinon-mitin/ForgeFF), `script/forgeff`. It needs the
hardware presets `hevc-8bit` and `hevc-10bit` with `--quality`, which are on ForgeFF's
`main` since commit [`5ba6e9f`](https://github.com/yinon-mitin/ForgeFF/commit/5ba6e9f)
(25 December 2026). **Release v2.6.15 and older do not have them**, so use a clone. The ForgeFF
app itself does not have to be installed or running.

| CamSend | ForgeFF |
|---|---|
| 1.2.0 and later | `main` from `5ba6e9f`, or any release after v2.6.15 |

## Install

On the Mac:

```bash
brew install ffmpeg
git clone https://github.com/yinon-mitin/ForgeFF ~/github/ForgeFF
```

Elsewhere than `~/github/ForgeFF`? Set `forgeff` (see Settings). On the laptop:

```bash
omarchy plugin add https://github.com/yinon-mitin/camsend --enable
~/.config/omarchy/plugins/yinon.camsend/camsend check
```

`check` tries everything above, the ForgeFF presets included, and names what is missing.
For the Files menu, once:

```bash
mkdir -p ~/.local/share/nautilus-python/extensions
ln -s ~/.config/omarchy/plugins/yinon.camsend/nautilus/mac_mini_convert.py \
  ~/.local/share/nautilus-python/extensions/
```

## Results on an external drive

Press Save to… and choose a folder on the drive (or set `fetchTo`). Results are
written straight to it, never through the laptop's own disk, and are read back from
the drive before the mini's copy is deleted. If the drive is missing, nothing is
written in its place: the job stops, finished videos stay on the mini, and Continue
picks up from there. Use exFAT, ext4 or btrfs; FAT32 cannot hold files over 4 GB.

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
| `destination` | `/Users/Shared/CamSend` (on the mini) |
| `fetchTo` | `~/Videos/CamSend` (here; empty leaves results on the mini) |
| `bits` | `8` (or `10`, which keeps 10-bit camera footage 10-bit) |
| `quality` | `60` (1-100, higher is larger) |
| `forgeff` | `github/ForgeFF/script/forgeff` |
| `keepConnection` | `10m` (idle SSH connection, then the key is asked again) |
| `source` | the camera card |

## When something changes

Finish or cancel the current job first; run `camsend check` afterwards.

| Change | What to do |
|---|---|
| The Mac's address or network | `HostName` under `Host mini` in `~/.ssh/config` |
| A new key | `IdentityFile` there, and the public key on the Mac |
| Another Mac | the two above, install ForgeFF and `ffmpeg` on it, set `destination` |
| Another drive or folder on the Mac | set `destination`; copy `.camsend/ledger.tsv` over to keep the memory of what is done |
| ForgeFF moved | set `forgeff` |
| A new laptop | install the plugin, copy its entry in `shell.json` and the `Host` block |

Nothing is installed on the Mac by hand: the worker script is copied there on every run.

## Files

- `camsend`: the laptop side (`camsend --help`; `camsend start FILE...` in a terminal)
- `mini/camsend-worker`: copied to the mini on every run
- `nautilus/mac_mini_convert.py`: the Files menu, linked from
  `~/.local/share/nautilus-python/extensions/`
- `tests/`: `python3 -m unittest discover -s tests`

To convert a clip again, delete its line in `<destination>/.camsend/ledger.tsv`.
Logs: `~/.local/state/camsend/camsend.log` here, `.camsend/worker.log` on the mini.

## License

MIT
