three.min.js is three.js r186 (npm three@0.186.1), MIT licence (notice at the end of the file), cut down to the
pieces factory-scene.js uses and bundled as a classic script that sets window.THREE, so the page still has no
build step and works when opened as a file. factory-scene.js loads it only when a run is shown.

To rebuild it after changing three-entry.js (from this folder, in any scratch directory with npm):
  npm i three@0.186.1 esbuild@0.28.2
  npx esbuild three-entry.js --bundle --minify --format=iife --global-name=THREE --target=es2020 --legal-comments=eof --outfile=three.min.js

chart.umd.min.js is Chart.js v4.4.9 (npm chart.js@4.4.9, file dist/chart.umd.js, already minified), MIT licence
(notice at the top of the file). It sets window.Chart. app.js loads it only when the dashboard opens; dashboard.js
falls back to plain HTML bars without it. To update: npm pack chart.js@<version> and copy package/dist/chart.umd.js here.
