# Mutant

TLC reached 5 states and 4 steps. The chart draws 5 states and 4 arrows.

## Protected breaks
The shortest path has 4 steps:
0. owner="none" eligible=TRUE phase="start"
1. ClaimA: owner="A" eligible=FALSE phase="held"
2. Expire: owner="A" eligible=TRUE phase="expired"
3. ReclaimB: owner="B" eligible=FALSE phase="reclaimed"
4. ReturnA: owner="B" eligible=TRUE phase="returned"
