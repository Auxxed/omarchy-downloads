# Downloads Safety Glance (for Linux & Omarchy)

**Static byte-level safety inspection for your Downloads folder, plus optional aria2 Turbo downloads. It catches spoofed binaries, curl-pipe-sh scripts, zip-slip archives, PDF JavaScript, and Office macros before anything runs.**

Website: **https://auxxed.github.io/omarchy-downloads/**

Works on **any Linux desktop** via the standalone `bin/downloads-cli` scanner & Waybar helper (pure Python stdlib, zero pip packages), AND as a full drag-and-drop bar panel for [Omarchy](https://omarchy.org/).

### Standalone Linux / Waybar Quick Start

```bash
git clone https://github.com/Auxxed/omarchy-downloads.git
cd omarchy-downloads

./bin/downloads-cli scan ~/Downloads/installer.sh   # inspect any file safely (exit 3 on Danger)
./bin/downloads-cli status                          # audit recent ~/Downloads
./bin/downloads-cli status --waybar                 # Waybar JSON {text, tooltip, class}
./bin/downloads-cli turbo status                    # check local aria2 Turbo daemon
```

---

Your download folder in the Omarchy bar, newest first, with a **safety glance** on every file before anything runs.

You download `Call of Duty Modern Warfare 4.sh` and wonder whether it's safe to run. The panel already says **Look first**: a YAD Simple Installer that unpacks programs from inside itself and runs them, with 74.3 GB packed inside that no check can see into, and an `eval` on lines 309 and 364. It came from a torrent in qBittorrent. You get that answer without running anything.

- **Bar:** a tray glyph, dim at rest. It turns the accent colour, with a count, when downloads land, until you open the panel or the folder, or a day has passed. It turns urgent (a shield) when a file rated **Danger** arrived in the last 24 hours. The tooltip lists the newest three with their verdicts. Left click opens the panel, right click opens the folder.
- **Panel:** NEWEST, SAFETY, FOLDER and CLEANUP at a glance, then the files: an icon for the type, the name, size, how long it took to download, age and where it came from (the site's host, from the `user.xdg.origin.url` that Chromium and Brave set, with the link in the tooltip (a long one shortened in the middle), or "torrent" for qBittorrent's downloads), and a verdict chip. Click a file for its safety sheet: every reason, the script lines behind each one with line numbers, and the actions.
- **Actions:** Open, Show in folder, Copy path, Copy file (`text/uri-list`, to paste into a file manager or chat), Move to `~/Work` (or the Pictures, Videos, Music or Documents folder for that type), and Trash (two presses; it goes to the desktop Trash through `gio trash`, so it can be restored). You can also drag a row into any window to hand the file over.
- **Opening never runs anything.** Scripts and launchers open as text in `less -L` (no LESSOPEN preprocessor). Programs, packages, files with the executable bit and anything rated Danger are never opened from the panel.
- **Tells you when a download lands:** "Downloaded: name · 1.2 GB", with the verdict when it isn't Safe-looking and how long it took. Partial downloads (`.crdownload`, `.part` with Firefox's placeholder, `.download`, `.!qB`, aria2's) wait until they finish.
- **How long each download took:** "71.3 GB · took 6m 21s", with the average speed in the tooltip and the safety sheet. The clock starts when the partial file appears (for Firefox, when its placeholder is made) and stops at the finished file's last write, so a paused download counts its pause. Downloads that started while the bar wasn't watching get no time rather than a wrong one. Torrents are left to the qBittorrent plugin, which announces its own.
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
| Archives (zip, tar, tar.gz/xz/bz2/zst): entries that would land outside the folder (`../`, absolute paths), links out of the archive, programs inside (a `.bin` counts only when it is marked runnable), password protection, bombs | Danger / Look first |
| Office files with macros (`vbaProject.bin`, OLE VBA), remote templates; PDFs with `/JavaScript` or `/Launch` (also inside compressed streams) | Look first |
| The executable bit set on a download | Look first |

In shell scripts, the command rules (`sudo`, `eval`, `chmod`, …) look only at the code: words inside quotes, comments and here-documents don't count, so an installer that prints "don't run this with sudo" isn't flagged for sudo. The origin host is shown but not rated: there is no network access.

## Turbo

Some sites send one connection at a fixed pace no matter how fast your line is. Turbo hands big Firefox and Chrome downloads to [aria2](https://aria2.github.io/), which pulls one file over several connections at once, and tunes how many per site:

- A download of 256 MB or more starts at the count this site settled on last time, or 8.
- Every 15 seconds it measures, then tries one step more (2, 4, 8, 12, 16). It keeps climbing only while a step is at least 15 % faster. If the first step up does not pay, it also tries one step down.
- It settles on the fewest connections within 10 % of the best rate, and remembers that for the site.
- It only measures while a download runs alone, so two downloads never skew each other.

The bar shows Turbo's total speed while something runs; the panel's TURBO section shows each download with its progress, time left, connections and what the tuner tried. Pause, resume, retry (same link and cookies, carrying on from what it has) and cancel (deletes the unfinished file; press twice) are on each row. A download that fails always notifies, even with finish notifications off, because the add-on already took it away from the browser.

**Setting it up**

1. `sudo pacman -S aria2`
2. In the panel, **Set up Turbo**. It writes aria2's config with a random secret and starts `auxxed-turbo.service` (a systemd user unit) listening on 127.0.0.1 only.
3. Install Aria2 Integration by baptistecdr, for [Firefox](https://addons.mozilla.org/firefox/addon/aria2-extension/) or [Chrome](https://chromewebstore.google.com/detail/hnenidncmoeebipinjdfniagjnfjbapi). Add a server: host `127.0.0.1`, port `6800`, path `/jsonrpc`, and the secret (**Copy secret** in the panel). Turn on *Capture downloads*, pick that server under it, add `torrent` to *Exclude File Types* so torrents stay with qBittorrent, and let it access all websites when it asks (that is how the download's cookies reach aria2). The add-on only offers a minimum file size in Chrome, so in Firefox every download goes through aria2; small ones simply finish there. Ctrl+Shift+D in the browser turns capture on and off, and right-clicking a link offers *Downloads with Aria2*.
4. Chrome only: aria2 calls itself Firefox unless told otherwise, and some sites refuse a download whose cookies came from another browser. In that server's *RPC Parameters*, add this line (**Copy Chrome's User-Agent** in the panel):

   ```
   user-agent: Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36
   ```

   You never need to update the version in it. Turbo reads the version Chrome or Chromium last ran as and corrects each new download within a couple of seconds, carrying on from what it has. If a site already refused it under the old version, Turbo starts it again once.

The add-on cancels the browser's copy before handing a download over, so keep aria2 running while capture is on; the panel turns red and offers **Start aria2** if it is not. By default aria2 sends Firefox's own User-Agent (read from the installed Firefox), finished files carry the same `user.xdg.origin.url` and `user.xdg.referrer.url` tags Firefox leaves, and an unfinished aria2 file (the one with `NAME.aria2` beside it) counts as downloading, never as a file to check.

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
omarchy-shell downloads status          # JSON: items, new (the bar's count), look/danger counts, downloading, old, newest five (with tookSeconds when timed)
omarchy-shell downloads check <path>    # JSON: the verdict with reasons and lines
omarchy-shell downloads turbo           # JSON: Turbo's stage, speed, sites learned, each download and its tuning
```

`check` takes an absolute path to a file or folder inside the download folder; the bridge resolves symlinks and refuses anything outside. The first call for a path not checked in the last minute starts the check and answers `{"pending": true}`; ask again a moment later. IPC never moves, trashes, opens, pauses or cancels anything.

## Settings

In the panel under Settings, saved with the bar entry in `shell.json`:

| Key | Default | |
| --- | --- | --- |
| `notify` | `true` | A notification per finished download |
| `turbo` | `true` | The Turbo section and the speed in the bar; aria2 keeps running until you stop `auxxed-turbo.service` |
| `showCount` | `true` | The count of new downloads beside the glyph |
| `folder` | `""` | Empty for the XDG download folder (`~/.config/user-dirs.dirs`) |
| `moveTo` | `"~/Work"` | Where Move sends a file |
| `oldDays` | `30` | The age the cleanup line counts from |
| `filter` | `"all"` | all, new, look, old |

## How it works

`bridge/downloads.py` (Python standard library only) runs as one long-lived watcher. Once a second it stats the folder (and qBittorrent's resume folder); when either changed, and every 30 s regardless, it lists the folder's newest 200 entries, checks any it hasn't seen, and prints one JSON line, but only when something changed. At rest it uses about 20 MB of memory and well under 1 % of a core. The Service restarts it with backoff (1 s, 2 s, 4 s … 60 s) if it ever exits. The safety sheet and IPC `check` run the bridge once for the full report with lines; moves run it once too.

`bridge/turbo.py` is a second long-lived watcher, there only while Turbo is on. It asks aria2's JSON-RPC on 127.0.0.1 (one multicall) every second while something downloads and every 2 s otherwise, runs the tuner, and prints a JSON line when anything changed. It takes the download folder and the panel's pause, resume, cancel and retry on stdin. It never talks to anything but aria2 on 127.0.0.1, and it deletes a file only when cancelling an aria2 download that is unfinished (its `.aria2` control file still there) directly inside the download folder.

qBittorrent's resume files (`~/.local/share/qBittorrent/BT_backup/*.fastresume`) are read, never written, to tell which files belong to a torrent and whether it's still downloading.

## Files it writes

- `~/.cache/auxxed.downloads/verdicts.json`: verdicts keyed by inode, size and mtime (at most 600), so files aren't re-read after a restart
- `~/.local/state/auxxed.downloads/state.json`: when the panel was last opened, which arrivals were already announced, when each running download started and how long finished ones took (by inode, dropped when the file leaves the folder)
- `~/.local/state/auxxed.downloads/turbo/`: aria2's config with its RPC secret (`aria2.conf`, mode 0600), aria2's session (`session.txt`), what each site settled on (`hosts.json`), the tuner's progress per download so a shell restart doesn't start it over (`tracks.json`) and whether the add-on has sent anything yet (`state.json`)
- `~/.config/systemd/user/auxxed-turbo.service`: the unit that runs aria2

Nothing is written into the plugin folder.

## Tests

```
python3 -I tests/test_bridge.py      # crafted files in a temp folder; none is ever run
python3 -I tests/test_turbo.py       # a fake aria2 on 127.0.0.1 and a simulated tuner; nothing is downloaded
python3 -I tests/test_hardening.py
node tests/test_downloads.js
```

## Removing

```
systemctl --user disable --now auxxed-turbo.service
rm ~/.config/systemd/user/auxxed-turbo.service
omarchy plugin remove auxxed.downloads
rm -rf ~/.cache/auxxed.downloads ~/.local/state/auxxed.downloads
```

## License

MIT
