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
  that way. An early run on half a simulated day tested on hours the training set had never
  seen and lost to both baselines; a full simulated weekday fixed the coverage, not the split.
- **Two baselines.** *Timetable*: the scheduled time, which is what a stop display shows today.
  *Historical*: the mean observed time for that route, direction, segment and hour in the
  training set (falling back to the segment's mean, then the timetable).
- **Horizons.** Errors add up along a route, so the test also asks every "from stop k, how
  long to stop k + h?" question for h = 1, 3, 5 and 10, with features frozen at stop k, as
  the API sees them.
- **Publish gate.** `jobs.train_eta` writes the model to `serving.ml_models` only if it beats
  the historical baseline on the test set; otherwise the API keeps the previous model, or the
  timetable if there is none.

## Results (simulated data, RESULTS_DATE)

RESULTS_TABLE

## Serving

- The model is a few hundred KB of XGBoost JSON in a `BYTEA` column, next to its features and
  test metrics. The API reloads the newest version at most once a minute, so a nightly
  retrain needs no restart, and the Pipeline page shows the published model's scores.
- `GET /vehicles/{id}/eta` predicts the bus's next stops one segment at a time (the first one
  only for the part still ahead), about a millisecond per segment on one core. The live map's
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
