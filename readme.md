# SF Meta Exporter (desktop)

A Windows, Mac and Linux app for Salesforce admins and developers. Log in to your org and export, check, back up and compare it. The files are saved straight to your computer. It has the same tools as the web version, and works with Salesforce API 68.0 (Winter '27). It uses the newest version your org has.

![The dashboard](docs/dashboard.png)

## Tools

| Group | Tool | What it does |
|---|---|---|
| Export | **Picklists** | All picklist fields and values, active and inactive, as Excel or CSV |
| | **Fields and Metadata** | All fields of the chosen objects, with descriptions, Track History, where each field is used, data sensitivity and page setup |
| | **Reports** | Many reports at once, as Excel or CSV, in folders if you want |
| | **Permissions** | Object and field permissions of profiles, permission sets and permission set groups |
| Data | **SOQL Runner** | Query editor with field suggestions, history, and Excel or CSV export of all rows |
| | **Files** | Download Salesforce Files, with filters and a CSV for Data Loader |
| | **Attachments** | Download the older Attachments |
| | **Backup and Restore** | Records as ZIP, and back again, with a preview first |
| Automation | **Automation List** | Flows, triggers and rules of each object, in the order they run |
| | **SF Switch** | Turn validation rules, workflow rules, flows and Apex triggers on or off, with undo |
| Org | **Org Health** | Old API versions, test coverage, several triggers on one object, old automation, limits, broken Apex |
| | **Setup Changes** | Who changed what in Setup |
| | **package.xml Maker** | Choose items and get the file for a deployment |
| | **Compare Orgs** | The differences between two orgs |

Each page has a short text "What you get, and the limits".

## Make the exe (Windows)

You need [Python](https://www.python.org/downloads/) 3.10 or newer. Tick "Add Python to PATH" when you install it.

**The easy way:** double-click `build.bat`. When it is ready, the folder `dist` opens with `SF Meta Exporter.exe` inside.

**By hand:**

```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements-build.txt
pyinstaller --onefile --windowed --name "SF Meta Exporter" --icon=app_icon.ico main.py
```

The exe is one file and needs no Python on other computers. Good to know:

- Windows may show "Windows protected your PC" for a new exe without a signature. Click **More info**, then **Run anyway**.
- `dist` is not kept in Git, because the exe is large. To share it, attach it to a [GitHub release](https://docs.github.com/repositories/releasing-projects-on-github).
- Leave out `--onefile` if you want a folder that starts faster.

### Mac

Build it on a Mac:

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements-build.txt
pyinstaller --windowed --name "SF Meta Exporter" --icon=app_icon.icns main.py
```

## Run it without an exe

```bash
pip install -r requirements.txt
python main.py
```

On Linux you may also need Tk: `sudo apt install python3-tk`.

## Log in for the first time

The app needs a **Consumer Key** from your own org. Click **Open the setup guide** on the login page: it shows each step and takes about 10 minutes. You do it once per org.

Did you use an older version of this app, or the web version? The same Consumer Key works. The callback address must be `http://localhost:8888/callback`.

The login happens in your normal browser, on Salesforce's own page. That is why passkeys, security keys and single sign-on work.

| What | Where it is kept |
|---|---|
| Your password | Never reaches the app |
| The login (tokens) | Only in memory. It is gone when you close the app, and **Log out** also ends it at Salesforce |
| Consumer Key, colours, last folder, query history | `%APPDATA%\SF Meta Exporter` (Windows), `~/Library/Application Support/SF Meta Exporter` (Mac), `~/.config/SF Meta Exporter` (Linux) |

## When something does not work

| You see | What to do |
|---|---|
| "Another program uses port 8888" | Close the other program, often Jupyter or a second copy of this app |
| "The callback address is missing" | Add `http://localhost:8888/callback` to your External Client App, then wait 2 to 10 minutes |
| "This Consumer Key does not belong to this org" | Check the org type, or make the app in this org |
| A file is saved as "name (2)" | The old file is still open in Excel |
| The build fails | Close the old exe first, then build again |

## Limits that come from Salesforce

- Reports: most paid orgs ask for an identity check on the website export since July 2026. Then the app uses the Reports API, which gives 2,000 rows per report. For longer reports you also get the Excel file, and the app tells you when a report was cut.
- Setup changes: about the last 180 days.
- "Where each field is used" is a guide. The file lists which places were checked and which were not.
- Apex triggers are changed with a deployment. In production Salesforce runs your tests first.
- You only see what your Salesforce user may see.

## For developers

```bash
python -m unittest      # 69 tests with a small pretend Salesforce. No org and no internet needed
```

| Folder | What is in it |
|---|---|
| `main.py` | Starts the app |
| `sfmeta/core` | Login, the class that talks to the org, running jobs, settings |
| `sfmeta/tools` | The work of each tool, without any window code |
| `sfmeta/files` | Excel, CSV, ZIP and safe file names |
| `sfmeta/ui` | The window: `theme.py` (all colours), `widgets.py` (shared parts), `menu.py` (all tools with their texts), `pages` |
| `tests` | Automatic tests |

How a tool runs: the work happens in a second thread and never touches the window. It gets a `job` with `client`, `progress`, `log` and `check`, and gives back a `result`. Short problems are tried again. A change is only sent again when Salesforce clearly refused it, never when the answer got lost.

To add a tool: write the work in `sfmeta/tools`, add it to `sfmeta/ui/menu.py`, and add its page in `sfmeta/ui/pages` (`exports.py` has short examples).

## License

[MIT](LICENSE)
