# Evidence Researcher benchmark

- qwen: 68 of 68 answers carry no probabilities; the quote floor and the close-category rule are replayed on the other answers only.

## Real notices

23 labelled notices, 23 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| qwen | 2 | 46 | 37 of 46 (80%) | 0 | 12 | 21 of 45 (47%) | 1 | 0 |

### qwen

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 6 | 6 |
| end_of_life | 12 | 0 | 0 | 0 |
| end_of_life/unclear | 0 | 0 | 0 | 2 |
| routine_change/design_or_part_change | 0 | 2 | 0 | 0 |
| routine_change/unclear | 0 | 0 | 4 | 2 |
| design_or_part_change | 0 | 7 | 1 | 2 |
| design_or_part_change/routine_change | 0 | 0 | 2 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 12.
- Flips across runs: 1 notices.
  - PCN_445_Part_Number_Change: design_or_part_change / routine_change
- End-of-life results on a notice that does not name the part: 2 (run 1 PD24134X for NCP176AMX300TCG, run 2 PD24134X for NCP176AMX300TCG).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| generic | 28 | 23 of 28 (82%) | 0 | 6 | 11 of 27 (41%) |
| microchip | 8 | 6 of 8 (75%) | 0 | 2 | 4 of 8 (50%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 2 | 4 of 4 (100%) |
| ti_pcn | 6 | 4 of 6 (67%) | 0 | 2 | 2 of 6 (33%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Infineon Technologies | 4 | 2 of 4 (50%) | 0 | 2 | 0 of 4 (0%) |
| NXP USA Inc. | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |
| STMicroelectronics | 6 | 4 of 6 (67%) | 0 | 2 | 5 of 5 (100%) |
| TDK | 4 | 3 of 4 (75%) | 0 | 2 | 1 of 4 (25%) |
| Microchip Technology | 10 | 8 of 10 (80%) | 0 | 2 | 5 of 10 (50%) |
| Texas Instruments | 10 | 8 of 10 (80%) | 0 | 4 | 6 of 10 (60%) |
| onsemi | 4 | 4 of 4 (100%) | 0 | 0 | 0 of 4 (0%) |
| Vishay Siliconix | 6 | 6 of 6 (100%) | 0 | 0 | 2 of 6 (33%) |

### Paired disagreements

A notice is right for a model when its final category is acceptable in every run. Only notices both models were scored on are compared.

### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | qwen | 46 | 0 | 0 | 37 -> 37 | 0 -> 0 | 12 -> 12 | 21 of 45 -> 21 of 45 |
| quote_floor 0.3 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 46 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 46 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |


## Synthetic notices (never part of an accuracy figure)

11 labelled notices, 11 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| qwen | 2 | 22 | 16 of 22 (73%) | 0 | 4 | 11 of 22 (50%) | 0 | 0 |

### qwen

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 2 | 0 |
| design_or_part_change | 0 | 4 | 2 | 0 |
| end_of_life | 10 | 0 | 0 | 4 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 4.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 0 (none).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| ti_pcn | 6 | 6 of 6 (100%) | 0 | 0 | 4 of 6 (67%) |
| generic | 14 | 10 of 14 (71%) | 0 | 2 | 5 of 14 (36%) |
| ti_pdn | 2 | 0 of 2 (0%) | 0 | 2 | 2 of 2 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Texas Instruments | 10 | 8 of 10 (80%) | 0 | 2 | 8 of 10 (80%) |
| onsemi | 4 | 4 of 4 (100%) | 0 | 0 | 0 of 4 (0%) |
| Infineon Technologies | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |
| NXP USA Inc. | 2 | 0 of 2 (0%) | 0 | 2 | 1 of 2 (50%) |
| Vishay Siliconix | 2 | 0 of 2 (0%) | 0 | 0 | 0 of 2 (0%) |
| STMicroelectronics | 2 | 2 of 2 (100%) | 0 | 0 | 0 of 2 (0%) |

### Paired disagreements

A notice is right for a model when its final category is acceptable in every run. Only notices both models were scored on are compared.

### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | qwen | 22 | 0 | 0 | 16 -> 16 | 0 -> 0 | 4 -> 4 | 11 of 22 -> 11 of 22 |
| quote_floor 0.3 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |


## Parts

Reference: the oracle pass, 6 parts.

| runner | runs | parts | same label and risk as the reference | flips | errors | issues per part | seconds per part | model calls per part |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| qwen | 2 | 6 | 10 of 12 (83%) | 0 | 0 | 15.1 | 14.8 | 3.1 |

- qwen, run 1, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
- qwen, run 2, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
