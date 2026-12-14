# Web UI

Browser interface for BOM uploads, requirement checks, and report review.

## Local server

Run from the repo root:

```bash
python -m bom_scaffold.ui_server          # pass --open to launch your browser
```

The server binds to `127.0.0.1:8765` (`--port` overrides it) using only the Python standard library, runs one job at a time, and saves each run under `runs/` (`--runs-dir` overrides it) with the uploaded file, `request.json`, `status.json`, `run.json`, and `report.html`. Missing DigiKey credentials in `~/.bom-obsolescence.env` won't crash it; failed lookups just appear as issues.

## 3D factory view

Active runs load `factory-scene.js` and `vendor/three.min.js` to draw an isometric 6-stage factory whose conveyor counts mirror live server progress (`done`, `total`, `flagged` from `GET /api/runs/<id>`). Under `prefers-reduced-motion`, it holds a static frame. Without WebGL, you get a plain stage list.

`FactoryScene.mount(host)` returns `{ update(state), destroy() }` (`state` accepts `{ stage, partsDone, partsTotal, flaggedCount }` plus optional `stageNames`, `label`, `status`, and `fraction`).

## Offline mock mode

Open `ui/index.html` directly from disk to preview the UI with simulated data from `mock-data.js`.
