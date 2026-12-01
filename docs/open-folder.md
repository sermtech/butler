# Open a project's folder (BUILT)

Written 2026-11-06 against HEAD `48f5d4e`. Approved by the owner the same day
(option A plus Copy path). AC-870..AC-874 are in `plan.md`; AC-875..AC-879
stay reserved. Spec-local ids are OF-n.

## 0. The owner's request [OWNER]

2026-11-06: "On the three dots in each name, I want an option to be able to
open the explorer or finder on a Mac at that folder."

## 1. What is true today [READ 2026-11-06]

- A project line's "..." opens `#projPop` (`web/app.js` `projectControls`):
  claude / pi / opencode, Edit project, Set keys, Remove project. A chat row
  has no "..." (only delete).
- `POST /api/terminal` already opens a window on the DAEMON's machine
  (`wt.exe` or Terminal.app). `POST /api/project/{id}/stop` already takes a
  project ROW id and resolves the row itself.
- The page can be on another device (phone, tablet, laptop browser). Whatever
  the daemon opens appears on the daemon's own screen.

## 2. The rule

- **OF-1 Two new items in the project menu**, between Edit project and
  Remove project: "Open in Explorer" (Windows) or "Open in Finder" (macOS),
  and "Copy path".
- **OF-2 The daemon opens it.** `POST /api/project/{id}/open` names a project
  ROW, never a path: the folder is the row's `path`, so a request can only
  open a folder the owner already added. 404 for an unknown id, 400 when the
  path is not a folder (nothing opened), 502 when the opener fails, 200
  `{"opened": path, "app": "Explorer"|"Finder"}` otherwise.
- **OF-3 How.** Windows: `os.startfile(path)` (ShellExecute; raises on
  failure, unlike `explorer.exe`, whose exit code is 1 even on success).
  macOS: `open <path>` with a 10 s timeout and its exit code read. Run through
  `asyncio.to_thread`. Not assigned to the Job Object: the window belongs to
  the owner's desktop, like a terminal (AC-119's reason).
- **OF-4 Owner only.** The route is in `access.OWNER_ONLY`: a paired device
  cannot make windows appear on the owner's screen.
- **OF-5 The word comes from the daemon.** `GET /api/shortcuts` carries
  `folder_app` ("Explorer" or "Finder"), so the page names no operating
  system itself. The success note says where it opened ("Opened in Explorer
  on Butler's computer"), which is the honest answer for a phone.
- **OF-6 Copy path** is page-only: `navigator.clipboard.writeText(row.path)`
  and a short note; a refusal from the browser is shown, not swallowed.

## 3. Out of scope

- Opening a folder on the phone itself (a browser cannot).
- A "..." on chat rows (a chat's folder is its project's).
- Opening subfolders from the file explorer panel.

## 4. Acceptance criteria (promoted to `plan.md`)

- AC-870 -- `POST /api/project/{id}/open` opens the row's own path through
  the platform opener and answers `{opened, app}`.
- AC-871 -- an unknown id is 404 and a row whose folder is gone is 400; the
  opener is never called for either.
- AC-872 -- an opener failure is 502 naming the reason.
- AC-873 -- a paired DEVICE is refused (OWNER_ONLY); the opener is never
  called.
- AC-874 -- `GET /api/shortcuts` carries `folder_app`; the project menu
  offers "Open in <folder_app>" and "Copy path".

## 5. Where it lives

- `daemon/butlerd.py`: `open_folder`, `FOLDER_APP`, `post_project_open`, the
  route, `folder_app` on the shortcuts answer.
- `daemon/access.py`: the OWNER_ONLY entry.
- `web/app.js`: the two menu items in `projectControls`.
- Tests: `test/test_open_folder.py`.
