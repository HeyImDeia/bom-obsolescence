# Evidence Researcher benchmark

- qwen: 68 of 68 answers carry no probabilities; the quote floor and the close-category rule are replayed on the other answers only.
- qwen-rerun: 68 of 68 answers carry no probabilities; the quote floor and the close-category rule are replayed on the other answers only.

## Real notices

23 labelled notices, 23 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 46 | 34 of 46 (74%) | 0 | 14 | 30 of 42 (71%) | 0 | 0 |
| qwen | 2 | 46 | 38 of 46 (83%) | 0 | 12 | 22 of 45 (49%) | 0 | 0 |
| qwen-rerun | 2 | 46 | 37 of 46 (80%) | 0 | 12 | 21 of 45 (47%) | 1 | 0 |

### nimble

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 6 | 6 |
| end_of_life | 10 | 0 | 0 | 2 |
| end_of_life/unclear | 2 | 0 | 0 | 0 |
| routine_change/design_or_part_change | 0 | 0 | 2 | 0 |
| routine_change/unclear | 0 | 0 | 4 | 2 |
| design_or_part_change | 0 | 6 | 0 | 4 |
| design_or_part_change/routine_change | 0 | 2 | 0 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 12, quote_unverified 2.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 2 (run 1 PD24134X for NCP176AMX300TCG, run 2 PD24134X for NCP176AMX300TCG).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| generic | 28 | 22 of 28 (79%) | 0 | 6 | 16 of 26 (62%) |
| microchip | 8 | 4 of 8 (50%) | 0 | 4 | 6 of 6 (100%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 2 | 2 of 4 (50%) |
| ti_pcn | 6 | 4 of 6 (67%) | 0 | 2 | 6 of 6 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Infineon Technologies | 4 | 2 of 4 (50%) | 0 | 2 | 2 of 4 (50%) |
| NXP USA Inc. | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |
| STMicroelectronics | 6 | 4 of 6 (67%) | 0 | 2 | 2 of 4 (50%) |
| TDK | 4 | 4 of 4 (100%) | 0 | 0 | 2 of 4 (50%) |
| Microchip Technology | 10 | 6 of 10 (60%) | 0 | 4 | 6 of 8 (75%) |
| Texas Instruments | 10 | 8 of 10 (80%) | 0 | 4 | 8 of 10 (80%) |
| onsemi | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| Vishay Siliconix | 6 | 4 of 6 (67%) | 0 | 2 | 4 of 6 (67%) |

### qwen

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 6 | 6 |
| end_of_life | 12 | 0 | 0 | 0 |
| end_of_life/unclear | 0 | 0 | 0 | 2 |
| routine_change/design_or_part_change | 0 | 2 | 0 | 0 |
| routine_change/unclear | 0 | 0 | 4 | 2 |
| design_or_part_change | 0 | 8 | 0 | 2 |
| design_or_part_change/routine_change | 0 | 0 | 2 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 12.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 2 (run 1 PD24134X for NCP176AMX300TCG, run 2 PD24134X for NCP176AMX300TCG).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| generic | 28 | 24 of 28 (86%) | 0 | 6 | 12 of 27 (44%) |
| microchip | 8 | 6 of 8 (75%) | 0 | 2 | 4 of 8 (50%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 2 | 4 of 4 (100%) |
| ti_pcn | 6 | 4 of 6 (67%) | 0 | 2 | 2 of 6 (33%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Infineon Technologies | 4 | 2 of 4 (50%) | 0 | 2 | 0 of 4 (0%) |
| NXP USA Inc. | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |
| STMicroelectronics | 6 | 4 of 6 (67%) | 0 | 2 | 5 of 5 (100%) |
| TDK | 4 | 4 of 4 (100%) | 0 | 2 | 2 of 4 (50%) |
| Microchip Technology | 10 | 8 of 10 (80%) | 0 | 2 | 5 of 10 (50%) |
| Texas Instruments | 10 | 8 of 10 (80%) | 0 | 4 | 6 of 10 (60%) |
| onsemi | 4 | 4 of 4 (100%) | 0 | 0 | 0 of 4 (0%) |
| Vishay Siliconix | 6 | 6 of 6 (100%) | 0 | 0 | 2 of 6 (33%) |

### qwen-rerun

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

nimble against qwen: both right 17, neither 4.
- Only nimble right (0): none
- Only qwen right (2): PTN-SIL-015-2026-REV-0, SYST-02AMFX809

nimble against qwen-rerun: both right 16, neither 4.
- Only nimble right (1): PCN_445_Part_Number_Change
- Only qwen-rerun right (2): PTN-SIL-015-2026-REV-0, SYST-02AMFX809

qwen against qwen-rerun: both right 18, neither 4.
- Only qwen right (1): PCN_445_Part_Number_Change
- Only qwen-rerun right (0): none

### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | nimble | 46 | 0 | 0 | 34 -> 34 | 0 -> 0 | 14 -> 14 | 30 of 42 -> 30 of 42 |
| quote_floor 0.3 | nimble | 46 | 0 | 0 | 34 -> 34 | 0 -> 0 | 14 -> 14 | 30 of 42 -> 30 of 42 |
| quote_floor 0.5 | nimble | 46 | 0 | 4 | 34 -> 30 | 0 -> 0 | 14 -> 18 | 30 of 42 -> 26 of 38 |
| quote_floor 0.7 | nimble | 46 | 0 | 10 | 34 -> 24 | 0 -> 0 | 14 -> 24 | 30 of 42 -> 20 of 30 |
| quote_floor 0.9 | nimble | 46 | 0 | 18 | 34 -> 16 | 0 -> 0 | 14 -> 32 | 30 of 42 -> 16 of 22 |
| close_category 0.05 | nimble | 46 | 0 | 0 | 34 -> 34 | 0 -> 0 | 14 -> 14 | 30 of 42 -> 30 of 42 |
| close_category 0.1 | nimble | 46 | 0 | 0 | 34 -> 34 | 0 -> 0 | 14 -> 14 | 30 of 42 -> 30 of 42 |
| routine_without_quote | qwen | 46 | 0 | 0 | 38 -> 38 | 0 -> 0 | 12 -> 12 | 22 of 45 -> 22 of 45 |
| quote_floor 0.3 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 46 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 46 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| routine_without_quote | qwen-rerun | 46 | 0 | 0 | 37 -> 37 | 0 -> 0 | 12 -> 12 | 21 of 45 -> 21 of 45 |
| quote_floor 0.3 | qwen-rerun | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen-rerun | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen-rerun | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen-rerun | 1 | 45 | 0 | 0 -> 0 | 0 -> 0 | 1 -> 1 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen-rerun | 0 | 46 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen-rerun | 0 | 46 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |

- quote_floor 0.5, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.5, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.5, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.5, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.7, nimble, run 1, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.7, nimble, run 2, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, 925-DISTI42-C4002348: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, IPD-15-9234: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, 925-DISTI42-C4002348: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, IPD-15-9234: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, SYST-12UKED913: design_or_part_change -> unclear

## Synthetic notices (never part of an accuracy figure)

11 labelled notices, 11 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 22 | 20 of 22 (91%) | 0 | 0 | 14 of 22 (64%) | 0 | 0 |
| qwen | 2 | 22 | 16 of 22 (73%) | 0 | 4 | 11 of 22 (50%) | 0 | 0 |
| qwen-rerun | 2 | 22 | 16 of 22 (73%) | 0 | 4 | 11 of 22 (50%) | 0 | 0 |

### nimble

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change |
| --- | --- | --- | --- |
| routine_change | 0 | 0 | 2 |
| design_or_part_change | 0 | 4 | 2 |
| end_of_life | 14 | 0 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: none.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 0 (none).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| ti_pcn | 6 | 6 of 6 (100%) | 0 | 0 | 2 of 6 (33%) |
| generic | 14 | 12 of 14 (86%) | 0 | 0 | 10 of 14 (71%) |
| ti_pdn | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Texas Instruments | 10 | 10 of 10 (100%) | 0 | 0 | 6 of 10 (60%) |
| onsemi | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| Infineon Technologies | 2 | 2 of 2 (100%) | 0 | 0 | 0 of 2 (0%) |
| NXP USA Inc. | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |
| Vishay Siliconix | 2 | 0 of 2 (0%) | 0 | 0 | 0 of 2 (0%) |
| STMicroelectronics | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |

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

### qwen-rerun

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

nimble against qwen: both right 8, neither 1.
- Only nimble right (2): synthetic_planted_start1_PCN20171214001, synthetic_planted_end2_202312017DN
- Only qwen right (0): none

nimble against qwen-rerun: both right 8, neither 1.
- Only nimble right (2): synthetic_planted_start1_PCN20171214001, synthetic_planted_end2_202312017DN
- Only qwen-rerun right (0): none

qwen against qwen-rerun: both right 8, neither 3.
- Only qwen right (0): none
- Only qwen-rerun right (0): none

### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | nimble | 22 | 0 | 0 | 20 -> 20 | 0 -> 0 | 0 -> 0 | 14 of 22 -> 14 of 22 |
| quote_floor 0.3 | nimble | 22 | 0 | 0 | 20 -> 20 | 0 -> 0 | 0 -> 0 | 14 of 22 -> 14 of 22 |
| quote_floor 0.5 | nimble | 22 | 0 | 0 | 20 -> 20 | 0 -> 0 | 0 -> 0 | 14 of 22 -> 14 of 22 |
| quote_floor 0.7 | nimble | 22 | 0 | 4 | 20 -> 16 | 0 -> 0 | 0 -> 4 | 14 of 22 -> 12 of 18 |
| quote_floor 0.9 | nimble | 22 | 0 | 6 | 20 -> 14 | 0 -> 0 | 0 -> 6 | 14 of 22 -> 10 of 16 |
| close_category 0.05 | nimble | 22 | 0 | 0 | 20 -> 20 | 0 -> 0 | 0 -> 0 | 14 of 22 -> 14 of 22 |
| close_category 0.1 | nimble | 22 | 0 | 0 | 20 -> 20 | 0 -> 0 | 0 -> 0 | 14 of 22 -> 14 of 22 |
| routine_without_quote | qwen | 22 | 0 | 0 | 16 -> 16 | 0 -> 0 | 4 -> 4 | 11 of 22 -> 11 of 22 |
| quote_floor 0.3 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| routine_without_quote | qwen-rerun | 22 | 0 | 0 | 16 -> 16 | 0 -> 0 | 4 -> 4 | 11 of 22 -> 11 of 22 |
| quote_floor 0.3 | qwen-rerun | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen-rerun | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen-rerun | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen-rerun | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen-rerun | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen-rerun | 0 | 22 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |

- quote_floor 0.7, nimble, run 1, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start3_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start3_PCN20260326003.1: design_or_part_change -> unclear

## Parts

Reference: the oracle pass, 6 parts.

| runner | runs | parts | same label and risk as the reference | flips | errors | issues per part | seconds per part | model calls per part |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 6 | 12 of 12 (100%) | 0 | 0 | 12.3 | 9.9 | 7.0 |
| qwen | 2 | 6 | 0 of 0 | 0 | 12 | 1.0 | 0.8 | 1.0 |
| qwen-rerun | 2 | 6 | 10 of 12 (83%) | 0 | 0 | 15.1 | 14.8 | 3.1 |

- qwen, run 1, LM386N-1/NOPB: failed with evidence_researcher_transport_failed
- qwen, run 1, LM3914N-1/NOPB: failed with evidence_researcher_transport_failed
- qwen, run 1, NE555P: failed with evidence_researcher_transport_failed
- qwen, run 1, PIC16F84A-04/P: failed with evidence_researcher_transport_failed
- qwen, run 1, SQ3585EV-T1_GE3: failed with evidence_researcher_transport_failed
- qwen, run 1, TDA8037TT/C1J: failed with evidence_researcher_transport_failed
- qwen, run 2, LM386N-1/NOPB: failed with evidence_researcher_transport_failed
- qwen, run 2, LM3914N-1/NOPB: failed with evidence_researcher_transport_failed
- qwen, run 2, NE555P: failed with evidence_researcher_transport_failed
- qwen, run 2, PIC16F84A-04/P: failed with evidence_researcher_transport_failed
- qwen, run 2, SQ3585EV-T1_GE3: failed with evidence_researcher_transport_failed
- qwen, run 2, TDA8037TT/C1J: failed with evidence_researcher_transport_failed
- qwen-rerun, run 1, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
- qwen-rerun, run 2, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
