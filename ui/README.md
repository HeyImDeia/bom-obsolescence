# UI

Front-end for the BOM obsolescence tool: BOM submission, assessment context (requirements) and results/report display.

## Running it

From the repository root, after the setup in the [main README](../README.md):

```
python -m bom_scaffold.ui_server          # add --open to open the browser
```

Then open <http://127.0.0.1:8765/>. The server uses only the Python standard
library and listens on this computer only (`--port` changes the port). Upload a
BOM (CSV, TSV, XLSX, XLSM, XLS, XLSB or ODS, up to 10 MB), add requirements and
notes if you like, and run it: `coordinate_bom` checks each part at DigiKey in
the background, the page asks for progress every 2 seconds, then shows the real
`RunResult` and links the HTML report. Runs go one at a time.

Each run is kept in its own folder under `runs/` (ignored by git; `--runs-dir`
chooses another folder) with the uploaded BOM, `request.json`, `status.json`,
`run.json` and `report.html`. **Saved runs** lists them and reopens any
finished one. A run the server was stopped during is marked interrupted.

DigiKey credentials come from `~/.bom-obsolescence.env` like every other
client. Without them the run still finishes, with each lookup reported as failed.

## Loading scene

While a run is shown, `factory-scene.js` draws a small isometric parts factory with
three.js (`vendor/three.min.js`, loaded only then; see `vendor/README.txt`). Its six
floor areas are the run's six stages. The camera shows them in order, 1 to 6 and back
to 1, holding each for 8 seconds; the text on top gives the run's real progress. The
parts on the belts, the lines left in the hopper, the sorted trays and the
replacements placed by the arm follow the counts the server reports (`done`, `total`,
`flagged` on `GET /api/runs/<id>`). Under reduced motion it shows a still picture of
the step the run is on (`current_stage`) and cuts when that changes. Without WebGL
the plain stage list is shown instead.

`FactoryScene.mount(host)` returns `{ update(state), destroy() }`, where `state` is
`{ stage, partsDone, partsTotal, flaggedCount }` plus optional `stageNames`, `label`
(shown while there is no stage), `status` and `fraction` for the text on top. `destroy()` frees the WebGL context.

## Mock mode

Opened without the server (for example `ui/index.html` as a file), the page
works as the front-end prototype did: the file stays in the browser, the run is
simulated and the results are the invented data in `mock-data.js`, shaped like
`RunResult` (see [contracts](../docs/contracts.md) and [`contracts.py`](../bom_scaffold/contracts.py)).
