<div align="center">

<br>

<img width="1100" height="420" alt="StudyHUD Banner" src="https://github.com/user-attachments/assets/3124a141-fa0d-40c5-b6b9-c9264a94e243" />

<h1>StudyHUD</h1>

<p><strong>A calm, native YPT alternative with a simplified UI for the Linux desktop.</strong></p>

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/CodenWizFreak/studyhud.svg?style=flat-square)](https://github.com/CodenWizFreak/studyhud/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![GTK4](https://img.shields.io/badge/GTK-4.10%2B-4A86CF?logo=gnome&logoColor=white)](https://gtk.org/)
[![Libadwaita](https://img.shields.io/badge/Libadwaita-1.4%2B-3584E4?logo=gnome&logoColor=white)](https://gnome.pages.gitlab.gnome.org/libadwaita/)
[![Platform](https://img.shields.io/badge/Platform-Linux-FCC624?logo=linux&logoColor=black)](#supported-distributions)

<br>

<img width="760" alt="StudyHUD Home Screen" src="https://github.com/user-attachments/assets/ee0e6d04-f487-411b-8d0b-42fda2264d85" />

<br><br>

</div>

## Content

- [Overview](#overview)
- [Features](#features)
- [Supported Distributions](#supported-distributions)
- [Installation](#installation)
  - [Debian, Ubuntu & Derivatives (.deb)](#debian-ubuntu--derivatives-deb)
  - [Fedora, openSUSE & RPM-Based Distros](#fedora-opensuse--rpm-based-distros)
  - [Arch Linux & Derivatives](#arch-linux--derivatives)
- [Build from Source](#build-from-source)
- [Command Line](#command-line)
- [Privacy & Storage](#privacy--storage)
- [Uninstalling](#uninstalling)
- [License](#license)

## Overview

**StudyHUD** is a lightweight, native study timer, planner, and habit companion built specifically for the Linux desktop using **GTK4**, **Libadwaita**, and **Python**. It brings structured time tracking, schedule management, and local analytics together in a distraction-free interface—without accounts, telemetry, or cloud lock-in.

## Features

- **Versatile Study Timers & Focus Mode**
  - Switch seamlessly between **Stopwatch**, **Pomodoro**, and **Focus Mode**.
  - **Focus Mode** automatically toggles system **Do Not Disturb** (on GNOME) and inhibits screen sleep/suspend during active study sessions so notifications and power-saving timeouts never interrupt your flow.
- **Recurring Weekly Timetable & Live Timeline**
  - Configure a recurring weekly timetable with custom per-subject colors.
  - Follow a live **"Today" timeline** directly from the HUD to keep track of current and upcoming study blocks.
- **Six-Year Calendar & Task Management**
  - Plan ahead with a built-in **6-year calendar** paired with integrated **daily and monthly to-do lists** for exams, deadlines, and long-term milestones.
  - Add **day reminders** (e.g. an exam): StudyHUD chimes and shows them once, the first time you open it that day.
- **Local Analytics & On-Device Insights**
  - Review daily study streaks, per-subject time breakdowns, and **Plan vs. Actual** performance comparisons.
  - Generates an actionable **local study insight** computed entirely offline using pure Python and NumPy.
- **Health & Habit Reminders**
  - Built-in **water intake** and **medicine reminders** designed to keep long study blocks healthy and sustainable.
- **Live Theme Studio**
  - Customize accents, surfaces, and appearance settings in real time with a live preview engine tailored to Libadwaita.
- **Daily Sync Gate**
  - Begin each day with a calm check-in screen displaying connectivity status and a daily quote before entering your workspace.

## Supported Distributions

StudyHUD requires **GTK >= 4.10**, **Libadwaita >= 1.4**, and **Python >= 3.10**. It runs natively on modern `.deb`-based distributions and can be packaged for RPM and Arch-based systems:

| Distribution Family | Supported Releases |
| :--- | :--- |
| **Debian** | 13 "Trixie", Testing, Sid |
| **Ubuntu** *(and official flavors)* | 24.04 LTS and newer *(Kubuntu, Xubuntu, Lubuntu, MATE, Budgie, Cinnamon, Unity)* |
| **Linux Mint / LMDE** | Linux Mint 22 and newer / LMDE 7 and newer |
| **Pop!_OS** | 24.04 and newer |
| **elementary OS** | 8 and newer |
| **Zorin OS** | 18 and newer |
| **KDE neon** | Releases based on Ubuntu 24.04+ |
| **Kali Linux** | Rolling (current) |
| **Raspberry Pi OS** | Trixie-based releases |
| **MX Linux** | 25 and newer |

> **Unsupported older releases:** Debian 12 and older, Ubuntu 22.04 and older, Linux Mint 21 and older, and Zorin 17 and older ship older GTK and Libadwaita libraries and cannot satisfy package dependencies.
>
> **Desktop Environment Note:** StudyHUD works across GNOME, KDE Plasma, XFCE, and other Linux desktops. Focus Mode's automatic *Do Not Disturb* toggle targets GNOME settings and safely acts as a no-op on other environments.

## Installation

### Debian, Ubuntu & Derivatives (`.deb`)

1. Download the latest `studyhud_<version>_all.deb` from the [Releases page](https://github.com/CodenWizFreak/studyhud/releases).
2. Install the package via `apt`:

```bash
sudo apt install ./studyhud_1.2.0_all.deb
```

3. Launch **StudyHUD** from your application menu, or start it from the terminal with `studyhud`.

### Fedora, openSUSE & RPM-Based Distros

Because StudyHUD is written in pure Python with GTK4 and Libadwaita, you can convert the official `.deb` release using `alien`:

1. Install the runtime dependencies and `alien`:

```bash
# Fedora / RHEL-based
sudo dnf install alien python3-gobject gtk4 libadwaita python3-numpy

# openSUSE Tumbleweed / Leap
sudo zypper install alien python3-gobject gtk4 libadwaita python3-numpy
```

2. Download `studyhud_<version>_all.deb` from the [Releases page](https://github.com/CodenWizFreak/studyhud/releases) and convert it to `.rpm`:

```bash
sudo alien -r --scripts studyhud_1.2.0_all.deb
```

3. Install the generated `.rpm` package:

```bash
# Fedora
sudo dnf install ./studyhud-*.noarch.rpm

# openSUSE
sudo zypper install --allow-unsigned-rpm ./studyhud-*.noarch.rpm
```

### Arch Linux & Derivatives

#### Option A: Convert `.deb` using `debtap`

1. Install the runtime dependencies and `debtap` (from the AUR):

```bash
sudo pacman -S python-gobject gtk4 libadwaita python-numpy
yay -S debtap   # or use paru / your preferred AUR helper
sudo debtap -u  # update debtap database (required on first run)
```

2. Download `studyhud_<version>_all.deb` from the [Releases page](https://github.com/CodenWizFreak/studyhud/releases) and convert it:

```bash
debtap studyhud_1.2.0_all.deb
```

*(Press Enter through the prompts or edit metadata if prompted.)*

3. Install the resulting `.pkg.tar.zst` archive:

```bash
sudo pacman -U studyhud-*.pkg.tar.zst
```

#### Option B: Package directly from source via `PKGBUILD`

Save the following as `PKGBUILD` in an empty directory and run `makepkg -si`:

```bash
pkgname=studyhud
pkgver=1.2.0
pkgrel=1
pkgdesc="A calm, native study timer, planner and habit companion for the Linux desktop"
arch=('any')
url="[https://github.com/CodenWizFreak/studyhud](https://github.com/CodenWizFreak/studyhud)"
license=('MIT')
depends=('python' 'python-gobject' 'gtk4' 'libadwaita' 'python-numpy')
makedepends=('git')
source=("git+[https://github.com/CodenWizFreak/studyhud.git](https://github.com/CodenWizFreak/studyhud.git)")
sha256sums=('SKIP')

package() {
  cd "$srcdir/studyhud"
  cp -r usr "$pkgdir/"
  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
```

## Build from Source

To build and install the `.deb` package from source on Debian or Ubuntu-based systems:

```bash
git clone [https://github.com/CodenWizFreak/studyhud.git](https://github.com/CodenWizFreak/studyhud.git)
cd studyhud
sudo apt install dpkg-dev python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 python3-numpy
./build_deb.sh
sudo apt install ./studyhud_*_all.deb
```

To run directly from the source tree without installing (works on any distribution with the runtime dependencies installed):

```bash
usr/bin/studyhud
```

## Command Line

| Flag | Description |
| :--- | :--- |
| `studyhud` | Start the application |
| `studyhud --selftest` | Run a headless self-test |
| `studyhud --reset-gate` | Show the Daily Sync screen again on next launch |
| `studyhud --reset-data` | Delete all local data (asks for confirmation) |
| `studyhud --db-path` | Print the local SQLite database location |
| `studyhud --version` | Print the installed version |

## Privacy & Storage

- **100% Local Storage:** All sessions, subjects, schedules, and analytics are stored locally on your machine in `~/.local/share/studyhud/studyhud.db`.
- **Zero Telemetry:** No accounts, no tracking, and no analytics. The only network activity occurs on the Daily Sync screen, which checks connectivity (`1.1.1.1`, `google.com`) and fetches the quote of the day from `zenquotes.io`. None of your study data ever leaves your machine.

## Uninstalling

```bash
# Debian / Ubuntu
sudo apt remove studyhud

# Fedora
sudo dnf remove studyhud

# openSUSE
sudo zypper remove studyhud

# Arch Linux
sudo pacman -R studyhud
```

Your database in `~/.local/share/studyhud` is preserved when uninstalling the package. Delete it manually—or use **Appearance -> Your data -> Delete all data...** inside the app—to remove it completely.

## License

[MIT](LICENSE) © 2026 CodenWizFreak

<div align="center">

<br>

**If you find StudyHUD useful, consider giving the repository a star.**

</div>
