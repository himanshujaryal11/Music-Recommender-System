# Reference and data

The interface was informed by the screenshots supplied with this project and
Himanshu-1703's [Spotify hybrid recommender](https://github.com/Himanshu-1703/spotify-hybrid-recommender-system).
On 3 October 2026, its GitHub API reported no license and its root contained no
LICENSE or repository instruction file. We inspected app.py, data_cleaning.py,
and hybrid_recommendations.py. No source code was copied. This implementation
uses explicit audio distances, bounded shared-listener candidates, and Neo4j.

The only application dataset is [Million Song Dataset + Spotify + Last.fm](https://www.kaggle.com/datasets/undefinenull/million-song-dataset-spotify-lastfm),
published by undefinenull. Obtain it from Kaggle and follow its stated terms.
Dataset files and audio are not redistributed in Git. Tiny artificial records
in tests are test inputs, not a substitute music catalog or measured dataset results.
