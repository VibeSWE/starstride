# Bilateral rig split audit

Across 15 GLBs, 27 of 31 target nodes can split into two populated sides by assigning whole triangles. Review the remaining rows in Blender.

L counts triangles entirely at x < 0. R counts triangles entirely at x ≥ 0. Mixed counts the remainder. Straddling is the subset of mixed triangles with vertices strictly on both sides. L + R + Mixed equals the source triangle count.

Pivot coordinates are model-space attachment estimates for clean pairs. On each side, take the centroid of unique referenced positions in the innermost 10% of its X span. Reflect the left centroid across X=0, average it with the right centroid, then mirror the result for the left pivot. Check shoulder and hip placement against the body in Blender.

## Characters (7 GLBs)

| Model | Node | L | R | Mixed | Straddling | L pivot | R pivot |
|---|---|---:|---:|---:|---:|---|---|
| blitz | `feet` | 100 | 100 | 0 | 0 | (-0.043, +0.060, -0.040) | (+0.043, +0.060, -0.040) |
| blitz | `hands` | 80 | 80 | 0 | 0 | (-0.231, +0.340, -0.040) | (+0.231, +0.340, -0.040) |
| blitz | `ears` | 16 | 16 | 0 | 0 | (-0.053, +0.633, +0.000) | (+0.053, +0.633, +0.000) |
| blitz | `ear_tips` | 16 | 16 | 0 | 0 | (-0.144, +0.780, +0.000) | (+0.144, +0.780, +0.000) |
| bolder | `fists` | 36 | 36 | 0 | 0 | (-0.280, +0.270, -0.030) | (+0.280, +0.270, -0.030) |
| bolder | `feet` | 12 | 12 | 0 | 0 | (-0.065, +0.060, -0.020) | (+0.065, +0.060, -0.020) |
| mr_flying_jelly_bean | `feet` | 510 | 510 | 0 | 0 | (-0.069, +0.053, -0.006) | (+0.069, +0.053, -0.006) |
| mr_flying_jelly_bean | `hands` | 460 | 460 | 0 | 0 | (-0.195, +0.336, +0.015) | (+0.195, +0.336, +0.015) |
| mr_flying_jelly_bean | `wings` | 1320 | 1320 | 0 | 0 | (-0.068, +0.503, +0.187) | (+0.068, +0.503, +0.187) |
| nimba | `feet` | 100 | 100 | 0 | 0 | (-0.052, +0.055, -0.040) | (+0.052, +0.055, -0.040) |
| nimba | `hands` | 80 | 80 | 0 | 0 | (-0.255, +0.330, -0.020) | (+0.255, +0.330, -0.020) |
| pip | `feet` | 100 | 100 | 0 | 0 | (-0.054, +0.065, -0.040) | (+0.054, +0.065, -0.040) |
| pip | `hands` | 80 | 80 | 0 | 0 | (-0.266, +0.360, -0.030) | (+0.266, +0.360, -0.030) |
| tock | `hands` | 80 | 80 | 0 | 0 | (-0.255, +0.280, -0.040) | (+0.255, +0.280, -0.040) |
| tock | `feet` | 40 | 40 | 0 | 0 | (-0.031, +0.000, -0.020) | (+0.031, +0.000, -0.020) |
| vesper | `ears` | 16 | 16 | 0 | 0 | (-0.052, +0.635, +0.000) | (+0.052, +0.635, +0.000) |
| vesper | `feet` | 100 | 100 | 0 | 0 | (-0.032, +0.060, -0.040) | (+0.032, +0.060, -0.040) |
| vesper | `hands` | 80 | 80 | 0 | 0 | (-0.200, +0.330, -0.030) | (+0.200, +0.330, -0.030) |

## Machines (8 GLBs)

| Model | Node | L | R | Mixed | Straddling | L pivot | R pivot |
|---|---|---:|---:|---:|---:|---|---|
| anvil_cruiser | `exhaust_glow` | 72 | 72 | 0 | 0 | (-0.234, +0.280, +1.020) | (+0.234, +0.280, +1.020) |
| comet_star | `exhaust_glow` | 20 | 30 | 22 | 12 | — | — |
| jet_skimmer | `exhaust_glow` | 20 | 30 | 22 | 12 | — | — |
| shadow_dart | `wings` | 16 | 16 | 0 | 0 | (-0.200, +0.180, +0.438) | (+0.200, +0.180, +0.438) |
| shadow_dart | `exhaust_glow` | 20 | 30 | 22 | 12 | — | — |
| sky_chariot | `hover_wheels` | 288 | 288 | 0 | 0 | (-0.595, +0.290, +0.200) | (+0.595, +0.290, +0.200) |
| sky_chariot | `wheel_hubs` | 100 | 100 | 0 | 0 | (-0.513, +0.290, +0.200) | (+0.513, +0.290, +0.200) |
| sky_chariot | `wings` | 72 | 72 | 0 | 0 | (-0.480, +0.440, +0.138) | (+0.480, +0.440, +0.138) |
| sky_chariot | `thruster_glow` | 48 | 48 | 0 | 0 | (-0.140, +0.110, +0.660) | (+0.140, +0.110, +0.660) |
| swerve_blade | `exhaust_glow` | 20 | 30 | 22 | 12 | — | — |
| turbo_wedge | `exhaust_glow` | 72 | 72 | 0 | 0 | (-0.184, +0.190, +1.080) | (+0.184, +0.190, +1.080) |
| zephyr_wing | `wings` | 24 | 24 | 0 | 0 | (-0.120, +0.320, -0.180) | (+0.120, +0.320, -0.180) |
| zephyr_wing | `wing_tips` | 16 | 16 | 0 | 0 | (-0.920, +0.400, +0.216) | (+0.920, +0.400, +0.216) |

## Future Blender re-export

Keep the source node stem and append `_L` for negative X and `_R` for nonnegative X (e.g. `wings_L` and `wings_R`). Put each origin at the verified hinge and preserve the rest pose. For tips that move with a parent limb, use the matching side’s hinge. Review centerline geometry before splitting a glow or other continuous surface. Update the corresponding rig manifest bindings together with the future model export.
