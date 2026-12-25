# Changes

## Version 3 (December 2026)

The whole app was rebuilt. Every old tool is still here, with the same options, and old Consumer Keys still work.

**Fixed**
- Login: in your normal browser instead of a small window inside the app, so passkeys and security keys work. Salesforce now asks admins for them
- Login: checks the answer really belongs to this login, and works with new External Client Apps. An ended login is renewed by itself
- Reports: work again in orgs with the new identity check. Two reports with the same name no longer overwrite each other, and cut reports are named
- Picklists: inactive values and global value sets are read correctly
- Fields: descriptions and Track History come from the right place. The master object and field types are correct
- Field usage: checks more places, understands custom objects, and says "Nothing found" instead of "not used"
- SOQL: all columns stay, also when the first record has an empty parent. Text with "from", ";" or "--" inside works
- SF Switch: triggers are changed all together or not at all, with your newest code. Each item is read again after the change, so "done" means done
- Files: long names keep their ending, large files no longer fill the memory, half downloads are never kept
- Large orgs: every list is read to the end
- A stopped or failed export leaves no half file. A file that is open in Excel is saved as "name (2)"
- Problems in the app are shown, not hidden

**New tools**
- Permissions, Automation List, Org Health, Setup Changes, package.xml Maker, Compare Orgs, Backup and Restore

**New in the old tools**
- Fields and Metadata: data sensitivity, compliance, data owner, index, page setup
- SF Switch: a list of the changes before they happen, undo for the last change, and a typed word in production
- SOQL: history, examples, format, details of a row, Tooling API
- Reports: keep the folders in the ZIP
- Stop works everywhere, also in the middle of a download

**Design**
- The look of the web version: black by default, light if you want
- The top bar is red in production and green in a sandbox
- Fits small laptops, large screens and Windows scaling. You can use other pages while an export runs

**Inside**
- The code is in folders by task, with automatic tests
- Removed: pywebview, simple-salesforce, psutil
- `dist` is no longer in Git. `build.bat` makes the exe
