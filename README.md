# Steam SD Reader for Omarchy

An [Omarchy 4 (Quattro)](https://omarchy.org/manual/shell-plugins/) shell plugin that automatically recognizes SD cards and SD card readers containing Steam games, maintains a searchable multi-card catalog (inspired by [SteamDeck_SD_Card_Scanner](https://github.com/greengeckoz/SteamDeck_SD_Card_Scanner)), launches games directly through Steam, and optionally links cards into Steam's `libraryfolders.vdf`.

<p align="center">
  <img src="preview.png" width="440" alt="Steam SD Reader for Omarchy panel showing mounted and offline SD cards, card controls, search, and Steam game rows" />
</p>

## Features

- **Zero-polling live detection:** Uses Linux kernel `POLLPRI` events on `/proc/self/mountinfo` combined with `udevadm monitor` — instant detection on insert/mount/unmount with zero idle battery drain.
- **Steam Deck & desktop layouts:** Recognizes both Steam Deck native SD cards (`<mount>/steamapps/`) and desktop Steam libraries (`<mount>/SteamLibrary/steamapps/` or `<mount>/Steam/steamapps/`).
- **Built-in SD slots & USB readers:** Detects both `mmcblk*` internal card readers and USB-attached SD card readers / removable drives.
- **Exact game metadata:** Parses Valve `appmanifest_*.acf` files for real titles, Steam AppIDs, and on-disk sizes, with automatic fallback to `steamapps/common/*` folders. Hides Proton / Steam Linux Runtime entries by default.
- **Persistent multi-card catalog:** Tracks every SD card by filesystem UUID in `~/.local/state/omarchy/steam-sd-reader/catalog.json` so you can search across **mounted and offline** cards to see which SD card holds a game. Automatically imports an existing `~/.config/sdscannersave.json` from `SteamDeck_SD_Card_Scanner` on first run if present.
- **Steam `libraryfolders.vdf` integration:** One-click **Link to Steam** / **Unlink Steam** from the panel (or opt-in `autoLinkSteam`), with a safety backup (`.omarchy-steam-sd-reader.bak`), atomic writes, and protection preventing modification of your primary (`"0"`) Steam library.
- **Quick actions:** Launch mounted games (`steam steam://rungameid/<appId>`), mount freshly inserted unmounted cards or safely eject mounted cards via `udisksctl`, rename cards inline, open the card folder, and receive desktop notifications on insert.
- **Native Omarchy theme & keyboard UX:** Uses Omarchy `qs.Commons` (`Commons.Color`, `Style`, `Border`) and `qs.Ui` components (`Panel`, `BarIconButton`, `KeyboardPanel`, `CursorSurface`), compatible with Omarchy 4.5 / 4.6+ (Qt 6.12).

## Installation

```bash
omarchy plugin add https://github.com/thejestersmask/omarchy-steam-sd-reader.git --enable
```

Validate a local checkout before enabling:

```bash
omarchy plugin validate ~/.config/omarchy/plugins/thejestersmask.steam-sd-reader
```

## Removal

```bash
omarchy plugin remove thejestersmask.steam-sd-reader
```

Saved catalog data lives in `~/.local/state/omarchy/steam-sd-reader/catalog.json` and can be removed manually if you no longer need it.

## Dependencies

All required tools ship with standard Arch / Omarchy installations:

- `python3` (standard library only — no third-party Python packages)
- `lsblk` (`util-linux`) and `udevadm` (`systemd`) for block device discovery and event watching
- `udisksctl` (`udisks2`) — optional, used for one-click Mount and Eject actions
- `notify-send` (`libnotify`) — optional, used for card-inserted desktop notifications
- `steam` — optional, used to launch games and manage `libraryfolders.vdf`

## Configuration

Configure the bar widget in `~/.config/omarchy/shell.json` or through Omarchy's widget settings UI:

| Setting | Type | Default | Description |
| --- | --- | --- | --- |
| `includeUsb` | boolean | `true` | Detect USB SD card readers and removable USB drives in addition to `mmcblk*` slots |
| `hideRuntimeTools` | boolean | `true` | Hide Proton, Steam Linux Runtime, and Steamworks Common Redistributables |
| `notifyOnInsert` | boolean | `true` | Send a desktop notification when a Steam SD card is mounted |
| `autoLinkSteam` | boolean | `false` | Automatically register newly mounted Steam SD cards in Steam's `libraryfolders.vdf` |
| `showBarCount` | boolean | `true` | Show the mounted game count next to the top-bar SD icon |

Example entry in `~/.config/omarchy/shell.json`:

```json
{
  "id": "thejestersmask.steam-sd-reader",
  "includeUsb": true,
  "hideRuntimeTools": true,
  "notifyOnInsert": true,
  "autoLinkSteam": false,
  "showBarCount": true
}
```

## Keyboard Shortcuts & IPC

Inside the open panel:

- `/` — Focus the search bar
- `Up` / `Down` (or `j` / `k`) — Move game selection
- `Enter` — Launch selected mounted game in Steam
- `R` — Rescan SD cards
- `Esc` — Clear search or close panel

IPC commands via `omarchy-shell`:

```bash
omarchy-shell thejestersmask.steam-sd-reader toggle
omarchy-shell thejestersmask.steam-sd-reader scan
omarchy-shell thejestersmask.steam-sd-reader status
omarchy-shell thejestersmask.steam-sd-reader cards
omarchy-shell thejestersmask.steam-sd-reader launch 1145360
omarchy-shell thejestersmask.steam-sd-reader link <card-uuid>
omarchy-shell thejestersmask.steam-sd-reader unlink <card-uuid>
omarchy-shell thejestersmask.steam-sd-reader eject <card-uuid>
```

## Development & Testing

Run the full test and validation suite locally:

```bash
python3 -m unittest discover -s tests -v
node --test tests/model.test.mjs
./tests/validate_plugin.sh
```

## License

[MIT](LICENSE)
