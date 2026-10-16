# Public BOM corpus

Nineteen real BOMs from open-source hardware projects, plus the AMSAT CubeSatSim
assembly BOM, copied unchanged and kept here so the flexible-ingestion measures
(`.scratch/flexible-ingestion/spec.md`) run on realistic files.
`scripts/corpus_measures.py` prints the measures and `tests/test_public_corpus.py`
guards them. Each file was downloaded from the commit shown (2026-10-10, except
the CubeSatSim assembly BOM on 2026-10-12); every licence allows redistribution,
and the share-alike and attribution licences are met by this table and by keeping
the files unchanged.

The corpus is read **stratified**. Every file carries a shape — what it gives the
identity to work with, read from its accepted columns — and the measures are reported
per shape, so one file cannot stand for the whole corpus:

| Shape | Files |
|---|---|
| part number and manufacturer columns | 11: chipwhisperer, cubesatsim, glasgow, libresolar-bms, libresolar-mppt, limesdr-mini, limesdr-usb, mch2022, open-book-c1, thunderscope, ubertooth |
| part-number column, no manufacturer | 2: olimex-a20-lime2, olimex-esp32-poe |
| no part-number column, candidates recovered | 4: hackrf, odrive, pocketbeagle, vesc |
| no identifier source | 3: buspirate5-flash-sop, buspirate5-ir-toy-v3, open-book-c2-jlcpcb |

A shape is a property of the columns, not of whether the part numbers are real: the
two olimex files keep Eagle footprint and symbol names in their part-number column,
accept no manufacturer column, and resolve nothing. The shape says which files depend
on a lookup; whether the candidates are real orderable codes is what a lookup measures
(`scripts/corpus_lookup_measure.py`, `tests/test_lookup_confirmed_identity.py`).

| File | Project | Source (repository @ commit, path) | Licence | What it shows |
|---|---|---|---|---|
| `buspirate5-flash-sop-bom.csv` | Bus Pirate 5 flash adapter | [DangerousPrototypes/BusPirate5-hardware](https://github.com/DangerousPrototypes/BusPirate5-hardware) @ `acb9cd667ce6`, `adapter-flash-sop-1REV3/flash-sop-rev3.csv` | MIT | KiCad export with values only, no part numbers |
| `buspirate5-ir-toy-v3-bom.csv` | Bus Pirate 5 IR Toy adapter | same repository and commit, `adapter-ir-toy-3REV3/bp5-ir-toy-v3-rev3.csv` | MIT | KiCad export, values only |
| `chipwhisperer-openadc-bom.xlsx` | ChipWhisperer OpenADC | [newaetech/chipwhisperer](https://github.com/newaetech/chipwhisperer) @ `02d13361f9b9`, `openadc/pcb/bom/bom-openadc-nov28.xlsx` | Apache-2.0 | Two sheets; `Part No.` / `Manuf.` headers; Digi-Key numbers in the part-number column |
| `cubesatsim-main-v2.1.0-bom.xls` | AMSAT CubeSatSim Main v2.1.0 | [alanbjohnston/CubeSatSim](https://github.com/alanbjohnston/CubeSatSim) @ `483b5ddc4ba6`, `hardware/v2.1/CubeSatSim Main v2.1.0 BOM.xls` | GPL-3.0 | The only file with a real `Manufacturer` + `*Mfg Part #` pair; its 7 lines resolve with no lookup |
| `glasgow-revc2-bom.csv` | Glasgow Interface Explorer revC2 | [GlasgowEmbedded/glasgow](https://github.com/GlasgowEmbedded/glasgow) @ `e3e4bc46b29a`, `hardware/boards/glasgow/revC2/output/bom.csv` | 0BSD | KiCad export with `MPN` / `Mfg` fields |
| `hackrf-jellybean-bom.ods` | HackRF Jellybean | [greatscottgadgets/hackrf](https://github.com/greatscottgadgets/hackrf) @ `468c5d93b660`, `hardware/jellybean/jellybean_BOM.ods` | GPL-2.0 | Part numbers under an unnamed column; `DigiKey PN` |
| `libresolar-bms-8s50-ic-bom.csv` | LibreSolar BMS 8S50 IC | [LibreSolar/bms-8s50-ic](https://github.com/LibreSolar/bms-8s50-ic) @ `390485867320`, `build/bms-8s50-ic_bom.csv` | CC-BY-SA-4.0 | KiCad export, `Manufacturer` / `PartNumber`, half-filled |
| `libresolar-mppt-2420-hc-bom.csv` | LibreSolar MPPT 2420 HC | [LibreSolar/mppt-2420-hc](https://github.com/LibreSolar/mppt-2420-hc) @ `b1c11fee826d`, `build/mppt-2420-hc_bom_(hv_supply,can).csv` | CERN-OHL-W-2.0 | Manufacturer `any` for generic parts |
| `limesdr-mini-1v3-bom.xls` | LimeSDR Mini 1v3 | [myriadrf/LimeSDR-Mini](https://github.com/myriadrf/LimeSDR-Mini) @ `ade9b0663994`, `hardware/1v3/Project Outputs for LimeSDR_Mini_1v3/BOM/LimeSDR_Mini_1v3_BOMr0.xls` | CC-BY-3.0 | Altium export, numbered headers (`Manufacturer Part Number 1`, `Supplier 1`) |
| `limesdr-usb-1v4-bom.xls` | LimeSDR USB 1v4 | [myriadrf/LimeSDR-USB](https://github.com/myriadrf/LimeSDR-USB) @ `c6ea7cea27b9`, `hardware/plug/1v4/Project Outputs for LimeSDR-USB_1v4_LMS031pad/BOM/LimeSDR-USB_1v4_BOMr7.xls` | CC-BY-3.0 | Altium export, numbered headers |
| `mch2022-badge-bom.csv` | MCH2022 badge | [badgeteam/mch2022-badge-hardware](https://github.com/badgeteam/mch2022-badge-hardware) @ `9ca74d1f57c6`, `mch2022.csv` | CERN-OHL-P-2.0 | Wide KiCad export, repeated headers (`MANUFACTURER` / `Manufacturer`, `MPN` / `MP`) |
| `odrive-v3.4-24v-bom.csv` | ODrive v3.4 (24 V) | [madcowswe/ODriveHardware](https://github.com/madcowswe/ODriveHardware) @ `079f30ac58f1`, `v3/v3.4docs/BOM_v3.4_24V.csv` | MIT | Altium export, part numbers under `LibRef`, Latin-1 encoding |
| `olimex-a20-lime2-rev-m-bom.ods` | Olimex A20-OLinuXino-LIME2 rev M | [OLIMEX/OLINUXINO](https://github.com/OLIMEX/OLINUXINO) @ `a8672538a650`, `HARDWARE/A20-OLinuXino-LIME2/1. Latest hardware revision/A20-OLinuXino-Lime2_Rev_M_BOM.ods` | CC-BY-SA-3.0-US | Eagle export, part names in `Value` |
| `olimex-esp32-poe-rev-l-bom.ods` | Olimex ESP32-PoE rev L | [OLIMEX/ESP32-POE](https://github.com/OLIMEX/ESP32-POE) @ `deb38a377d50`, `HARDWARE/ESP32-PoE-hardware-revision-L/ESP32-PoE_Rev_L-BOM(WROVER).ods` | Apache-2.0 | Value and part number mixed in `Designation` |
| `open-book-c1-bom.csv` | The Open Book C1 | [joeycastillo/The-Open-Book](https://github.com/joeycastillo/The-Open-Book) @ `6bb483f92e58`, `OSO-BOOK-C1/1-click-bom.csv` | CC-BY-SA-4.0 | 1-click BOM with many distributor columns |
| `open-book-c2-jlcpcb-bom.csv` | The Open Book C2 e-paper driver | same repository and commit, `Fabrication Files/Castellated E-Paper Driver/OSO-BOOK-C2-03 (JLCPCB)/OSO-BOOK-C2-03-BOM.csv` | CC-BY-SA-4.0 | JLCPCB layout, part numbers only in `Comment` / description |
| `pocketbeagle-bom.csv` | PocketBeagle | [beagleboard/pocketbeagle](https://github.com/beagleboard/pocketbeagle) @ `d793a63f48dd`, `PocketBeagle_BOM.csv` | CC-BY-4.0 | `Manufacturer/MPN` in one column |
| `thunderscope-rev5.3-usb4-bom.csv` | ThunderScope rev 5.3 USB4 | [EEVengers/ThunderScope](https://github.com/EEVengers/ThunderScope) @ `eb0c0b580fe2`, `Hardware/Thunderscope_Rev5.3/Outputs/TS-USB4 Assembly/Thunderscope_Rev5.3_TS-USB4_MP_BOM.csv` | CERN-OHL-P-2.0 | Substitution policy column |
| `ubertooth-zero-bom.csv` | Ubertooth Zero | [greatscottgadgets/ubertooth](https://github.com/greatscottgadgets/ubertooth) @ `c9dfdbd76a95`, `hardware/ubertooth-zero/ubertooth-zero-bom.csv` | GPL-2.0 | Headers with line breaks; Supplier vs Manufacturer |
| `vesc-bldc-4.12-bom.ods` | VESC 4.12 | [vedderb/bldc-hardware](https://github.com/vedderb/bldc-hardware) @ `f1c65014d0ca`, `design/BLDC4.12_BOM.ods` | CC-BY-SA-4.0 | Distributor order numbers only |

Spreadsheet files need `openpyxl` and `python-calamine`; the corpus test is
skipped without them.

The three measures above are offline. Measure 4, lookup-confirmed identity, needs a
network lookup and is measured on purpose elsewhere: `scripts/corpus_lookup_measure.py`
(lists the part numbers and calls nobody unless passed `--live`) and
`tests/test_lookup_confirmed_identity.py` (the recorded and constructed DigiKey
fixtures in `tests/fixtures/digikey/`).
