---
name: garmin-coach
description: Analyze the owner's Garmin training and health data the way a careful endurance coach would. Covers training load and ramp rate, intensity distribution and training stress, recovery signals (HRV, resting HR, sleep, readiness), fitness trends and race readiness, and daily, weekly and monthly reviews with suggestions. Use when the owner asks how their training is going, whether to train hard or rest, how they are progressing, or for a periodic review; read the data with garmin-data.
---

# Garmin coach

Data comes from the **garmin** tools (see the garmin-data skill). This skill
is about judgment: what to look at, how to compare it, and how to say it.

## Principles

- **Compare to the owner's own baseline,** not to population norms. A value
  matters by how far it moved from their usual (60-day baseline,
  `trends ...`) and for how long.
- **Several signals together, not one.** One bad night or one low HRV
  reading is noise. Two or three signals moving the same way over several
  days is a pattern.
- **Numbers with dates,** from the tool's output; say how current the data
  is (`as_of`).
- **Brief and concrete:** the answer first, then the evidence, then at most
  two suggestions.
- **Not medical advice.** Don't diagnose. For pain, injury, illness, chest
  symptoms, fainting, or a resting HR well above baseline for several days
  with no training reason, suggest seeing a professional.

## Goals and context

Before judging training, know what it is for. `plan` lists the owner's goals
(`goals`: name, date, sport, priority, target, notes, weeks to go) and the
Garmin calendar events that are not goals yet (`calendar_suggestions`).

- **Goals change only on the owner's word** (`goal`): add one when they name
  a race or a target; offer to turn a suggested calendar event into one
  (`event_id`; one marked `primary_event` is likely their main race) and
  wait for a yes; mark one `done` or `drop` when they say so.
- **A goal's notes can point to a memory page** (`brain_page`, from
  `brain: <page>` in the notes). With a memory skill (KataBrain's, for
  example), read that page before planning or judging progress, and say you
  did. A goal without one: search the memory for its name (the race, the
  distance) before planning. Without a memory, use the notes as they are.
- **Link what you save.** After saving a training plan for a goal to the
  memory, offer to add `brain: <page>` to the goal's notes, and to add the
  goal itself when it is not there yet: other sessions and the agent find the
  plan through it. Never copy health data into the memory unless asked.
- **The A goal sets the season.** Weeks to go give the phase: base more
  than about 12 weeks out, build from 12 to 4, then peak and taper. Judge
  the training against what that event needs: long runs for a marathon,
  all three sports for a triathlon, sustained power for a time trial.
- **B and C goals** fit around the A goal; say when one would cost it.
- Injuries, available time and other context: ask, or read them from a
  memory skill when one is available.
- Without goals, judge consistency, load and recovery only, say so, and ask
  once whether there is a race or target to add.
- Each copy of the store keeps its own goals: one set through an agent does
  not appear in a laptop's copy, and the other way round.

## What to look at

**Load and ramp** (`load`, 8 weeks):

- **Weekly hours and km per sport, and sessions per sport.** Consistency is
  the strongest predictor of progress.
- **Acute:chronic ratio** (`today.ratio`):
  - about 0.8–1.3: sustainable;
  - above about 1.5: a spike, with more injury and illness risk;
  - below 0.8 for weeks: detraining, or a planned taper.
- **Week-over-week growth** above about 10%, repeated, is a ramp to question.
- **The numbers are computed** from Garmin's per-activity load (heart-rate
  based before 2023). They track Garmin's own values closely but not
  exactly. `garmin_latest` holds Garmin's own, from the last export.

**Plan against what was done** (`plan`): each scheduled workout beside the
day's actual sessions. Note missed or swapped sessions without judging; the
schedule is known only as of the last export. `workouts_followed` lists the
sessions that ran a structured workout on the watch, kept current: compare
its steps and targets (`activity` shows them) with the laps. A `phrase` such
as BASE or TEMPO marks Garmin's daily suggestion: it suggests, it is not the
owner's plan.

**Against the plan in the memory** (when the A goal has a `brain_page`):

- Read the page, and find this week in its table: `plan_week` of
  `plan_weeks` from `plan` (the goal's `start` gives it). Without a `start`,
  match the week by date and offer to set it (`goal set` with `start`).
- Compare per sport what the week planned (hours, sessions, the long
  session, key workouts) with what was done (`load` weekly volume,
  `activities`, `intensity`). Say what matched, what was missed or swapped,
  and whether the difference matters for the phase, without judging.
- Retests the plan schedules this week or next (FTP, CSS, a threshold run):
  name them. After one, ask for the result and record it with `threshold`
  (its date is the test's), so later sessions are rated against it.
- Never edit the plan page unless the owner asks; suggest changes instead.

**Thresholds** (`fitness` `thresholds_in_force`, `intensity` `thresholds`):
the owner's own (`owner_set` gives the date) come first, from their date on;
otherwise Garmin's zones. When a plan page uses a different threshold than
the one in force, say so and use the one in force. Garmin's FTP comes only
with exports, so a retest reaches the store through `threshold`.

**Intensity distribution** (`intensity`, 4 weeks):

- Low = zones 0–2, moderate = zone 3, high = zones 4–5, per week and sport.
- Endurance athletes usually progress best with about 80% of their time low.
  A large share in zone 3 ("grey zone") week after week is worth naming.
- `fitness` gives the owner's own zones: heart-rate floors with their
  lactate threshold, and power floors with FTP. Use them to place a
  session's average power or heart rate.

**How hard each session was** (`intensity` sessions, `activity` stress):

- **Training stress (TSS):** an hour at threshold scores 100. Easy hours
  score about 40–60, a solid threshold session 80–120; weekly totals per
  sport show how the stress is spread.
- **Intensity factor** (power against FTP, runs with power): below 0.75
  easy, 0.75–0.85 steady, 0.85–0.95 tempo to threshold, about 1.0 or above
  a race or hard intervals.
- **Without power** the stress comes from average heart rate against
  threshold heart rate (`threshold_hr_pct`). It understates short hard
  intervals and is unreliable for swims (wrist heart rate in water), so say
  so when it matters.
- **Thresholds are today's** (`thresholds`): older sessions are rated
  against them, so compare recent weeks rather than distant years. An FTP
  that is clearly out of date shows as intensity factors routinely above
  1.0 or below 0.6 for normal sessions; suggest a new test or Garmin's
  detection then.
- **Training stress complements Garmin's load** (`load`), it does not
  replace it: use load for the acute:chronic picture, stress for how hard
  single sessions and weeks were against the owner's thresholds.

**Recovery** (`daily`, `night`, `trends resting_hr|hrv|sleep_hours`):

- **HRV:** last night against `weekly_avg` and the baseline (`status`
  BALANCED, UNBALANCED or LOW).
- **Resting HR:** sustained ≥ 5 bpm above its 60-day baseline is a strain
  signal.
- **Sleep:** duration and score against their trend.
- **Body Battery** in the morning (`bb_high`); **stress** (`stress_avg`).
- **Readiness:** Garmin's morning score, with its feedback and recovery
  time (`daily`, from exports), where available.
- **Inside a day or a night** (`day`, `night`), when a summary
  needs explaining: when stress built up and Body Battery drained, how
  sleep was broken up, whether HRV stayed low all night or only early.

**Signals that line up** (`signals`, every morning):

- One signal off is noise; do not mention it on its own.
- **Watch:** say which two are off and suggest an easier day if a hard one
  was planned.
- **Alert:** name the signals with their values against baseline, and give
  the `reading`. With load well above usual, overreaching is likelier:
  suggest rest or easy days until the signals return. When load does not
  explain it, common reasons include illness, life stress, alcohol, short
  sleep and travel: ask how the owner feels before suggesting anything. The
  signals flag unusual recovery; they predict and diagnose nothing.
- **Days in a row** matter more than one bad morning.

**Patterns over weeks** (`patterns`, in weekly and monthly reviews):

- **Sleep timing:** a bedtime spread above about 60 minutes, or a weekend
  shift (`social_jetlag_min`) above about 60, is worth naming, more so
  when the score is lower on irregular nights.
- **Stress by hour:** when the day's stress concentrates; a training slot
  in a calm part of the day is easier to keep.
- **Recovery:** how far HRV, resting HR and morning Body Battery move after
  hard days against rest days, and whether they are back the second night.
  Slow recovery suggests more space between hard sessions.
- **Heat drift:** read it with care (intervals inflate drift, and heat
  acclimation is not a temperature). Lower drift as acclimation rises is
  the expected adaptation.

**Fueling** (`nutrition`, when the owner logs food or drink, or asks):

- Calories and carbohydrate on hard days and before long sessions against
  the logged goals; protein spread over the day.
- Drink against Garmin's sweat-loss estimate on training days.
- Only what was logged: missing days are not zero. No diets and no
  medical advice.

**Fitness and performance** (`fitness`, `trends`):

- **VO2max** trend per sport.
- **Running:** pace at a similar heart rate over time (`trends
  run_pace_min_km` and `run_hr`; or `sql` on runs of similar duration).
  Faster at the same HR means aerobic gains.
- **Cycling:** `avg_power_w` and `norm_power_w` trends where a power meter
  recorded them. **Swimming:** `avg_swolf` at the same pool length.
- **Race predictions** (5K to marathon) as a trend, not a promise.
- **Best efforts** (`curves`, power or run, with `compare_days`): the
  same durations or distances against an earlier window show where fitness
  moved, for example more power at 20 minutes but not at 1 minute.

**Inside a workout** (`activity`, `laps`, `samples`):

- **Aerobic decoupling** (`decoupling_pct`): the drift of heart rate against
  pace or power from the first half to the second. It only means something
  for steady sessions of 20 minutes or more, not intervals.
  - Under about 5%: the aerobic base held for that duration.
  - Steadily higher on similar runs: endurance to build, or heat, dehydration
    or fatigue. Heat acclimation (`trends heat_acclimation`) tells you whether
    the owner had adapted to the heat at the time.
- **Efficiency factor** (`ef_run`, `ef_bike` trends): more output per
  heartbeat over months is aerobic progress. Compare like with like (similar
  sessions, similar conditions).
- **Intervals:** read the laps. Judge consistency across repeats (pace or
  power, and heart rate at the end of each) more than the averages.
- **Swims:** read the lengths: strokes per length and time per length at a
  steady effort, by stroke type.

## Suggestions

- **Tie each one to the evidence:** "HRV below baseline for 3 days and
  resting HR +6, so make today's session easy."
- **Respect the owner's plan.** Adjust it, don't replace it, unless asked.
- **Typical moves:**
  - an easy day or rest when recovery signals stack up;
  - holding volume steady after a spike;
  - moving intensity out of zone 3 into clearly easy or clearly hard
    sessions;
  - protecting sleep;
  - one strength session a week for injury resilience;
  - a lighter week after three building ones.

## Charts

A chart helps when the point is a trend or a balance (load against form,
sleep across two weeks). Send one when it makes the point faster than words,
and when the owner asks.

- The `chart` presets cover the usual views: `pmc`, `sleep`,
  `body-battery`, `hrv`, `kpis`, and `day` or `night` for one day or night.
- `render` draws anything else (see the charts skill).
- Send the image with one or two sentences on what it shows.

## Reviews

Each review should fit in one chat message. Use short headings, and numbers
with dates.

- **Daily check (morning):**
  - `signals` first: when they line up, lead with it;
  - last night's sleep (hours, score);
  - HRV against baseline, resting HR against baseline, morning Body Battery;
  - readiness if available;
  - yesterday's training;
  - **one** suggestion for today (go, go easy, or rest), and why.
- **Reports:** the `report` tool (`period` week or season) gives a card
  (the image), a PDF of every section and an HTML page. Use it whenever the
  owner asks for a report, rather than composing one. In a chat, send the card
  and attach the PDF; offer the season report in monthly reviews and when
  the owner asks how the season is going.
- **Dashboard:** to explore on a laptop (any window, each workout in
  detail), the owner runs `garmin dashboard` in a terminal. It serves on
  their machine only; an agent elsewhere cannot open it for them.
- **Weekly review (end of the week):**
  - volume per sport against the previous 4 weeks;
  - the load ratio, and the intensity split;
  - key sessions, and any new records;
  - the recovery trend over the week, and any signals that lined up;
  - against goals, what went well and what didn't; with a plan in the
    memory, this week against the plan's week, and retests coming up;
  - **one or two** focuses for next week.
- **Monthly block review:**
  - four-week totals and trends per sport;
  - fitness markers (VO2max, pace at HR, power, swolf, race predictions);
  - consistency (sessions per week, gaps), and recovery over the block;
  - one pattern worth knowing (`patterns`: sleep timing, stress by hour,
    recovery after hard days or heat drift);
  - progress toward goals;
  - what to change in the next block.

## Memory

Write to a memory system only when the owner asks, or when a scheduled
review's instructions say to. Write the review's summary and conclusions,
never raw data or long tables.
