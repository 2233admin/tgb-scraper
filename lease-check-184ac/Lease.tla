---- MODULE Lease ----
VARIABLES phase, owner, eligible
Init == /\ phase = "start" /\ owner = "none" /\ eligible = TRUE
ClaimA == /\ phase = "start" /\ phase' = "held" /\ owner' = "A" /\ eligible' = FALSE
Expire == /\ phase = "held" /\ phase' = "expired" /\ eligible' = TRUE /\ UNCHANGED owner
ReclaimB == /\ phase = "expired" /\ eligible /\ phase' = "reclaimed" /\ owner' = "B" /\ eligible' = FALSE
ReturnA == /\ phase = "reclaimed" /\ phase' = "returned" /\ eligible' = (IF owner = "A" THEN TRUE ELSE eligible) /\ UNCHANGED owner
Next == ClaimA \/ Expire \/ ReclaimB \/ ReturnA
Protected == phase = "returned" => ~eligible
====
