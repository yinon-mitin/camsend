# CamSend guide

**English** · [Русский](guide.ru.md) · [Back to the project](../README.md)

## Settings

They live in the widget's entry in `~/.config/omarchy/shell.json`:

```json
{ "id": "yinon.camsend", "destination": "/Volumes/Media/CamSend", "bits": 10 }
```

| Key | Default | Meaning |
|---|---|---|
| `host` | `mini` | the Mac's name in `~/.ssh/config` |
| `destination` | `/Users/Shared/CamSend` | working folder on the Mac |
| `fetchTo` | `~/Videos/CamSend` | where results go here; empty leaves them on the Mac |
| `bits` | `8` | `10` keeps 10-bit camera footage 10-bit |
| `quality` | `60` | 1 to 100, higher is larger |
| `forgeff` | `github/ForgeFF/script/forgeff` | ForgeFF's command line tool on the Mac |
| `keepConnection` | `10m` | how long an idle SSH connection stays open |
| `source` | the camera card | another folder to treat as the card |

## Quality

On 4K camera footage the default `quality` of 60 comes out like x265 at CRF 26 (preset medium), at about the same size and roughly eight times faster. The two scales are not related, so other footage may differ. Measured on an M1 Mac mini with 8-bit output, VMAF 4K model, against the 10-bit 4:2:2 originals (170 to 220 Mbit/s):

| Clip | x265 CRF 26 | CamSend, quality 60 |
|---|---|---|
| C0603, 3 s | 97.7 · 9.6 Mbit/s · 23 s | 98.4 · 9.8 Mbit/s · 3 s |
| C0617, 2 s | 95.1 · 9.0 Mbit/s · 14 s | 96.1 · 9.3 Mbit/s · 1 s |
| C0575, 2 s | 97.4 · 10.1 Mbit/s · 15 s | 97.7 · 10.2 Mbit/s · 2 s |

## External drives

Press Save to… and choose a folder on the drive. Results are written straight to it and read back from it before the Mac's copy is deleted. If the drive is missing, the job stops, finished videos wait on the Mac, and Continue picks up from there. Use exFAT, ext4 or btrfs: FAT32 cannot hold files over 4 GB.

## Overnight jobs

The SSH connection stays open for as long as a job runs. If it is lost, the Mac goes on converting what it has, and the job waits up to a day for you to press Connect. After a reboot, press Continue. On battery, closing the lid suspends the laptop; on external power it does not.

## Converting again

A file already converted with the same settings is shown as done. Convert again makes a new copy; choosing it after you deleted the result converts it anew. A video that fails keeps its copy on the Mac in `<destination>/.camsend/failed`.

## ForgeFF compatibility

CamSend uses ForgeFF's command line tool, `script/forgeff`, and its hardware presets `hevc-8bit` and `hevc-10bit`. The app does not have to be running.

| CamSend | ForgeFF |
|---|---|
| 1.2.0 and later | `main` from [`5ba6e9f`](https://github.com/yinon-mitin/ForgeFF/commit/5ba6e9f), or any release after v2.6.15 |

## When something changes

Finish or cancel the current job first, and run `camsend check` afterwards.

| Change | What to do |
|---|---|
| The Mac's address or network | `HostName` in `~/.ssh/config` |
| Another key | `IdentityFile` there, and the public key on the Mac |
| Another Mac | both of the above, ForgeFF and `ffmpeg` on it, `destination` |
| Another drive on the Mac | `destination`; copy `.camsend/ledger.tsv` over to remember what is done |
| ForgeFF moved | `forgeff` |
| A new laptop | install the plugin, copy its entry in `shell.json`, the `Host` block and the key |

## What stays after removal

- Here: `~/.local/state/camsend` (history and log)
- On the Mac: `~/.local/share/camsend` and `<destination>/.camsend`

Look for failed videos in `<destination>/.camsend/failed` before deleting that folder.
