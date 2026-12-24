<p align="center"><img src="docs/screenshots/dash.jpg" alt="VanoAtlas dashboard" width="900"></p>

# VanoAtlas

A simple app to organize your work, on your own computer: projects, tasks, meetings, daily routine, planning and notes.

[Version française](README.fr.md)

## Install

**macOS and Linux** (Terminal):

```bash
curl -fsSL https://raw.githubusercontent.com/yassine-aitmohamed/VanoAtlas-App/main/install.sh | bash
```

**Windows** (PowerShell):

```powershell
irm https://raw.githubusercontent.com/yassine-aitmohamed/VanoAtlas-App/main/install.ps1 | iex
```

This downloads the app to `VanoAtlas-App` in your home folder, puts a shortcut on the Desktop and opens http://localhost:8780. The only requirement is Python 3. On Windows, the installer adds it if it is missing.

You can also download the repository as a zip, then open `install.sh` (macOS, Linux) or `install.bat` (Windows).

## What is inside

| | |
|---|---|
| ![Tasks](docs/screenshots/board.jpg) **Tasks**: a board with priorities, deadlines, time estimates and subtasks. | ![Day Planner](docs/screenshots/planner.jpg) **Day Planner**: drag tasks into the day, around your meetings. |
| ![Meetings](docs/screenshots/agenda.jpg) **Meetings**: month and week calendar, with deadlines and milestones. | ![Timeline](docs/screenshots/timeline.jpg) **Timeline**: projects, milestones and deadlines on one line each. |
| ![Notes](docs/screenshots/notes.jpg) **Notes**: text and LaTeX with `[[links]]` between notes and a PDF preview. | ![Inbox](docs/screenshots/inbox.jpg) **Inbox**: write an idea in one line, sort it later. |
| ![Analytics](docs/screenshots/analytics.jpg) **Analytics**: planned time compared with real time, month by month. | ![Night theme](docs/screenshots/dash-night.jpg) **15 themes**: light, dark and seasonal. |

Also: projects with progress, daily tasks, a focus timer, a priority matrix, English and French. Press `Ctrl K` (`⌘K` on a Mac) to find anything, and `?` for the keyboard shortcuts.

The screenshots show invented data. To fill the app with the same data in a separate folder:

```bash
VANOATLAS_HOME=~/vanoatlas-demo ./start.command
python3 tools/demo_data.py          # in a second terminal
```

## Your data

Everything is stored in one folder, `~/.vanoatlas-app`. There is no account and no tracking, and only your computer can open the app.

VanoAtlas goes online for four things: fonts and formula display, the quotes shown on the dashboard (Wikiquote and ZenQuotes, once a week), Google or iCloud calendar sync if you connect one, and a Google Drive backup if you ask for it.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `VANOATLAS_HOME` | `~/.vanoatlas-app` | Data folder |
| `VANOATLAS_PORT` | `8780` | Port |
| `VANOATLAS_LAN` | off | Set it to `1` to open the app from your phone on the same Wi-Fi. Anyone on that network can then open it, so use it only at home. |

The PDF preview of notes needs LaTeX: MacTeX, TeX Live or MiKTeX. Everything else works without it. Google sync also needs `pip install google-api-python-client google-auth-oauthlib`, and iCloud sync needs `pip install caldav`.

## License

[MIT](LICENSE)
