# Downloads for Omarchy

Your download folder in the Omarchy bar, newest first, with a **safety glance** on every file before anything runs.

You download `Call of Duty Modern Warfare 4.sh` and wonder whether it's safe to run. The panel already says **Look first**: a YAD Simple Installer that unpacks programs from inside itself and runs them, with 74.3 GB packed inside that no check can see into, and an `eval` on lines 309 and 364. It came from a torrent in qBittorrent. You get that answer without running anything.

- **Bar:** a tray glyph, dim at rest. It turns the accent colour, with a count, when downloads land, until you open the panel. It turns urgent (a shield) when a file rated **Danger** arrived in the last 24 hours. The tooltip lists the newest three with their verdicts. Left click opens the panel, right click opens the folder.
- **Panel:** NEWEST, SAFETY, FOLDER and CLEANUP at a glance, then the files: an icon for the type, the name, size, age and where it came from (the site's host, from the `user.xdg.origin.url` that Chromium and Brave set, with the full URL in the tooltip, or "torrent" for qBittorrent's downloads), and a verdict chip. Click a file for its safety sheet: every reason, the script lines behind each one with line numbers, and the actions.
- **Actions:** Open, Show in folder, Copy path, Copy file (`text/uri-list`, to paste into a file manager or chat), Move to `~/Work` (or the Pictures, Videos, Music or Documents folder for that type), and Trash (two presses; it goes to the desktop Trash through `gio trash`, so it can be restored). You can also drag a row into any window to hand the file over.
- **Opening never runs anything.** Scripts and launchers open as text in `less -L` (no LESSOPEN preprocessor). Programs, packages, files with the executable bit and anything rated Danger are never opened from the panel.
- **Tells you when a download lands:** "Downloaded: name · 1.2 GB", with the verdict when it isn't Safe-looking. Partial downloads (`.crdownload`, `.part` with Firefox's placeholder, `.download`, `.!qB`) wait until they finish. Torrents are left to the qBittorrent plugin, which announces its own.
- **Cleanup:** "12 files older than 30 days · 4.3 GB", with a Review filter. Nothing is ever deleted on its own.

## The safety glance

Every file gets **Safe-looking**, **Look first** or **Danger**, with its reasons. The bridge works it out from the file's bytes alone: it reads at most the first 2 MiB and the last 64 KiB, lists archives without unpacking them, and never runs, opens, imports or extracts what it checks. **It's a quick static check, not an antivirus.** Safe-looking means nothing on the list below matched, not that the file is known to be good.

| What | Verdict |
| --- | --- |
| The real type, from magic bytes, against the name: a `.mp4` that is a Linux program, a `.pdf` that is a script | Danger |
| A program behind a document name (`invoice.pdf.sh`), hidden bidi characters or padded spaces in the name | Danger |
| Scripts: download-and-run (`curl … \| sh`, `bash <(wget …)`), decode-and-run (`base64 -d \| sh`), reverse shells (`/dev/tcp/`, `nc -e`, `bash -i >&`), `rm -rf /` or `~`, writing `authorized_keys`, `/etc/ld.so.preload`, crypto miners, `dd`/`mkfs` onto a disk | Danger |
| Scripts: `sudo`, `eval`, `chmod +x`, more downloads, cron/systemd/autostart persistence, writes to `~/.bashrc` and friends, `LD_PRELOAD`, `base64 -d`, netcat, writes under `/etc`, a firewall turned off, history wiped, bare IP addresses, very long lines | Look first |
| Self-extracting installers (Makeself, YAD Simple Installer, MojoSetup, `__ARCHIVE__`): the size packed inside and what it starts with | Look first |
| Native programs: ELF (with the architecture), AppImage, Windows programs and installers (NSIS, Inno Setup), Windows shortcuts, `.desktop` launchers (with their Exec line), packages | Look first |
| Archives (zip, tar, tar.gz/xz/bz2/zst): entries that would land outside the folder (`../`, absolute paths), links out of the archive, programs inside, password protection, bombs | Danger / Look first |
| Office files with macros (`vbaProject.bin`, OLE VBA), remote templates; PDFs with `/JavaScript` or `/Launch` (also inside compressed streams) | Look first |
| The executable bit set on a download | Look first |

In shell scripts, the command rules (`sudo`, `eval`, `chmod`, …) look only at the code: words inside quotes, comments and here-documents don't count, so an installer that prints "don't run this with sudo" isn't flagged for sudo. The origin host is shown but not rated: there is no network access.

## Why it beats the originals

`jankeesvw.downloads` lists recent downloads with drag-out; `bylund.ledge` is a drop zone you can drag back out of. This keeps the list and the drag-out, and adds:

- the safety verdict on every file, with the reasons and the lines that triggered them
- where each file came from (host, full URL, or the qBittorrent torrent it belongs to)
- opening that can't run a program by accident
- move, trash, copy path or file, all from the keyboard
- notifications when a download finishes, with its verdict, and the qBittorrent plugin's torrents left alone
- partial downloads hidden until they finish, including Firefox's empty placeholder
- a cleanup count with a review filter
- IPC for status and for checking any file in the folder

## Keys in the panel

| Key | Does |
| --- | --- |
| ↑ ↓ | Move through the files |
| Enter | Open or close the safety sheet |
| ← → | Change the list filter |
| O | Open (as text for scripts; never for programs) |
| F | Show the folder |
| C | Copy the path |
| Y | Copy the file |
| M | Move to the Move-to folder |
| X | Trash (press twice) |
| V | Review old files |
| R | Look at the folder again |
| Esc | Close the sheet, then the panel |

## IPC

```
omarchy-shell downloads open | close | toggle
omarchy-shell downloads status          # JSON: items, new, look/danger counts, downloading, old, newest five
omarchy-shell downloads check <path>    # JSON: the verdict with reasons and lines
```

`check` takes an absolute path to a file or folder inside the download folder; the bridge resolves symlinks and refuses anything outside. The first call for a path not checked in the last minute starts the check and answers `{"pending": true}`; ask again a moment later. IPC never moves, trashes or opens anything.

## Settings

In the panel under Settings, saved with the bar entry in `shell.json`:

| Key | Default | |
| --- | --- | --- |
| `notify` | `true` | A notification per finished download |
| `showCount` | `true` | The count of new downloads beside the glyph |
| `folder` | `""` | Empty for the XDG download folder (`~/.config/user-dirs.dirs`) |
| `moveTo` | `"~/Work"` | Where Move sends a file |
| `oldDays` | `30` | The age the cleanup line counts from |
| `filter` | `"all"` | all, new, look, old |

## How it works

`bridge/downloads.py` (Python standard library only) runs as one long-lived watcher. Once a second it stats the folder (and qBittorrent's resume folder); when either changed, and every 30 s regardless, it lists the folder's newest 200 entries, checks any it hasn't seen, and prints one JSON line, but only when something changed. At rest it uses about 20 MB of memory and well under 1 % of a core. The Service restarts it with backoff (1 s, 2 s, 4 s … 60 s) if it ever exits. The safety sheet and IPC `check` run the bridge once for the full report with lines; moves run it once too.

qBittorrent's resume files (`~/.local/share/qBittorrent/BT_backup/*.fastresume`) are read, never written, to tell which files belong to a torrent and whether it's still downloading.

## Files it writes

- `~/.cache/auxxed.downloads/verdicts.json`: verdicts keyed by inode, size and mtime (at most 600), so files aren't re-read after a restart
- `~/.local/state/auxxed.downloads/state.json`: when the panel was last opened, and which arrivals were already announced

Nothing is written into the plugin folder.

## Tests

```
python3 -I tests/test_bridge.py      # crafted files in a temp folder; none is ever run
python3 -I tests/test_hardening.py
node tests/test_downloads.js
```

## Removing

```
omarchy plugin remove auxxed.downloads
rm -rf ~/.cache/auxxed.downloads ~/.local/state/auxxed.downloads
```

## License

MIT
