# nextcloud-tasks-obsidian
THIS IS AN ENTIRELY VIBECODED PROJECT. 

This project was entirely coded by claude code to fill a particular need in my particular ecosystem, if you find it useful, feel free to use under the MIT license as you see fit, but please use at your own risk, an early build did end up removing my tasks from nextcloud, it has since been fixed, but there is very little testing other than on my particular  setup. 

The goal was to link nextcloud tasks and my obdidian vault in order to link tasks into my vault in a way that I can still see and use tasks in other applications like (tasks on android and planify across other pcs, or nextcloud in a browser). 

Two-way sync between **Nextcloud Tasks** (CalDAV `VTODO`, the same tasks Planify, Tasks.org, DAVx⁵, Thunderbird and the Nextcloud Tasks app use) and an **Obsidian** vault.

- Every task becomes a note (`Tasks/Call vet.md`) with the task fields in frontmatter and the description as the body.
- Tasks show up in your daily notes through an [Obsidian Bases](https://help.obsidian.md/bases) view: on the day each task was **created** and on the day it was **completed**. No community plugins needed.
- Edit in either place: tick `done` in Obsidian, rename a note, change `due`, move it to another `list`, or create a new note with `type: task`. It all syncs back to Nextcloud.

It runs as one small service (Docker) next to your vault, for example on a home server that syncs the vault to your devices with Syncthing. Only that one service writes task files, so devices never fight over them.

```
Phone / desktop task apps ──► Nextcloud (CalDAV)
                                   ▲  │ poll every 60 s (one request when nothing changed)
                       edits ~10 s │  ▼
                    nextcloud-tasks-obsidian  ──►  vault/Tasks/*.md  ──Syncthing──► devices
```

## A task note

```markdown
---
type: task
done: false
list: Personal
created: 2026-12-13
completed:
due: 2026-12-15T14:00
priority: high
labels:
- farm
parent: '[[Barn project]]'
nc_uid: 3f9a2c1e-...
---
Ask about the booster shots.
```

| Property | Nextcloud field | Notes |
|---|---|---|
| file name | `SUMMARY` | Renaming the note renames the task. Characters not allowed in file names become `-`. |
| `done` | `STATUS` / `COMPLETED` | |
| `completed` | `COMPLETED` | Set automatically when you tick `done`; converted to your `TZ`. |
| `created` | `CREATED` | Read-only. |
| `due` | `DUE` | `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`. |
| `priority` | `PRIORITY` | `high` / `medium` / `low`. |
| `labels` | `CATEGORIES` | |
| `parent` | `RELATED-TO` | Link to the parent task's note. |
| `list` | the task list (calendar) | Changing it moves the task to that list. |
| body | `DESCRIPTION` | |
| `nc_uid` | `UID` | Managed by the sync; do not edit. |

Any other properties you add (`topics`, links, …) are left alone. Properties the sync does not map (alarms, sort order, other clients' extensions) are preserved on the Nextcloud side.

## Setup

1. **Create an app password** in Nextcloud: *Settings → Security → Devices & sessions → Create new app password*.
2. **Run the container.**
   - *Unraid:* add `unraid/nextcloud-tasks-obsidian.xml` as a template (copy it to `/boot/config/plugins/dockerMan/templates-user/`), then fill in the vault path, URL, user and app password.
   - *Compose:* copy `.env.example` to `.env`, fill it in, set the vault path in `docker-compose.yml`, then run `docker compose up -d`.
   - The container must be able to write to the vault as the same user Syncthing uses (Unraid default `99:100`).
3. **Try it safely first:** run with `DRY_RUN=true` (or `docker run ... nctasks --once --dry-run`). It logs what it would change and writes nothing.
4. **Set up Obsidian** with one command (details in [Obsidian setup](#obsidian-setup)):
   ```bash
   docker run --rm -v "/path/to/your/vault:/vault" --entrypoint nctasks-setup \
     ghcr.io/sdgvet/nextcloud-tasks-obsidian:latest /vault --backfill
   ```
   Then reload Obsidian so it picks up the new property types.
5. **Syncthing:** add `*.nctmp` to `.stignore` on the server's copy so the sync's short-lived temp files are never transferred.

## Obsidian setup

`nctasks-setup` installs everything the Obsidian side needs. It reads your **Daily notes** settings (*Settings → Daily notes*) to find the template and the folder:

| What | Where |
|---|---|
| `Tasks.base` with the views *Created this day*, *Completed this day*, *Open*, *All tasks* | vault root, or `--base-dir Meta` |
| Property types: `done` as a checkbox, `created`/`completed` as dates, `labels` as a list | `.obsidian/types.json` |
| A `## Tasks` section embedding the two "this day" views | your daily-note template |
| The same section in existing daily notes | only with `--backfill` |

It never overwrites anything: an existing `Tasks.base` is left alone, your own property types win, and notes that already embed the views are skipped, so it is safe to run again. Use `--dry-run` to preview. It is also available without Docker: `pip install git+https://github.com/SDGVET/nextcloud-tasks-obsidian` and then run `nctasks-setup /path/to/vault`.

To do it by hand, copy the three files in [`nctasks/obsidian/`](nctasks/obsidian/): put `Tasks.base` anywhere in the vault, add `daily-note-section.md` to your daily template, and set the property types from `types.json` under *Settings → Properties*.

**Creating tasks in Obsidian:** any note in the tasks folder with `type: task` becomes a task. If you use [Templater](https://github.com/SilentVoid13/Templater), copy [`Templater - New task.md`](nctasks/obsidian/) into your templates folder and set `folder` at the top to your `TASKS_DIR`. It asks for the title, the list (picked from lists already in use), the due date and the priority, stamps the created date, then files the note. Bind it to a hotkey under *Templater → Template hotkeys*. Avoid Templater's folder templates for the tasks folder: they can fire on notes the sync creates.

The views match a task's `created` / `completed` date against the daily note's file name, so this works when daily notes are named `YYYY-MM-DD`. For other formats, edit the filters in `Tasks.base`.

You can tick `done` right in the table. The change reaches Nextcloud about 10 seconds after Syncthing delivers it to the server.

## Configuration

All configuration uses environment variables. See [`.env.example`](.env.example).

| Variable | Default | |
|---|---|---|
| `NC_URL`, `NC_USER`, `NC_APP_PASSWORD` | required | |
| `VAULT_PATH` | required (`/vault` in the image) | |
| `TASKS_DIR` | `Tasks` | Folder inside the vault. Subfolders are fine. Changing it later moves the existing notes into the new folder. |
| `POLL_INTERVAL` | `60` | Seconds between Nextcloud checks. |
| `DEBOUNCE_SECONDS` | `10` | Quiet time after a note changes before pushing it. |
| `DEFAULT_LIST` | first list | Where new notes without `list:` go. |
| `TZ` | `UTC` | Decides which day a completion belongs to. |
| `PROPAGATE_DELETES` | `true` | If `false`, deleting a note restores it instead of deleting the task. |
| `EXCLUDE_LISTS` | none | Comma-separated list names to leave out. |
| `INCLUDE_DECK` | `false` | Nextcloud Deck boards appear as task lists; they are skipped unless this is `true`. |
| `MAX_DELETES` | `10` | Deletion-burst limit per cycle (or 20% of tasks if higher). Above it, nothing is deleted on either side and an error is logged. |
| `ALLOW_MASS_DELETE` | `false` | Set for one run to let an intended large delete through. |
| `DRY_RUN` | `false` | |
| `STATE_DB` | `/data/state.db` | Keep it on persistent storage. |

## How it works

- **Polling cost:** each cycle sends one `PROPFIND` that returns every list's CTag. A list is re-read only if its CTag changed, and then only tasks whose ETag changed are downloaded. Idle cycles are a single small request.
- **Obsidian → Nextcloud:** a file watcher notices note changes, waits `DEBOUNCE_SECONDS`, and pushes. Writes use `If-Match` ETags, so a newer edit made on the server is never overwritten blindly.
- **Three-way merge:** the last-synced version of every task is kept in SQLite. When both sides changed, fields changed on only one side are combined. If both sides changed the same field, the more recent edit wins and a warning is logged.
- **Syncthing conflicts:** editing a note on a device while the server rewrites it (e.g. right after creating a task) makes Syncthing keep a `.sync-conflict-…` copy. The sync merges the copy's changes into the real note (the real note wins where both changed the same field) and deletes the copy, so it never turns into a duplicate task.
- **Deletes:** deleting a task on either side deletes it on the other. Nextcloud keeps deleted tasks in its trash bin for 30 days. If one side deleted a task that the other side edited, the task is kept.
- **Safety:** a burst of deletions larger than `MAX_DELETES` (for example a wrong vault path, or a folder that was moved or emptied) is refused rather than copied to the other side. If Nextcloud returns no task lists at all (outage, bad credentials), the cycle is skipped rather than treated as "everything deleted". Notes are written through a temp file plus rename.

## Limitations

- When a title changes in Nextcloud, the note is renamed, but links to the old name elsewhere in the vault are not updated. Obsidian only updates links for renames it does itself.
- `completed` is stored as a date; the exact completion time stays in Nextcloud.
- Recurring tasks (`RRULE`) sync as single tasks.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e .[test]
.venv/bin/pytest
```

## License

MIT
