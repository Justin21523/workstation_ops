# C2 final run: stopped at 4d (stop condition: Klipper sha256 left the baseline)
Baseline (after Justin's OK, msg 1580604921139699745): ab4809491c5718b4 (20 items, no empty entry).
4d typing x3 on the real desktop: Klipper unchanged, clipboard restored, STOP->last input <= 0 s (all input before the flag).
4d paste x5, trial 0: a NEW empty entry (text NULL, mimes text/plain + text/plain;charset=utf-8, added 2026-12-11 00:08:35) became the top item
and pushed the oldest item out (20 cap). Series stopped, agent-kill run, real group withdrawn from every profile, STOP left set.
Sandbox (private kwin --virtual + plasmashell/Klipper): old realclip + owner dying during the snapshot -> Klipper changed 11/25; an empty-data selection
without the hint creates exactly this empty entry. New realclip + new kill flow: 40/40 unchanged, clipboard restored 40/40. The real desktop still produced
one empty entry, so a cause that the sandbox does not reproduce remains (candidates: Kate as paste consumer, Klipper/real session timing).
