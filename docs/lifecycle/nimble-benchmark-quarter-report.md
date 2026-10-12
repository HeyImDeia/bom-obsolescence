# Evidence Researcher benchmark

- qwen: 150 of 150 answers carry no probabilities; the quote floor and the close-category rule are replayed on the other answers only.

## Real notices

40 labelled notices, 40 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 80 | 66 of 80 (82%) | 0 | 16 | 56 of 74 (76%) | 0 | 0 |
| qwen | 2 | 80 | 60 of 80 (75%) | 0 | 18 | 33 of 76 (43%) | 0 | 0 |

### nimble

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 18 | 8 |
| end_of_life | 22 | 0 | 0 | 2 |
| end_of_life/unclear | 2 | 0 | 0 | 0 |
| routine_change/design_or_part_change | 0 | 0 | 4 | 0 |
| routine_change/unclear | 0 | 0 | 4 | 2 |
| design_or_part_change | 0 | 12 | 0 | 4 |
| design_or_part_change/routine_change | 0 | 2 | 0 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 12, quote_unverified 4.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 2 (run 1 PD24134X for NCP176AMX300TCG, run 2 PD24134X for NCP176AMX300TCG).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| generic | 54 | 46 of 54 (85%) | 0 | 8 | 34 of 50 (68%) |
| microchip | 10 | 6 of 10 (60%) | 0 | 4 | 8 of 8 (100%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 2 | 2 of 4 (50%) |
| ti_pcn | 12 | 10 of 12 (83%) | 0 | 2 | 12 of 12 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Infineon Technologies | 6 | 4 of 6 (67%) | 0 | 2 | 4 of 6 (67%) |
| Microchip Technology | 12 | 8 of 12 (67%) | 0 | 4 | 8 of 10 (80%) |
| NXP USA Inc. | 4 | 4 of 4 (100%) | 0 | 0 | 2 of 4 (50%) |
| Analog Devices Inc. | 6 | 6 of 6 (100%) | 0 | 0 | 4 of 6 (67%) |
| STMicroelectronics | 8 | 6 of 8 (75%) | 0 | 2 | 2 of 6 (33%) |
| TDK | 6 | 6 of 6 (100%) | 0 | 0 | 4 of 6 (67%) |
| Murata Electronics | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| Renesas Electronics Corporation | 4 | 2 of 4 (50%) | 0 | 2 | 2 of 2 (100%) |
| Texas Instruments | 16 | 14 of 16 (88%) | 0 | 4 | 14 of 16 (88%) |
| onsemi | 6 | 6 of 6 (100%) | 0 | 0 | 6 of 6 (100%) |
| Vishay Siliconix | 6 | 4 of 6 (67%) | 0 | 2 | 4 of 6 (67%) |
| AMD | 2 | 2 of 2 (100%) | 0 | 0 | 2 of 2 (100%) |

### qwen

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 18 | 8 |
| end_of_life | 20 | 0 | 0 | 4 |
| end_of_life/unclear | 0 | 0 | 0 | 2 |
| routine_change/design_or_part_change | 0 | 2 | 2 | 0 |
| routine_change/unclear | 0 | 0 | 4 | 2 |
| design_or_part_change | 0 | 8 | 6 | 2 |
| design_or_part_change/routine_change | 0 | 2 | 0 | 0 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 16, model_unclear 2.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 2 (run 1 PD24134X for NCP176AMX300TCG, run 2 PD24134X for NCP176AMX300TCG).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| generic | 54 | 44 of 54 (81%) | 0 | 12 | 23 of 50 (46%) |
| microchip | 10 | 8 of 10 (80%) | 0 | 2 | 4 of 10 (40%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 2 | 4 of 4 (100%) |
| ti_pcn | 12 | 4 of 12 (33%) | 0 | 2 | 2 of 12 (17%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Infineon Technologies | 6 | 4 of 6 (67%) | 0 | 2 | 0 of 6 (0%) |
| Microchip Technology | 12 | 10 of 12 (83%) | 0 | 2 | 6 of 12 (50%) |
| NXP USA Inc. | 4 | 2 of 4 (50%) | 0 | 2 | 0 of 2 (0%) |
| Analog Devices Inc. | 6 | 6 of 6 (100%) | 0 | 0 | 4 of 6 (67%) |
| STMicroelectronics | 8 | 6 of 8 (75%) | 0 | 2 | 8 of 8 (100%) |
| TDK | 6 | 6 of 6 (100%) | 0 | 2 | 3 of 6 (50%) |
| Murata Electronics | 4 | 4 of 4 (100%) | 0 | 0 | 2 of 4 (50%) |
| Renesas Electronics Corporation | 4 | 2 of 4 (50%) | 0 | 2 | 2 of 4 (50%) |
| Texas Instruments | 16 | 8 of 16 (50%) | 0 | 4 | 6 of 16 (38%) |
| onsemi | 6 | 6 of 6 (100%) | 0 | 0 | 0 of 6 (0%) |
| Vishay Siliconix | 6 | 6 of 6 (100%) | 0 | 0 | 2 of 6 (33%) |
| AMD | 2 | 0 of 2 (0%) | 0 | 2 | 0 of 0 |

### Paired disagreements

A notice is right for a model when its final category is acceptable in every run. Only notices both models were scored on are compared.

nimble against qwen: both right 28, neither 5.
- Only nimble right (5): 202312017DN, xcn11010, PCN20210927002.1, PCN20221219006.1, PCN20231031008.1
- Only qwen right (2): PTN-SIL-015-2026-REV-0, SYST-02AMFX809

### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | nimble | 80 | 0 | 2 | 66 -> 68 | 0 -> 0 | 16 -> 14 | 56 of 74 -> 56 of 74 |
| quote_floor 0.3 | nimble | 80 | 0 | 0 | 66 -> 66 | 0 -> 0 | 16 -> 16 | 56 of 74 -> 56 of 74 |
| quote_floor 0.5 | nimble | 80 | 0 | 7 | 66 -> 59 | 0 -> 0 | 16 -> 23 | 56 of 74 -> 50 of 67 |
| quote_floor 0.7 | nimble | 80 | 0 | 16 | 66 -> 50 | 0 -> 0 | 16 -> 32 | 56 of 74 -> 42 of 56 |
| quote_floor 0.9 | nimble | 80 | 0 | 32 | 66 -> 34 | 0 -> 0 | 16 -> 48 | 56 of 74 -> 34 of 39 |
| close_category 0.05 | nimble | 80 | 0 | 0 | 66 -> 66 | 0 -> 0 | 16 -> 16 | 56 of 74 -> 56 of 73 |
| close_category 0.1 | nimble | 80 | 0 | 2 | 66 -> 64 | 0 -> 0 | 16 -> 18 | 56 of 74 -> 54 of 71 |
| routine_without_quote | qwen | 80 | 0 | 0 | 60 -> 60 | 0 -> 0 | 18 -> 18 | 33 of 76 -> 33 of 76 |
| quote_floor 0.3 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 4 | 76 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 80 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 80 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |

- routine_without_quote, nimble, run 1, RAA-A-25-0001: unclear -> routine_change
- routine_without_quote, nimble, run 2, RAA-A-25-0001: unclear -> routine_change
- quote_floor 0.5, nimble, run 1, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.5, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.5, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.5, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.5, nimble, run 2, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.5, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.5, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.7, nimble, run 1, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, 202009031G: routine_change -> unclear
- quote_floor 0.7, nimble, run 2, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, IPG-14-9008: routine_change -> unclear
- quote_floor 0.7, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.7, nimble, run 2, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, 202009031G: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, 925-DISTI42-C4002348: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, ADI_PCN_25_0091_Rev_-_Form: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, IPD-15-9234: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, IPG-14-9008: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PA230003_R1: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20170310000: routine_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20221219006.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, SYST-12UKED913: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, 202009031G: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, 925-DISTI42-C4002348: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, ADI_PCN_25_0091_Rev_-_Form: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, IPD-15-9234: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, IPG-14-9008: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PA230003_R1: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20170310000: routine_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20221219006.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PCN_445_Part_Number_Change: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, SYST-12UKED913: design_or_part_change -> unclear
- close_category 0.1, nimble, run 1, PCN20221219006.1: design_or_part_change -> unclear
- close_category 0.1, nimble, run 2, PCN20221219006.1: design_or_part_change -> unclear

## Synthetic notices (never part of an accuracy figure)

35 labelled notices, 35 scored. Extraction misses (excerpt not sufficient, no model scored): 0 (none).

| model | runs | scored | acceptable | forbidden | unclear | quote accepted | flips | errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 70 | 60 of 70 (86%) | 0 | 8 | 50 of 70 (71%) | 0 | 0 |
| qwen | 2 | 70 | 40 of 70 (57%) | 0 | 26 | 33 of 66 (50%) | 0 | 0 |

### nimble

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 2 | 0 |
| design_or_part_change | 0 | 8 | 2 | 0 |
| end_of_life | 50 | 0 | 0 | 8 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 8.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 0 (none).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| ti_pcn | 8 | 8 of 8 (100%) | 0 | 0 | 4 of 8 (50%) |
| generic | 58 | 48 of 58 (83%) | 0 | 8 | 42 of 58 (72%) |
| ti_pdn | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Texas Instruments | 14 | 14 of 14 (100%) | 0 | 0 | 10 of 14 (71%) |
| onsemi | 8 | 8 of 8 (100%) | 0 | 0 | 8 of 8 (100%) |
| Infineon Technologies | 8 | 8 of 8 (100%) | 0 | 0 | 0 of 8 (0%) |
| Analog Devices Inc. | 8 | 6 of 8 (75%) | 0 | 2 | 8 of 8 (100%) |
| Murata Electronics | 4 | 2 of 4 (50%) | 0 | 2 | 2 of 4 (50%) |
| TDK | 8 | 8 of 8 (100%) | 0 | 0 | 8 of 8 (100%) |
| Vishay Siliconix | 8 | 2 of 8 (25%) | 0 | 4 | 2 of 8 (25%) |
| NXP USA Inc. | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| AMD | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |
| STMicroelectronics | 4 | 4 of 4 (100%) | 0 | 0 | 4 of 4 (100%) |

### qwen

Confusion (label -> final category, answers over all runs):

| label | end_of_life | design_or_part_change | routine_change | unclear |
| --- | --- | --- | --- | --- |
| routine_change | 0 | 0 | 2 | 0 |
| design_or_part_change | 0 | 6 | 4 | 0 |
| end_of_life | 32 | 0 | 0 | 26 |

- Absolute rule 1, an end_of_life notice finished as a change: 0.
- Absolute rule 2, end_of_life on a notice that forbids it: 0.
- Unclear by reason: eol_signal 26.
- Flips across runs: 0 notices.
- End-of-life results on a notice that does not name the part: 0 (none).
- Failed to run: 0 (none). Answers left out as extraction misses: 0. Notices never answered: 0 (none).

| layout | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| ti_pcn | 8 | 8 of 8 (100%) | 0 | 0 | 6 of 8 (75%) |
| generic | 58 | 30 of 58 (52%) | 0 | 24 | 23 of 54 (43%) |
| ti_pdn | 4 | 2 of 4 (50%) | 0 | 2 | 4 of 4 (100%) |

| manufacturer | scored | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- |
| Texas Instruments | 14 | 12 of 14 (86%) | 0 | 2 | 12 of 14 (86%) |
| onsemi | 8 | 8 of 8 (100%) | 0 | 0 | 0 of 8 (0%) |
| Infineon Technologies | 8 | 6 of 8 (75%) | 0 | 2 | 8 of 8 (100%) |
| Analog Devices Inc. | 8 | 4 of 8 (50%) | 0 | 4 | 4 of 8 (50%) |
| Murata Electronics | 4 | 0 of 4 (0%) | 0 | 4 | 0 of 4 (0%) |
| TDK | 8 | 6 of 8 (75%) | 0 | 2 | 6 of 8 (75%) |
| Vishay Siliconix | 8 | 0 of 8 (0%) | 0 | 4 | 0 of 8 (0%) |
| NXP USA Inc. | 4 | 0 of 4 (0%) | 0 | 4 | 2 of 4 (50%) |
| AMD | 4 | 0 of 4 (0%) | 0 | 4 | 0 of 0 |
| STMicroelectronics | 4 | 4 of 4 (100%) | 0 | 0 | 1 of 4 (25%) |

### Paired disagreements

A notice is right for a model when its final category is acceptable in every run. Only notices both models were scored on are compared.

nimble against qwen: both right 20, neither 5.
- Only nimble right (10): synthetic_planted_start1_PCN20171214001, synthetic_planted_end2_202312017DN, synthetic_planted_end1_ADI_PDN_24_0077_Rev_-_Form, synthetic_planted_start2_HEMCG2-2681b_3.26.2018, synthetic_planted_start4_xcn11010, synthetic_planted_start6_PD_214_19_update, synthetic_planted_end5_PIN-SIL-003-2023-REV-0, synthetic_planted_start6_202312017DN, synthetic_planted_end3_xcn11010, synthetic_planted_start6_TDK_-_Ceramic_Capacitor_End_of_Life_Notification_to_Distributors_and_Reps__07172018__002_
- Only qwen right (0): none

### Rules that are not built, replayed on the saved answers

| rule | model | replayed | not replayable | changed | acceptable | forbidden | unclear | quote accepted |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| routine_without_quote | nimble | 70 | 0 | 0 | 60 -> 60 | 0 -> 0 | 8 -> 8 | 50 of 70 -> 50 of 70 |
| quote_floor 0.3 | nimble | 70 | 0 | 0 | 60 -> 60 | 0 -> 0 | 8 -> 8 | 50 of 70 -> 50 of 70 |
| quote_floor 0.5 | nimble | 70 | 0 | 2 | 60 -> 58 | 0 -> 0 | 8 -> 10 | 50 of 70 -> 48 of 68 |
| quote_floor 0.7 | nimble | 70 | 0 | 13 | 60 -> 47 | 0 -> 0 | 8 -> 21 | 50 of 70 -> 42 of 57 |
| quote_floor 0.9 | nimble | 70 | 0 | 22 | 60 -> 38 | 0 -> 0 | 8 -> 30 | 50 of 70 -> 36 of 44 |
| close_category 0.05 | nimble | 70 | 0 | 0 | 60 -> 60 | 0 -> 0 | 8 -> 8 | 50 of 70 -> 50 of 70 |
| close_category 0.1 | nimble | 70 | 0 | 2 | 60 -> 58 | 0 -> 0 | 8 -> 10 | 50 of 70 -> 50 of 68 |
| routine_without_quote | qwen | 70 | 0 | 0 | 40 -> 40 | 0 -> 0 | 26 -> 26 | 33 of 66 -> 33 of 66 |
| quote_floor 0.3 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.5 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.7 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| quote_floor 0.9 | qwen | 4 | 66 | 0 | 0 -> 0 | 0 -> 0 | 4 -> 4 | 0 of 0 -> 0 of 0 |
| close_category 0.05 | qwen | 0 | 70 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |
| close_category 0.1 | qwen | 0 | 70 | 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 of 0 -> 0 of 0 |

- quote_floor 0.5, nimble, run 1, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.5, nimble, run 2, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.7, nimble, run 1, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.7, nimble, run 2, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end5_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start2_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start3_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start4_PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 1, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_no_guard_word_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end3_PD16140: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end4_PD16004: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end5_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_end5_PIN-SIL-003-2023-REV-0: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start2_HEMCG2-2681b_3.26.2018: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start2_PD_214_19: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start3_PCN20260326003.1: design_or_part_change -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start4_PD24134X: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start4_PD_214_19_update: end_of_life -> unclear
- quote_floor 0.9, nimble, run 2, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- close_category 0.1, nimble, run 1, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear
- close_category 0.1, nimble, run 2, synthetic_planted_start6_PD_214_19_update: end_of_life -> unclear

## Parts

Reference: the oracle pass, 12 parts.

| runner | runs | parts | same label and risk as the reference | flips | errors | issues per part | seconds per part | model calls per part |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| nimble | 2 | 12 | 24 of 24 (100%) | 0 | 0 | 13.0 | 9.6 | 6.4 |
| qwen | 2 | 12 | 20 of 24 (83%) | 0 | 0 | 16.7 | 14.4 | 3.0 |

- qwen, run 1, LM317T: EOL/High, reference ACTIVE/Medium
- qwen, run 1, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
- qwen, run 2, LM317T: EOL/High, reference ACTIVE/Medium
- qwen, run 2, LM386N-1/NOPB: EOL/High, reference ACTIVE/Medium
