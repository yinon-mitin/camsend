<p align="center"><img src="docs/media/banner.ru.png" width="100%" alt="CamSend: конвертирует Mac mini, ноутбук свободен"></p>

<p align="center"><a href="README.md">English</a> · <b>Русский</b></p>

CamSend – плагин для панели [Omarchy](https://omarchy.org). Выберите видео на ноутбуке: Mac mini сконвертирует их в HEVC аппаратным кодировщиком, и результаты сами вернутся обратно.

<p align="center"><img src="docs/media/demo.ru.gif" width="460" alt="Три видео отправляются, конвертируются и возвращаются"></p>
<p align="center"><sub>Настоящая задача, ускорена в 3 раза.</sub></p>

## Что умеет

- **Файлы, папки или карта памяти камеры.** MP4, MOV, MKV, WebM, AVI, MTS и другие, из панели или из контекстного меню в Files.
- **Всё видно.** Скорость передачи в обе стороны, оставшееся время и размер каждого файла до и после.
- **Работает ночью.** Если связь пропала, mini продолжает конвертировать, а задача потом продолжится с того же места.
- **Любой объём.** Если на mini мало места, видео отправляются пачками.
- **Сохраняет куда нужно,** в том числе сразу на внешний диск.
- **Бережёт файлы.** Исходники только читаются. Результат удаляется с mini, лишь когда контрольная сумма копии на ноутбуке совпала.

## Что нужно

- Ноутбук с Omarchy
- Mac на Apple silicon, доступный по SSH, с `ffmpeg` из Homebrew
- [ForgeFF](https://github.com/yinon-mitin/ForgeFF) на этом Mac, **новее v2.6.15** ([подробнее](docs/guide.ru.md#совместимость-с-forgeff))

## Установка

На Mac:

```bash
brew install ffmpeg
git clone https://github.com/yinon-mitin/ForgeFF ~/github/ForgeFF
```

На ноутбуке назовите этот Mac `mini` в `~/.ssh/config`:

```
Host mini
    HostName 192.168.1.20
    User you
```

Затем добавьте плагин и проверьте всю настройку:

```bash
omarchy plugin add https://github.com/yinon-mitin/camsend --enable
~/.config/omarchy/plugins/yinon.camsend/camsend check
```

По желанию – пункт в контекстном меню Files (нужен `nautilus-python`):

```bash
mkdir -p ~/.local/share/nautilus-python/extensions
ln -s ~/.config/omarchy/plugins/yinon.camsend/nautilus/mac_mini_convert.py ~/.local/share/nautilus-python/extensions/
```

## Обновление

```bash
omarchy plugin update yinon.camsend
omarchy-restart-shell
```

## Удаление

```bash
omarchy plugin remove yinon.camsend
rm -f ~/.local/share/nautilus-python/extensions/mac_mini_convert.py
```

Ваши видео останутся. [Что ещё остаётся](docs/guide.ru.md#что-остаётся-после-удаления).

## Дальше

[Руководство](docs/guide.ru.md): настройки, внешние диски, качество, переезд на другой Mac · [Для разработчиков](docs/development.md) (на английском) · [Лицензия MIT](LICENSE)
