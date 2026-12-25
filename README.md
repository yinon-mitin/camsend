<p align="center"><img src="docs/media/banner.png" width="100%" alt="CamSend: your Mac mini converts, your laptop stays free"></p>

<p align="center"><b>English</b> · <a href="README.ru.md">Русский</a></p>

CamSend is an [Omarchy](https://omarchy.org) bar plugin. Choose videos on your laptop: a Mac mini converts them to HEVC on its hardware encoder, and the results come back by themselves.

<p align="center"><img src="docs/media/demo.gif" width="460" alt="Three videos are sent, converted and brought back"></p>
<p align="center"><sub>A real job, sped up 3 times.</sub></p>

## What it does

- **Files, folders or a camera card.** MP4, MOV, MKV, WebM, AVI, MTS and more, from the bar or from the right-click menu in Files.
- **Shows everything.** Transfer speed both ways, time left, and what each file came down to.
- **Runs overnight.** If the connection drops, the mini keeps converting and the job picks up where it stopped.
- **Fits any amount.** When the mini is short of space, videos go over in batches.
- **Saves where you want,** straight onto an external drive if you like.
- **Careful with your files.** Originals are only read. A result is deleted on the mini only after its checksum matches here.

## Requirements

- A laptop with Omarchy
- A Mac with Apple silicon that you can reach over SSH, with `ffmpeg` from Homebrew
- [ForgeFF](https://github.com/yinon-mitin/ForgeFF) on that Mac, **newer than v2.6.15** ([details](docs/guide.md#forgeff-compatibility))

## Install

On the Mac:

```bash
brew install ffmpeg
git clone https://github.com/yinon-mitin/ForgeFF ~/github/ForgeFF
```

On the laptop, name the Mac `mini` in `~/.ssh/config`:

```
Host mini
    HostName 192.168.1.20
    User you
```

Then add the plugin and let it check the whole setup:

```bash
omarchy plugin add https://github.com/yinon-mitin/camsend --enable
~/.config/omarchy/plugins/yinon.camsend/camsend check
```

Optional, the right-click menu in Files (needs `nautilus-python`):

```bash
mkdir -p ~/.local/share/nautilus-python/extensions
ln -s ~/.config/omarchy/plugins/yinon.camsend/nautilus/mac_mini_convert.py ~/.local/share/nautilus-python/extensions/
```

## Update

```bash
omarchy plugin update yinon.camsend
omarchy-restart-shell
```

## Remove

```bash
omarchy plugin remove yinon.camsend
rm -f ~/.local/share/nautilus-python/extensions/mac_mini_convert.py
```

Your videos stay. [What else is left behind](docs/guide.md#what-stays-after-removal).

## More

[Guide](docs/guide.md): settings, external drives, quality, moving to another Mac · [Development](docs/development.md) · [MIT license](LICENSE)
