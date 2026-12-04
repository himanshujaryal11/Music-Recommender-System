# How a song becomes a recommendation

```mermaid
flowchart TD
    A[Source CSV files] --> B[Spark cleaning and inspection]
    B --> C[Training validation and test split]
    B --> M[Song metadata]
    C --> T[Training interactions]
    C --> H[Hidden validation and test targets]
    T --> P[Saved neighbour and popularity tables]
    M --> S[SQLite catalog]
    P --> S
    M --> G[Neo4j relationship store]
    T --> G
    G --> V[Optional connections explorer]
    U[Selected songs and session likes] --> R[Cached content and listener candidates]
    S --> R
    R --> Q[Bounded local personalized PageRank]
    Q --> W[Percentile calibration and adaptive combination]
    W --> X[Filters duplicate checks and MMR variety]
    F[Activity artist limits dislikes and seen songs] --> X
    X --> L[Explained playlist and CSV export]
    X --> E[Offline comparison]
    H --> E
    E --> D[Aggregate Tableau report and presentation results]
```

For example, choosing Love Story supplies its original track ID. The index compares
its features and reads saved listening neighbours. Personalized PageRank follows
connections inside the candidate graph while returning to the selected songs.
The combined score ranks the evidence. MMR then chooses a list that balances
relevance with repetition. A dislike excludes a recording on the next request.

The cached index uses the catalog path, size, and modification time as its version.
Public evidence caches are bounded. Session likes, dislikes, and seen IDs remain
in Streamlit session state and never update the source dataset. The local graph
uses saved training neighbours plus weak artist and tag links. It does not query
Neo4j for each recommendation. The optional explorer reuses a pooled driver and
checks the graph training fingerprint before displaying connections.

Only training interactions build listening evidence. Hidden targets lead to
evaluation, never to popularity, neighbours, or graph listening edges. Validation
chooses balance before the final test. The original live-Neo4j ranker is preserved
in `music/scoring.py` for historical comparisons.
