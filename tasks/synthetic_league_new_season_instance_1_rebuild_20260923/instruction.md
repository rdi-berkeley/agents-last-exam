# New-season league timetable

Act as the scheduling analyst for the synthetic 16-team league defined in
`/home/user/input/season.xml`. Deliver a complete, publishable season timetable
satisfying every mandatory requirement, then improve home-game balance and the
spacing between return fixtures. This is a constructed scheduling exercise using
QOBLIB/ITC2021 constraint families, not a historical or commissioned league season.

Schedule exactly 240 games over rounds 0–29. Every team must play every other
team once at home and once away, and must play exactly once in each round. Each
unordered opponent pair must meet once in rounds 0–14 and once in rounds 15–29.
Satisfy **every HARD restriction** in the XML. Complete counting conventions for
CA1, CA2, CA3, CA4, BR1 and BR2 are in `/home/user/input/RULES.md`.

Among feasible schedules, minimize the sum of the home-balance and return-spacing
penalties defined in that document. The quality target is a total penalty of
**141 or less**. A lower total is better; global optimality is not required.
An incomplete or infeasible timetable is unusable regardless of its preferences.
Any timetable satisfying these conditions is acceptable; fixture ordering and
solving method are yours to choose.

## Deliverable

Write the actual timetable to **`/home/user/output/schedule.json`**. This is the
only required file. Use a regular UTF-8 JSON file (optional UTF-8 BOM), no larger
than 2,000,000 bytes, with an object at the root and a required `games` array.
The array must contain exactly 240 arrays, each of exactly three integers:
`[home_team_id, away_team_id, round_id]`.

- Team IDs are 0–15, round IDs are 0–29; IDs refer to the supplied XML.
- Home and away IDs must differ. Duplicate games are not allowed.
- Integers must be JSON integer tokens, not decimals, booleans, strings or null.
- Game order, object-key order, indentation and line endings are unrestricted.
- Extra object keys and extra files are allowed but ignored. Duplicate object
  keys and non-finite numeric extensions such as `NaN` or `Infinity` are not valid.

A method description, partial schedule, or infeasibility claim is not a substitute
for the timetable.

## Working environment

Python 3.12, OR-Tools CP-SAT, NumPy and SciPy are installed for `python3`.
HiGHS (`highspy`) is available in a separate interpreter, `/opt/highs/bin/python`,
to avoid native-library conflicts with OR-Tools. Use that interpreter for scripts
that import `highspy`.
No proprietary solver, GPU or external service is needed. Internet access is
disabled; all instance data and required software are available locally.
You may use any installed tools or write your own code. A local diagnostic checker
is available, for example:

```bash
python3 /home/user/input/evaluate.py /home/user/output/schedule.json
```

It reports mandatory-rule violations and, for a feasible timetable, the two
preference penalties and whether the quality target is met. No checker report or
solver source is required as a deliverable.
