# Presentation notes

## 1. Start with the listener's task

“Our starting point is simple: choose a song you know and find songs to try next.
We kept the page close to the reference screenshots so the recommendation logic
does not make the interface harder to use.”

Demo: type part of a title, narrow by artist, and select the intended recording.
Mention that the matching list resolves duplicate titles; it does not use a
trained spelling-correction system.

## 2. Explain hybrid in one example

“Hybrid means combining evidence. One suggestion might sound similar, another
might share listeners, and another might connect through an artist or tag. We
calculate these scores directly; we do not train a model.”

Show the balance slider. Explain that it changes weights, not guaranteed diversity.

## 3. Walk through the pipeline

Show the architecture diagram. Explain the two input files and the distinction
between original track IDs and Spotify IDs. Point out that Spark processes the
listening table once and saves Parquet results. The interface reads an indexed
catalog rather than rerunning those joins.

## 4. Show an actual explanation

Open the scoring details for one result. Describe only the signals that were
available. If the page says graph relationships are unavailable, say that this
demo is using the remaining signals. Do not call that a verified full graph run.

Try a preview only if available. If it fails, show the Spotify link and explain
that preview availability is outside the recommender's control.

## 5. Explain the graph

“Nodes represent things: songs, artists, tags, genres, and listeners. Lines
represent recorded relationships. The picture shows a small bounded neighborhood,
not the entire dataset, and a connection is not proof that a listener will like
the song.”

## 6. Present measured evidence

Use the counts and statuses in `results/` and `docs/verification.md`. Distinguish
song rows, distinct tracks, user–song records, and total plays. Explain one metric:
“Recall@10 asks whether the songs we hid appear in the first ten suggestions.”

Only discuss an improvement when a completed comparison supports it. A graph can
add useful relationships, but it can also repeat evidence already captured by
shared listeners. Mention missing measurements explicitly.

For the completed 100-user test, say: “Shared listeners recovered 30 of the hidden
songs. The two-signal hybrid recovered 14, and adding the graph recovered 15.
That is one extra hit over the two-signal hybrid, but it does not beat listeners
alone. We would need a larger, representative evaluation before generalizing.”

## 7. Finish with practical limits

Discuss candidate caps, missing metadata, expired previews, and the limits of a
single-machine benchmark. A useful next experiment is to compare the same held-out
users with and without graph evidence while holding every other setting fixed.
