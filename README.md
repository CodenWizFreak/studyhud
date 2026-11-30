# StudyHUD

<img width="700" height="450" alt="image" src="https://github.com/user-attachments/assets/ee0e6d04-f487-411b-8d0b-42fda2264d85" />
<img width="700" height="450" alt="image" src="https://github.com/user-attachments/assets/d36bb128-0d40-4b00-bac4-e2e4edf256b4" />
<img width="700" height="450" alt="image" src="https://github.com/user-attachments/assets/ca65b764-3ba1-449d-b349-ac99f4607ec7" />
<img width="700" height="450" alt="image" src="https://github.com/user-attachments/assets/02b63d98-7670-4374-be99-62b5e7b029dc" />


A calm, native study timer, planner and habit companion for the Linux desktop (GTK4 + Libadwaita).

- Stopwatch, Pomodoro and Focus Mode
- Recurring weekly timetable with a live "today" timeline and per-subject colours
- Six-year calendar with daily and monthly to-do lists
- Water and medicine reminders
- Live theme studio
- Stats tab with streaks, per-subject breakdown, plan vs. actual, and one local insight (pure Python + NumPy)

All your data stays on your machine in `~/.local/share/studyhud/studyhud.db`.

## Supported distros (`.deb` based)

StudyHUD needs **GTK ≥ 4.10**, **libadwaita ≥ 1.4** and **Python ≥ 3.10**, so it runs on these `.deb`-based distros (and newer releases of them):

| Family | Supported releases |
|---|---|
| **Debian** | 13 "Trixie", Testing, Sid |
| **Ubuntu** (and Kubuntu, Xubuntu, Lubuntu, Ubuntu MATE, Ubuntu Budgie, Ubuntu Cinnamon, Ubuntu Unity) | 24.04 LTS and newer |
| **Linux Mint** | 22 and newer |
| **LMDE** | 7 and newer |
| **Pop!_OS** | 24.04 and newer |
| **elementary OS** | 8 and newer |
| **Zorin OS** | 18 and newer |
| **KDE neon** | releases based on Ubuntu 24.04+ |
| **Kali Linux** | Rolling (current) |
| **Raspberry Pi OS** | Trixie-based releases |
| **MX Linux** | 25 and newer |

**Not supported (too old):** Debian 12 and older, Ubuntu 22.04 and older, Linux Mint 21 and older, Zorin 17 and older. `apt` will refuse to install on these because the dependencies can't be met.

Any other Debian/Ubuntu-derived distro works too, as long as it ships GTK ≥ 4.10 and libadwaita ≥ 1.4.

Not for Fedora, Arch, openSUSE etc. (they don't use `.deb`).

Focus Mode's "Do Not Disturb" toggle uses GNOME settings; on other desktops (KDE, XFCE, ...) the app works but that one feature has no effect.

## Install

1. Download the latest `studyhud_<version>_all.deb` from the [Releases page](https://github.com/CodenWizFreak/studyhud/releases).
2. Install it:

   ```bash
   sudo apt install ./studyhud_1.2.0_all.deb
   ```

3. Launch **StudyHUD** from your app menu, or run `studyhud`.

## Build from source

```bash
git clone https://github.com/CodenWizFreak/studyhud.git
cd studyhud
sudo apt install dpkg-dev python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 python3-numpy
./build_deb.sh
sudo apt install ./studyhud_*_all.deb
```

Run straight from the source tree without installing:

```bash
usr/bin/studyhud
```

## Command line

```
studyhud                 start the app
studyhud --selftest      headless self-test
studyhud --reset-gate    show the Daily Sync screen again
studyhud --reset-data    delete ALL data (asks for confirmation)
studyhud --db-path       print the database location
studyhud --version       print the version
```

## Privacy

No accounts, no telemetry, no analytics. The only network use is the Daily Sync screen, which checks connectivity (`1.1.1.1`, `google.com`) and fetches the quote of the day from `zenquotes.io`. Nothing from your study data is ever sent.

## Uninstall

```bash
sudo apt remove studyhud
```

Your data in `~/.local/share/studyhud` is kept. Delete it manually (or use *Appearance → Your data → Delete all data…*) to remove it.

## License

[MIT](LICENSE) © 2026 CodenWizFreak
