# ADR 0010: XGBoost ETA model on stop-to-stop segments

**Status:** accepted (2026-12-13)

**Honest framing first.** The GPS is simulated (ADR 0001), and the simulator's delay model
(ADR 0004) is what the model learns. The numbers below show that the pipeline, the evaluation
and the serving path work end to end; they say nothing about real Bengaluru traffic. With a
real feed the same code would train on real travel times (see "What I'd do with real
GTFS-RT" in the README).

## What is predicted

An ETA to any downstream stop is the sum of stop-to-stop travel times, so the model predicts
one thing: how long this bus will take from stop k to stop k + 1. One model then answers every
horizon, from "next stop" to "ten stops away".

## Training data: `gold.segment_travel_times`

`jobs.eta_features` times every segment every bus actually drove, from silver GPS:

- Pings come every 10 simulated seconds and never exactly at a stop. A stop is passed between
  the last ping short of it and the first ping at or beyond it, and the crossing time is
  interpolated between that pair. Distance along the shape is made monotonic first (GPS
  noise can step it back a few metres).
- Taking exactly that pair matters at a dwell. An earlier version interpolated over every
  first ping at a new distance, which smeared the time a bus waited at a stop over the next
  segment, so a long dwell looked like slow traffic on the road after the stop.
- Rows shorter than 20 m, longer than an hour, or faster than 80 km/h are artefacts and are
  dropped. A Great Expectations suite guards the table like every other gold table.

It is a gold table rather than a step inside training so the same rows can answer analysis
questions ("how long does this segment take at 6 pm?") and be checked before use.

## Features (`spark/common/eta.py`, stored with the model)

| Feature | Why |
|---|---|
| `seg_length_m`, `sched_s` | The segment itself and what the timetable allows for it |
| `hour`, `day_type` | Peak and off-peak, in IST; weekday, Saturday or Sunday (not the day number: a model trained on a few days would place an unseen Tuesday next to whichever day number it sits beside) |
| `seq_frac` | Position along the trip: delay builds along a route |
| `mid_lat`, `mid_lon` | Where the segment is: hotspot corridors are slower |
| `service_class_code` | Ordinary, Vajra, Vayu Vajra... run different timetables |
| `entry_delay_s` | How late the bus already is when it enters the segment |

At serving time the delay and the clock are the bus's own, taken when the ETA is asked, and
the hour moves forward as the predicted arrival does. The API refuses a model whose stored
feature list differs from its own, so training and serving cannot drift apart silently.

## Target and loss

- **Target: ratio of real to timetabled time**, not seconds. Trees predicting seconds have to
  relearn every segment's length; a multiplier generalises across short and long segments.
  Segments the timetable gives zero seconds use their length at the network's typical speed.
- **Squared error, weighted by the timetabled time.** An ETA is a sum, so each segment should
  be predicted at its mean. The first version optimised absolute error, which predicts the
  median; travel times are skewed to the slow side, so the medians summed to an
  under-estimate and lost to the plain historical average ten stops out.

## Evaluation

- **Time-based split.** The last 20 % of segments by time is the test set; the 10 % before it
  drives early stopping. The model always predicts the future from the past, so it is tested
  that way. The split needs history for every hour it tests: trained on one simulated day,
  the test set was 8 to 11 pm, hours the model had never seen, and trees cannot extrapolate
  (it predicted evening-peak times for the quiet late evening and lost to both baselines).
  With two simulated weekdays the test hours have a day of history behind them, which is
  also how it runs for real: the nightly retrain always has yesterday.
- **Two baselines.** *Timetable*: the scheduled time, which is what a stop display shows today.
  *Historical*: the mean observed time for that route, direction, segment and hour in the
  training set (falling back to the segment's mean, then the timetable).
- **Horizons.** Errors add up along a route, so the test also asks every "from stop k, how
  long to stop k + h?" question for h = 1, 3, 5 and 10, with features frozen at stop k, as
  the API sees them.
- **Publish gate.** `jobs.train_eta` writes the model to `serving.ml_models` only if it beats
  the historical baseline on the test set; otherwise the API keeps the previous model, or the
  timetable if there is none.

## Results (simulated data, 2026-12-13)

Trained on 243,352 segments of simulated GPS (a few weekend hours, all of Monday and Tuesday
morning, plus the next 34,764 for early stopping), tested on the 69,530 segments that
followed (Tuesday 14:27 to 23:44 IST). Mean absolute error of the ETA, in seconds:

| Method | 1 stop ahead | 3 stops | 5 stops | 10 stops | Bias per segment |
|---|---|---|---|---|---|
| **XGBoost** | **8.0** | **15.3** | **21.6** | **36.9** | -0.2 |
| Historical average | 8.9 | 16.4 | 22.6 | 37.7 | -0.4 |
| Timetable | 16.6 | 40.9 | 63.9 | 120.0 | -7.1 |

What this says, honestly:

- **Both data-driven methods halve the timetable's error, and the gap grows with distance**
  (120 s against 37 s ten stops out), because the timetable ignores the peak and hotspot
  slow-downs the simulator applies.
- **XGBoost beats the historical lookup by about 10 % per segment, and by little at 10
  stops.** The simulator's traffic is a small set of multipliers by hour and place (ADR
  0004), which is exactly what a per-segment, per-hour average memorises. The model's edge
  is that it generalises: it shares what it learns across segments, so it handles segments
  and hours with thin history, where the lookup falls back to coarser averages.
- **Feature importance** (gain share): timetabled time 0.32, segment length 0.16, location
  0.17 (latitude and longitude), hour 0.09, service class 0.08, position along the trip
  0.08, delay so far 0.06, day type 0.05.
- With real GPS, where traffic interacts with weather, events and incidents, the gap to the
  lookup would be the number to watch; this set-up is ready to measure it.

## Serving

- The model is about 6 MB of XGBoost UBJSON (binary JSON; around 190 trees of depth 9) in a
  `BYTEA` column, next to its features and test metrics. The API reloads the newest version at most once a minute, so a nightly
  retrain needs no restart, and the Pipeline page shows the published model's scores.
- `GET /vehicles/{id}/eta` predicts all of the bus's next segments in one batch (the first
  one only for the part still ahead). Each segment gets the hour the bus will reach it,
  which depends on the predictions, so it predicts once on the timetable's clock and again
  only if the model's own clock moves a segment into another hour. The whole request,
  database included, takes about 30 to 90 ms. The live map's
  bus drawer shows each arrival time and how far it is from the timetable.
- Airflow's nightly `performance` DAG rebuilds the mart, checks it, and retrains after the
  export.

## Alternatives not taken

- **A model of the whole trip** (one prediction per origin-destination pair): needs a row per
  pair, and does not reuse what one segment teaches about the next route through it.
- **Sequence models (LSTM, transformer over the route).** Far more data and serving machinery
  for a stretch goal; gradient-boosted trees train in under a minute here and explain
  themselves through feature importance.
- **Kalman filters on headway.** A good fit for real feeds with sparse pings, unnecessary with
  10-second simulated pings.
