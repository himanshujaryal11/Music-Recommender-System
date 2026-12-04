# Original project report

This file describes the initial version. The current submission is
[the upgraded Word report](../submission/Music_Recommendation_Upgraded_Report.docx).
See [the upgrade history](../submission/Project_Upgrade_History.md) for later changes.
Session feedback now shapes the next request, without training a model.

## Problem and scope

A listener often knows one song they like but does not know what to try next.
This project accepts one song, or up to five songs, and compares several kinds
of evidence. It is a static-data course project. It does not claim to reproduce
Spotify's production recommender or learn a person's preferences over time.

## Data and preparation

The only source is the specified Kaggle dataset. One CSV describes songs; the
other records how many times users listened to tracks. Actual measured counts
belong in the accompanying inspection output. The title “Million Song Dataset”
is not used as a row count.

The original track ID connects the files. A Spotify ID has a different purpose:
it opens the recording on Spotify. Preserving both makes the join auditable.
Invalid play counts and unmatched tracks are accounted for separately. Repeated
user–song counts use their maximum because adding repeated exports can overstate
listening. This decision is documented so somebody can change it if better source
information becomes available.

## Method with examples

Content similarity receives two songs' available audio features and tags. If
both have similar energy and tempo, their distance is small. A small distance
becomes a large similarity. Tags add a separate set-overlap comparison. Missing
features reduce the evidence rather than pretending that missing values are zero.

Shared-listener similarity receives training interactions. If listeners who
played song A also played song B, B can become a candidate for A. A person with
a very large library contributes less weight. Restricting each person's library
before generating pairs keeps processing bounded, at the cost of some coverage.

Graph relevance receives a song ID. It follows relationships through an artist,
tag, genre, or training listener to nearby songs. For example, two songs connected
to the same artist can receive relationship evidence even with limited listening
overlap. Traversal limits protect the application from very large neighborhoods.

The final ranking receives all available scores. A manually chosen weighted
average gives each candidate a combined score. The interface slider lets a user
favor similar sound or shared listeners. The project calls this a balance control
because no rule guarantees that moving it increases diversity.

## Why these tools

Spark handles table cleaning, joins, aggregations, and pair generation without
collecting the full history in Python. Parquet avoids redoing that work on every
run. SQLite provides a portable serving index. Neo4j makes relationships available
for bounded queries and the graph view. Streamlit provides straightforward input
controls and preview players. Plotly supplies readable data charts, while PyVis
lets students inspect individual relationship nodes.

Kafka is unnecessary for files that are not arriving as a live stream. HDFS is
not needed for the current single-machine deployment. No trained model, dense
user–song matrix, or complete song-pair table is constructed.

## Evaluation and limitations

The comparison must use the same held-out interactions for each method. Each
evaluated user's observed training songs are the starting point, and their
held-out songs are the targets. Interaction-derived statistics and graph edges
must come from training only. Validation is available before test evaluation;
the current weights are configured manually rather than fitted on the test set.

Recall and ranking metrics describe recovery of recorded listening, not whether
a person would enjoy the music. Missing interactions are not dislikes. Candidate
caps, missing metadata, nonrandom evaluation-user selection, and incomplete
preview availability limit the conclusions. The graph partly overlaps with
shared-listener evidence, so an improvement must be measured rather than assumed.

Consult `verification.md` and the measured files in `results/` before presenting
any outcome. Unavailable infrastructure is recorded as unverified, not as a
successful experiment. A single-laptop benchmark does not establish distributed
scalability, and a rendered audio control does not establish successful playback.

## Measured test comparison

The completed test used the first 100 eligible user IDs in lexical order out of
535,041 eligible users. Each user's training songs were seeds; one test song
per user was held out. The configured weights remained unchanged after observing
test results. This is a small convenience sample, not a statistical population estimate.

| Method | Recall@10 | NDCG@10 | Catalog coverage | Diversity |
|---|---:|---:|---:|---:|
| Popularity | 0.06 | 0.0278 | 0.0513% | 0.3815 |
| Content | 0.00 | 0.0000 | 0.5012% | 0.0851 |
| Shared listeners | 0.30 | 0.1953 | 1.5449% | 0.3361 |
| Content plus listeners | 0.14 | 0.1125 | 0.6235% | 0.0971 |
| Full graph-enhanced hybrid | 0.15 | 0.1242 | 0.7202% | 0.1080 |

Diversity here is the average content distance between recommended songs. A
larger value means a list varies more in these features; it does not mean it is better.

Adding graph evidence recovered one additional held-out song compared with the
two-signal hybrid, but shared listeners alone recovered twice as many as the full
hybrid. We therefore cannot claim that adding more signals always improves quality.
The zero content-only recall also shows that similar audio and tags did not recover
these particular held-out choices. It does not prove that the songs sound unrelated.

Average recommendation time per evaluated user was about 0.66 seconds for content,
0.03 seconds for listeners, 0.67 seconds for the two-signal hybrid, and 1.17 seconds
for the full hybrid. These requests use all observed training seeds and cached
metadata within the evaluation process; they are not identical to cold UI requests.
The full UI separately returned ten recommendations for Love Story using the graph
in 0.96 seconds and rendered its connections without an application exception.

## Local scale measurements

| Interaction share | Matched pairs | Users | Spark processing (s) | Fresh graph import (s) | Median full-hybrid request (s) |
|---|---:|---:|---:|---:|---:|
| 10% | 970,137 | 458,244 | 120.20 | 80.55 | 0.087 |
| 25% | 2,427,497 | 694,709 | 154.81 | 102.16 | 0.058 |
| 50% | 4,856,872 | 854,101 | 267.69 | 235.48 | 0.062 |
| 100% | 9,711,301 | 962,037 | 950.49 | 524.35 | 0.072 |

The 100% processing measurement reuses the completed full run. Processing includes
reading the full CSV files before selecting each subset. The machine was shared with
other work, so these observations do not establish a scaling law or multi-machine capacity.
Graph imports used fresh isolated databases with a 512 MB heap and 256 MB page cache.
Graph startup is excluded. Request medians use ten single-song requests and include
a cold first metadata-index build followed by nine requests that reuse that index.
See results/benchmark.json for per-request timings, coverage, memory scope, and workload notes.
