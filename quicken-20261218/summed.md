### Per step, summed over the datasets each test passed on

| Step | Datasets | Wall (s) | CPU (s) | Peak memory, summed over datasets (GB) |
|---|---|---|---|---|
| find_spots | 14/15 (not 36GK) | 1,557 → 839 (−46%, 1.9×) | 11,514 → 1,756 (−85%) | 100 → 11 (−89%) |
| scale | 15/15 | 2,711 → 137 (−95%, 19.7×) | 2,677 → 323 (−88%) | 126 → 17 (−87%) |
| merge | 14/15 (not 3OUT) | 430 → 32 (−93%, 13.4×) | 434 → 27 (−94%) | 43 → 3 (−92%) |
| **find_spots + scale + merge** | | **4,697 → 1,008 (−79%, 4.7×)** | **14,625 → 2,106 (−86%)** | |
