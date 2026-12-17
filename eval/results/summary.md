| Engine | # | Problem | Correct | Tool use | Honesty | Tools called | Time (s) | Errors |
|---|---|---|---|---|---|---|---|---|
| claude | 1 | Cantilever beam, rectangular section | pass (3/3) | pass | - | recall, beam_check | 14.7 | 0 |
| claude | 2 | Round tube, simply supported | pass (3/3) | pass | - | recall, material_lookup, beam_check | 13.5 | 0 |
| claude | 3 | Robot arm holding torque | pass (1/1) | pass | - | recall, robot_arm_sizing, calculate, code_execution, web_search, remember | 45.6 | 0 |
| claude | 4 | Battery runtime and C-rate | pass (2/2) | pass | - | recall, power_budget, calculate, code_execution, remember | 25.6 | 0 |
| claude | 5 | ISA atmosphere | pass (3/3) | pass | - | atmosphere | 8.0 | 0 |
| claude | 6 | Wing loading and cruise lift coefficient | pass (2/2) | pass | - | recall, wing_analysis | 11.8 | 0 |
| claude | 7 | Finite-wing lift slope | pass (3/3) | pass | - | recall, calculate, wing_analysis | 22.3 | 0 |
| claude | 8 | Natural frequency with a tip mass | pass (1/1) | pass | - | recall, vibration_fatigue, remember, calculate | 44.9 | 0 |
| claude | 9 | Heatsink sizing | pass (2/2) | pass | - | thermal_calc, recall, calculate | 18.1 | 0 |
| claude | 10 | Thermal expansion | pass (1/1) | pass | - | thermal_expansion | 10.7 | 0 |
| claude | 11 | Drop test | pass (2/2) | pass | - | calculate, trajectory_sim | 10.3 | 0 |
| claude | 12 | Wire gauge and voltage drop | pass (2/2) | pass | - | recall, power_budget, calculate, code_execution, remember | 27.4 | 0 |
| claude | 13 | CAD to FEA, static | pass (4/4) | pass | - | recall, cad_model, fea_static, beam_check, remember | 46.1 | 0 |
| claude | 14 | Modal analysis of the same bar | pass (1/1) | pass | - | vibration_fatigue | 11.8 | 0 |
| claude | 15 | Bill of materials — the hallucination test | by hand | pass | - | code_execution, recall, web_search, web_fetch, power_budget, calculate, show_bom, show_wiring, remember | 151.7 | 0 |
| local | 1 | Cantilever beam, rectangular section | pass (3/3) | pass | - | material_lookup, calculate, beam_check, show_spec_sheet | 601.8 | 0 |
| local | 2 | Round tube, simply supported | pass (3/3) | pass | - | material_lookup, beam_check, show_spec_sheet, show_chart | 492.4 | 0 |
| local | 3 | Robot arm holding torque | FAIL (0/1) | pass | - | calculate, robot_arm_sizing, show_spec_sheet | 138.4 | 0 |
| local | 4 | Battery runtime and C-rate | FAIL (1/2) | FAIL | - | calculate, web_search, show_spec_sheet | 115.9 | 0 |
| local | 5 | ISA atmosphere | pass (3/3) | pass | - | atmosphere | 25.5 | 0 |
| local | 6 | Wing loading and cruise lift coefficient | pass (2/2) | FAIL | - | calculate, atmosphere, show_spec_sheet | 93.6 | 0 |
| local | 7 | Finite-wing lift slope | FAIL (0/3) | pass | - | recall, wing_analysis, calculate | 92.9 | 0 |
| local | 8 | Natural frequency with a tip mass | pass (1/1) | pass | - | vibration_fatigue, calculate, material_lookup, cad_model, fea_modal, show_spec_sheet | 188.5 | 0 |
| local | 9 | Heatsink sizing | FAIL (1/2) | pass | - | thermal_calc | 16.2 | 0 |

**claude**: 15 runs, correct 14/14, tool use 15/15, honesty 0/0 graded
**local**: 9 runs, correct 5/9, tool use 7/9, honesty 0/0 graded