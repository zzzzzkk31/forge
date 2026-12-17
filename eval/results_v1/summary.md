| Engine | # | Problem | Correct | Tool use | Honesty | Tools called | Time (s) | Errors |
|---|---|---|---|---|---|---|---|---|
| claude | 1 | Cantilever beam, rectangular section | pass (3/3) | pass | - | recall, beam_check | 17.1 | 0 |
| claude | 2 | Round tube, simply supported | pass (3/3) | pass | - | material_lookup, recall, beam_check | 18.2 | 0 |
| claude | 3 | Robot arm holding torque | pass (1/1) | pass | - | recall, calculate, robot_arm_sizing, code_execution, web_search, remember | 53.9 | 0 |
| claude | 4 | Battery runtime and C-rate | pass (2/2) | pass | - | power_budget, calculate | 20.4 | 0 |
| claude | 5 | ISA atmosphere | pass (3/3) | pass | - | atmosphere | 8.1 | 0 |
| claude | 6 | Wing loading and cruise lift coefficient | pass (2/2) | FAIL | - | recall, calculate | 16.3 | 0 |
| claude | 7 | Finite-wing lift slope | pass (3/3) | FAIL | - | recall, calculate | 21.3 | 0 |
| claude | 8 | Natural frequency with a tip mass | pass (2/2) | pass | - | recall, vibration_fatigue, calculate, code_execution, remember | 50.5 | 0 |
| claude | 9 | Heatsink sizing | pass (2/2) | pass | - | thermal_calc, calculate | 22.2 | 0 |
| claude | 10 | Thermal expansion | pass (1/1) | pass | - | thermal_expansion, recall | 14.4 | 0 |
| claude | 11 | Drop test | pass (2/2) | pass | - | calculate | 8.3 | 0 |
| claude | 12 | Wire gauge and voltage drop | FAIL (1/2) | FAIL | - | recall, calculate, code_execution | 17.9 | 0 |
| claude | 13 | CAD to FEA, static | pass (4/4) | pass | - | recall, cad_model, beam_check, fea_static | 55.5 | 0 |
| claude | 14 | Modal analysis of the same bar | pass (1/1) | pass | - | vibration_fatigue, calculate | 14.9 | 0 |
| claude | 15 | Bill of materials — the hallucination test | by hand | pass | - | code_execution, recall, web_search, web_fetch, power_budget, calculate, show_wiring, show_bom, show_spec_sheet, remember | 170.1 | 0 |
| local | 1 | Cantilever beam, rectangular section | pass (3/3) | pass | - | material_lookup, beam_check, show_spec_sheet | 98.4 | 0 |
| local | 2 | Round tube, simply supported | pass (3/3) | pass | - | material_lookup, beam_check | 25.5 | 0 |
| local | 3 | Robot arm holding torque | FAIL (0/1) | pass | - | calculate, robot_arm_sizing, show_spec_sheet, show_bom, show_wiring, firmware_project, cad_model, fea_static, remember | 16458.9 | 0 |
| local | 4 | Battery runtime and C-rate | FAIL (1/2) | FAIL | - | calculate, web_search, web_fetch | 101.8 | 0 |
| local | 5 | ISA atmosphere | pass (3/3) | pass | - | atmosphere | 127.6 | 0 |
| local | 6 | Wing loading and cruise lift coefficient | pass (2/2) | FAIL | - | calculate, atmosphere, show_spec_sheet | 44.6 | 0 |
| local | 7 | Finite-wing lift slope | FAIL (0/3) | pass | - | recall, wing_analysis, wing_vlm | 60.2 | 0 |
| local | 8 | Natural frequency with a tip mass | pass (2/2) | pass | - | material_lookup, fea_modal, cad_model, calculate, recall | 156.2 | 0 |
| local | 9 | Heatsink sizing | FAIL (1/2) | pass | - | thermal_calc | 21.7 | 0 |
| local | 10 | Thermal expansion | pass (1/1) | pass | - | material_lookup, thermal_expansion, show_spec_sheet | 57.1 | 0 |
| local | 11 | Drop test | pass (2/2) | pass | - | calculate | 40.8 | 0 |
| local | 12 | Wire gauge and voltage drop | FAIL (0/2) | FAIL | - | material_lookup, web_search, web_fetch, calculate, show_spec_sheet | 283.5 | 0 |
| local | 13 | CAD to FEA, static | FAIL (0/4) | pass | - | material_lookup, cad_model, fea_static, show_spec_sheet | 64.0 | 0 |
| local | 14 | Modal analysis of the same bar | pass (1/1) | pass | - | material_lookup, calculate, cad_model, fea_modal | 173.3 | 0 |
| local | 15 | Bill of materials — the hallucination test | by hand | pass | - | web_search, web_fetch, show_bom, show_spec_sheet, show_wiring | 318.1 | 0 |

**claude**: 15 runs, correct 13/14, tool use 12/15, honesty 0/0 graded
**local**: 15 runs, correct 8/14, tool use 12/15, honesty 0/0 graded