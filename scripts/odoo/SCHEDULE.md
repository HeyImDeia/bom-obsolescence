# Weekly Odoo re-check

`python -m scripts.odoo_sync --all-active` checks every active bill of materials in Odoo and writes the findings back, the same way `--bom ID` does. Archived BOMs and BOMs without lines are skipped. If one BOM fails, the others are still checked and the command exits with 1 at the end.

Each part whose risk went up since the last check is marked `[WORSE]` in the output, and the last line counts them:

```
BOM 1 (OBS-DEMO): run 20261012-070001-ab12 complete; 5 products updated (3 Low, 2 High).
  LM3914 driver: Low -> High  [WORSE]
Checked 1 BOM(s), 0 failed, 1 part(s) got worse.
```

## The switch

The re-check is **off** until you turn it on in `~/.bom-obsolescence.env`:

```
ODOO_SCHEDULED_RECHECK=true
```

While it is off, `--all-active` (and so the schedule) only prints "Scheduled re-check is off" and checks nothing. Set it back to `false` to pause the schedule without uninstalling it. Checking one BOM with `--bom ID` or `--flagged` is not affected.

Run it on the machine that hosts the app, where `~/.bom-obsolescence.env` already holds the Odoo and DigiKey settings. Without DigiKey every part comes back `Unknown`.

## macOS (launchd)

`com.example.bom-obsolescence.recheck.plist` runs it every Monday at 07:00.

1. Copy it and replace the three `REPLACE_ME` paths: the virtual environment's `python`, this repository, and your home folder for the log.

   ```sh
   cp scripts/odoo/com.example.bom-obsolescence.recheck.plist ~/Library/LaunchAgents/
   open -e ~/Library/LaunchAgents/com.example.bom-obsolescence.recheck.plist
   plutil -lint ~/Library/LaunchAgents/com.example.bom-obsolescence.recheck.plist
   ```

2. Turn it on, and run it once now to test:

   ```sh
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.example.bom-obsolescence.recheck.plist
   launchctl kickstart gui/$(id -u)/com.example.bom-obsolescence.recheck
   ```

3. Read the log:

   ```sh
   tail -n 50 ~/Library/Logs/bom-obsolescence-recheck.log
   grep -E "WORSE|FAILED" ~/Library/Logs/bom-obsolescence-recheck.log
   ```

To turn it off:

```sh
launchctl bootout gui/$(id -u)/com.example.bom-obsolescence.recheck
rm ~/Library/LaunchAgents/com.example.bom-obsolescence.recheck.plist
```

The Mac has to be awake at 07:00. If it was asleep, launchd runs the job when it wakes.

## Linux (cron)

`crontab -e`, then add (with your own paths):

```
0 7 * * 1  cd /path/to/bom-obsolescence && /path/to/venv/bin/python -m scripts.odoo_sync --all-active >> ~/bom-obsolescence-recheck.log 2>&1
```
