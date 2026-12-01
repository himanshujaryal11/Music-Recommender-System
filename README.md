# Graph-Enhanced Hybrid Music Recommendation System

Search for a song, choose the right artist, and get a short list of songs to try.
Available previews play in the page. A Spotify link is shown when the dataset
has a valid Spotify track ID. The interface follows the supplied screenshots.

This is a course project about combining evidence. **Hybrid** means that the
ranking combines more than one signal. It uses audio and tag similarity, shared
listeners, and stored relationships. It does not train a machine-learning model.

Read [verification.md](docs/verification.md) for what was actually run here.
The files under `results/` contain measurements, not example performance claims.

## October upgrade

The app now uses personalized PageRank, a graph score that repeatedly returns to
selected songs while following saved connections. It runs on a bounded local
song graph made from training neighbours and metadata. Neo4j still powers the
optional connections explorer, but a recommendation no longer waits for it.
No trained model or Neo4j Graph Data Science plugin is required.

A separate variety slider uses maximal marginal relevance (MMR): each next song
balances relevance against similarity to songs already selected. This encourages
variation; it does not guarantee that every pair has low correlation. The optional
two-per-artist limit is strict and can produce fewer results.

Try **Love Stroy** to see spelling suggestions, then select the intended recording.
Add three favourites for a broader starting point. “More like this” adds a song to
your session preferences; “Skip this song” excludes it from your next request.
Feedback changes the next list when you press Get Recommendations. It does not
retrain anything or modify the source dataset. Use the clear button to reset it.

Calm means energy at most 0.4, Workout means energy at least 0.7, and Upbeat means
valence at least 0.6. Valence describes musical positivity. These rules do not
infer a listener's emotional state. Missing required features fail that filter.
Freshness excludes previously displayed songs only within this browser session.
CSV export contains song names, Spotify links, and available durations. The time
limit option uses the source duration_ms field to select songs without exceeding
your chosen minutes. It may leave unused time and skips unknown durations.
For an existing prepared catalog, run `python -m music.cli catalog` once to retain
durations from the saved song metadata; a new Spark run is not required.

The shared index is cached by catalog path, size, and modification time. Candidate
evidence is cached in bounded memory; personal feedback is applied per request.
Replacing the catalog creates a new index. Cached SQLite reads use a fresh
connection, avoiding a connection shared between Streamlit threads. Audio checks
are opt-in, cached, and run with at most four workers. Stats load only when chosen.
Neo4j's connections explorer reuses a bounded driver connection pool.

Run the new reproducible comparison after preparing the full catalog:

```sh
python -m music.upgrade_evaluation --users 500 --validation-users 100
```

It checks the training fingerprint, chooses settings using validation data, then
compares the old two-signal ranker, listening alone, PageRank without variety, and
the upgraded ranker on identical test users. It reports recall, ranking quality,
within-list similarity, artist variety, coverage, a popularity-based novelty
proxy, duplicate rate, median/p95 request times, and a paired bootstrap interval.
Historical 100-user Neo4j results use a different protocol and stay separate.

See [the upgrade history](submission/Project_Upgrade_History.md) for a simple
before-and-after explanation with examples, including remaining limitations.

## Latest submission files

Use these upgraded files in `submission/`:

- `Music_Recommendation_Upgraded_Report.docx`
- `Music_Recommendation_Upgraded_Presentation_Complete.pptx` (17 slides, 15-minute notes)
- `Music_Recommendation_Upgraded_Dashboard.twbx` (four dashboards)
- `Project_Upgrade_History.md` (every stage, with examples)

The new 500-user test recovered 41 targets with the original two-signal mix,
120 with listening alone, 93 with PageRank without variety, and 94 with variety.
MMR reduced within-list similarity from 0.750 to 0.687 and increased distinct-artist
share from 0.431 to 0.535. Listening alone remains the strongest recovery baseline.
On 30 varied requests with independent caches and preloaded indexes, median
ranking time was about 0.171 seconds for the original mix and 0.355 for the
upgrade. Repeating the same upgraded request took about 0.015 seconds. Caching
helps repeats; the new graph does not make every new request faster.

Run `python scripts/build_tableau_upgraded.py` to rebuild the new workbook after
the result file exists. It keeps the historical dashboards separate from the
new fair comparison. See the updated dashboard guide for definitions and limits.

## Historical report presentation and Tableau dashboard

The `submission/` folder contains the Word report, a packaged Tableau workbook,
and the updated `Music_Recommendation_Presentation_With_Tableau.pptx`. The updated
deck includes a dashboard walkthrough within its 15-minute speaker-note plan.

Open `Music_Recommendation_Dashboard.twbx` in Tableau Desktop. Its two dashboards
compare recommendation quality and runtime using embedded aggregate result tables.
They do not require Python, Neo4j or the raw datasets. See
[the dashboard guide](submission/Tableau_Dashboard_Guide.md) for usage and limits.
Package structure and source values were checked; opening and interaction in
Tableau remain unverified because desktop app access was not approved.

To rebuild the package from saved measured results, run:

```sh
python scripts/build_tableau.py
```

## Start with the data

Download [the specified Kaggle dataset](https://www.kaggle.com/datasets/undefinenull/million-song-dataset-spotify-lastfm).
If Kaggle asks you to sign in, download it in your browser. No credentials belong
in this repository or in chat. Extract only these files into `data/raw/`:

```
data/raw/Music Info.csv
data/raw/User Listening History.csv
```

Keep those source files unchanged. Do not extract the optional audio examples.
The application uses remote preview links and does not save audio.
The dataset's name is not a measurement of its size; inspection reports actual counts.

The full source inspection on 3 October 2026 measured 50,683 distinct original
song IDs, 50,674 distinct Spotify IDs, 962,037 users, and 9,711,301 listening
records. All 30,459 distinct listening-history tracks have metadata. Neither
file has exact duplicate rows. Tags are missing for 1,127 songs; genres for
28,335. See `results/inspection.json` for columns and complete counts.

## Reproducible startup with Docker

Install Docker with Compose and start its engine. Allow several GB of free disk
space for images, source data, Parquet, and the graph. The amount depends on the
number of retained relationships. Copy `.env.example` to `.env` and choose your
own local Neo4j password. The password is read from the environment and ignored by Git.

```sh
docker compose build
docker compose --profile tools run --rm pipeline inspect
docker compose --profile tools run --rm pipeline process
docker compose --profile tools run --rm pipeline catalog
docker compose up -d neo4j
docker compose --profile tools run --rm pipeline graph
docker compose up -d app
```

Open [the local application](http://localhost:8501). The graph browser is at
[localhost:7474](http://localhost:7474). Preparation is an explicit command; it
does not run when somebody clicks a recommendation button.

An import refuses to merge into a previously imported project graph, because
old edges could leak into an evaluation. To deliberately replace project nodes:

```sh
docker compose --profile tools run --rm pipeline graph --replace-graph
```

Use a dedicated Neo4j database. That switch removes nodes labelled `MusicProject`.
It should not be used against somebody else's project graph.

If an import is interrupted, run `python -m music.cli graph --resume-graph`.
It checks the training-file fingerprint and continues from its last committed
batch. The app will not use a graph marked as still importing. Import timings
identify the measured invocation and do not hide time spent before interruption.

## Run Python locally

Use Python 3.12 and Java 17. The locked dependencies include IPython 9.12,
which requires Python 3.12 or newer; Docker uses Python 3.12 as well.
Spark is easiest to run in Linux or Docker;
native Windows also needs compatible Hadoop filesystem support. Create a virtual
environment, then run these commands from this project directory:

```sh
python -m pip install -r requirements-lock.txt
python -m music.cli inspect
python -m music.cli process
python -m music.cli catalog
python -m music.cli graph
python -m streamlit run app.py
```

Set `JAVA_HOME` and `PYSPARK_PYTHON` if the Java or Python runtime is not found.
On native Windows, `python -m music.cli process --portable-parquet` uses Spark
for the computations and streams finished rows through small Arrow batches for
local Parquet writing. This avoids dependence on Hadoop's Windows file writer;
it is slower than distributed writing and is not a distributed storage benchmark.
Set `NEO4J_URI`, `NEO4J_USER`, and `NEO4J_PASSWORD` in your shell for graph access.
Local Python commands do not automatically load `.env`; Compose does.

To try the interface when Spark is unavailable:

```sh
python -m music.cli metadata-catalog
python -m streamlit run app.py
```

This explicitly creates a **content-only** catalog. It has no listening-history
scores or popularity statistics. It is useful for checking the interface, but
it is not a verified run of the full hybrid pipeline. Run `process` and `catalog`
later to replace it with the full serving database.

## What happens to the data?

1. **Inspection** uses Spark to count source rows,
   unique identifiers, missing fields, duplicates, and identifier coverage.
   For example, it checks whether a track in the listening file exists in the
   song file before claiming that the two can be joined.
   `inspect-local` offers a slower disk-backed SQLite alternative without Java.
2. **Spark and Spark SQL** distribute table operations across local worker tasks.
   They clean IDs, join the two files, split listening records, count listeners,
   and generate bounded song pairs. Spark is not used to train a model.
3. **Parquet** saves reusable column-based tables. For example, evaluation can
   read the training partition without rereading the raw CSV file. Eight output
   partitions are the default; adjust them in `pipeline.run` for your machine.
4. **SQLite** holds the serving catalog and bounded neighbor index. A search
   returns at most 40 matches. Streamlit never loads the raw interaction table.
5. **Neo4j** stores songs, artists, tags, genres, and training listeners as nodes,
   with named relationships between them. The original baseline explores at most 30 bridge
   nodes and 50 song neighbors per bridge, then retains 200 candidates.
6. **Streamlit, Plotly, and PyVis** provide the search page, charts, and interactive
   relationship view. The graph display contains at most 40 nodes.

See [the architecture diagram](docs/architecture.md) and
[the project report](docs/project-report.md) for explanations suitable for a presentation.

## Cleaning decisions

- Keep `track_id` and `spotify_id` separate. The first joins dataset records;
  the second opens Spotify. Never substitute one for the other.
- Trim identifier whitespace and discard empty user or track IDs.
- Reject missing, nonnumeric, nonfinite, zero, and negative play counts.
- For repeated user–track records, retain the largest valid count. This avoids
  adding the same export twice; it could undercount if rows represented separate
  sessions. The dataset does not provide enough evidence to infer sessions.
- Choose a stable lexical whole-row winner for duplicate metadata IDs.
- Save valid interactions without metadata in `unmatched/`, outside ranking.
- Keep missing features missing. Never turn an absent tag into a shared “unknown” tag.
- Keep artist, genre, and listener-provided tags as different fields.

## Original score formulas retained for baseline comparisons

The following graph and blend formulas describe `music/scoring.py`, which remains
available to the original evaluator. The current app uses `music/engine.py` and
the PageRank, percentile calibration, adaptive weights, and MMR described above.

**Content:** danceability, energy, acousticness, and valence use their 0–1 range.
Tempo is scaled from 0–250 BPM; loudness from −60–0 dB. Out-of-range values are
treated as missing. Audio similarity is `1 − root mean squared distance` over
available shared features, with equal feature weights. Tag similarity is
**Jaccard similarity**: shared tags divided by all distinct tags. Two songs with
tags `{rock, happy}` and `{rock, live}` have tag similarity `1/3`.
Audio contributes 80% and tags 20%; missing parts are removed and weights rescaled.
The calculation uses a compact array of song features to evaluate distances in
batches. This is an explicit arithmetic optimization, not a learned embedding.
It keeps only per-song totals while combining seeds, not a complete song-pair table.

**Shared listeners:** each user contributes only their 50 highest-count training
songs, ties broken by track ID. Their contribution is `1/log2(activity + 2)`.
Song-pair contributions are summed and divided by the square root of the two
weighted song supports. This is a weighted cosine score between listener sets.
It reduces popular-song and very-active-user dominance. Keep only 200 neighbors
per seed. The cap sacrifices coverage of lower-ranked songs to bound pair growth.
Play counts indicate listening, not explicit ratings; absence is not a dislike.

**Graph:** songs sharing an artist, tag, genre, or training listener receive a
score of `distinct returned bridges / 30`. It remains in 0–1 and uses only bounded
two-step paths. High-degree relationships can be truncated, so this is an
approximation. Graph and listening evidence overlap; evaluation must establish
whether adding the graph helps.

**Blend:** at slider value `b` (0–1), weights are `0.8b` for content,
`0.8(1−b)` for listeners, and `0.2` for graph relationships. Scores are already
bounded, so there is no unstable candidate-specific min–max normalization.
Unavailable signals are removed and remaining weights rescaled. No listening
evidence triggers content fallback even at the listener end of the slider.
The slider changes evidence weights; it is not a diversity control.

For multiple seeds, take the union of candidates. Content is averaged over
available seed comparisons. Listening and graph scores are averaged over all
seeds, with zero for a seed that did not produce that candidate. Remove every
seed, keep one result per original track ID, and suppress repeated Spotify
recordings (including aliases of seeds). Break final ties by original track ID.
Different recordings may still share the same title.

## Original evaluation and preparation measurements

These commands reproduce the historical study. Use `music.upgrade_evaluation`
from the October upgrade section for the larger validation/test experiment.

Unique user–track pairs are deterministically ordered by a seeded hash. Users
with at least five songs contribute one test song and one validation song;
the rest stay in training. Users with fewer songs remain training-only. No
timestamps are assumed. Popularity, co-occurrence, and graph listening edges
use training records only. Metadata may describe held-out songs, but their
held-out listening edges must never enter candidate construction.

```sh
python -m music.cli evaluate --split validation --users 100 --with-graph
python -m music.cli evaluate --split test --users 100 --with-graph
python -m music.cli benchmark --output artifacts/benchmarks
python -m music.cli compare
python -m pytest -q
```

For fresh graph-import timings at all four sizes, run the processing benchmark
first. With an unpacked Neo4j 5.26 distribution and Java 17, run:

```sh
python scripts/benchmark_graphs.py --neo4j-home /path/to/neo4j --java-home /path/to/java17 --work-dir /path/to/scratch
```

This starts a separate local Neo4j process on port 7697 for each size, with a
512 MB heap and 256 MB page cache. It measures fresh imports and ten full-hybrid
requests, then stops only those temporary processes. The application's graph is
untouched. Startup time is outside the graph-import timer. Temporary databases
remain in the chosen scratch directory for inspection; do not commit them.

The five comparisons are popularity, content, shared listeners, content plus
listeners, and the full hybrid. Without `--with-graph`, the fifth result is
explicitly not measured. Evaluation uses every observed training song as a seed.
The default evaluates the first 100 eligible user IDs in lexical order: a bounded,
reproducible convenience sample, not a population-wide estimate.

Recall@10 is the fraction of held-out songs found in ten suggestions. NDCG@10
also rewards placing them nearer the top. Coverage is the fraction of the catalog
recommended to anyone in the evaluated sample. Diversity is mean pairwise
content distance within each recommendation list, excluding unavailable pairs.
It is not a judgment of musical quality.

The benchmark uses nested 10%, 25%, 50%, and 100% hash-selected interaction subsets.
The benchmark command also accepts `--portable-parquet` for this local writer.
Each run reads and cleans the complete source before applying the subset filter,
so these times include a shared CSV-reading cost. The full song metadata catalog
stays available at every size. `--reuse-full artifacts` can reuse the recorded
completed 100% run; the output labels that reuse instead of pretending to rerun it.
It records coverage counts, processing and serving times, and recommendation
latencies. Python memory after a run is not peak memory and excludes the JVM.
Graph import time is written by the separate graph command; subset benchmarking
does not silently replace a graph. The bounded comparison command runs equivalent
deduplication on at most 100,000 records with pandas and Spark, checks that outputs
agree, and includes Spark startup overhead. Smaller workloads may favor pandas.

Set `RUN_SPARK_TESTS=1` to run the Spark leakage and candidate-cap test. Otherwise
it is clearly skipped. Local containers do not demonstrate multi-machine scale.
HDFS is not included: local files are sufficient for this single-machine project.

## Common problems

- **No match:** shorten the title or clear the artist field; select the intended
  recording from the suggestions. Search is case-insensitive substring matching,
  not a spelling-correction model.
- **No preview:** the link may be absent, expired, or blocked. Other recommendations
  still work. A successful header check does not prove audible playback.
- **Graph unavailable:** start Neo4j, check local environment variables, and import
  this run's training data. The app can fall back to the other signals.
- **Not enough results:** choose another seed; never invent unsupported matches.
- **Not enough disk space:** move raw files and artifacts to a larger local drive
  and use `--raw` and `--output`. Preserve the source CSV files.

Direct dependencies are pinned in `requirements.txt`; `requirements-lock.txt`
also pins the transitive packages used during verification. Source attribution is in
[ATTRIBUTION.md](ATTRIBUTION.md). Datasets, generated tables, credentials, and audio
are excluded from Git. Nothing is pushed by the project commands.
