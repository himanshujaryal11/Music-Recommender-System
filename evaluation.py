"""Held-out evaluation with no interaction-derived test evidence in ranking."""
import json
import heapq
import math
import logging
import time
from pathlib import Path
from music.scoring import recommend, content
from music.store import Catalog, parquet_rows, training_fingerprint


def metrics(predicted, expected, k=10):
    ranked = list(dict.fromkeys(predicted))[:k]
    expected = set(expected)
    if not expected: return {'recall_at_10': 0, 'ndcg_at_10': 0}
    hits = [i for i, key in enumerate(ranked) if key in expected]
    ideal = sum(1/math.log2(i+2) for i in range(min(k, len(expected))))
    return {'recall_at_10': len(hits)/len(expected), 'ndcg_at_10': sum(1/math.log2(i+2) for i in hits)/ideal}


def evaluate(root, max_users=100, split='test', graph=None):
    root = Path(root)
    if graph:
        if not graph.matches_training(training_fingerprint(root)):
            raise ValueError('Graph does not match this evaluation directory. Import its training partition first.')
    if max_users < 1: raise ValueError('Choose at least one evaluation user.')
    import pyarrow.dataset as ds
    held_out = ds.dataset(root / 'interactions' / f'split={split}', format='parquet')
    # The splitter writes exactly one held-out song per eligible user per split.
    # Keep only the requested users; filter their training rows in Arrow batches.
    eligible = held_out.count_rows()
    selected = heapq.nsmallest(max_users, parquet_rows(root / 'interactions' / f'split={split}'), key=lambda row: row['user_id'])
    targets = {row['user_id']: {row['track_id']} for row in selected}
    users = sorted(targets)
    observed = {user: [] for user in users}
    training = ds.dataset(root / 'interactions' / 'split=train', format='parquet')
    for batch in training.to_batches(columns=['user_id','track_id'], filter=ds.field('user_id').isin(users), batch_size=4096):
        for row in batch.to_pylist(): observed[row['user_id']].append(row['track_id'])
    methods = ['popularity', 'content', 'listening', 'content_listening'] + (['hybrid'] if graph else [])
    catalog = Catalog(root / 'catalog.sqlite')
    fingerprint = catalog.db.execute("SELECT value FROM metadata WHERE key='training_fingerprint'").fetchone()
    if not fingerprint or fingerprint[0] != training_fingerprint(root):
        catalog.close()
        raise ValueError('The serving catalog is from another training run. Rebuild it before evaluation.')
    totals = {method: {'recall_at_10': 0, 'ndcg_at_10': 0, 'seconds': 0, 'returned': 0, 'diversity': 0, 'diversity_users': 0} for method in methods}
    coverage = {method: set() for method in methods}
    try:
        for user_number, user in enumerate(users,1):
            seeds = sorted(observed[user])
            expected = targets[user]
            assert not set(seeds) & expected
            for method in methods:
                started = time.perf_counter()
                result = recommend(catalog, seeds, 10, graph=graph, method=method)
                total = totals[method]
                total['seconds'] += time.perf_counter()-started
                predicted = [row['song']['track_id'] for row in result]
                for key, value in metrics(predicted, expected).items(): total[key] += value
                total['returned'] += len(predicted)
                coverage[method].update(predicted)
                similarities = [s for i, left in enumerate(result) for right in result[i+1:] if (s := content(left['song'], right['song'])) is not None]
                if similarities:
                    total['diversity'] += sum(1-s for s in similarities)/len(similarities)
                    total['diversity_users'] += 1
            if user_number % 10 == 0:
                logging.info('Evaluated %s of %s users on %s',user_number,len(users),split)
        songs = catalog.db.execute('SELECT count(*) FROM songs').fetchone()[0]
        for method, total in totals.items():
            for key in ('recall_at_10', 'ndcg_at_10', 'seconds', 'returned'): total[key] /= max(1, len(users))
            total['diversity'] = total['diversity']/total['diversity_users'] if total['diversity_users'] else None
            total['catalog_coverage'] = len(coverage[method])/max(1, songs)
        result = {'split': split, 'eligible_users': eligible, 'evaluated_users': len(users), 'user_selection': 'First user IDs in lexical order; bounded evaluation, not a random population estimate',
                  'methods': totals, 'full_graph_hybrid_status': 'measured' if graph else 'not measured: Neo4j was not supplied'}
        (root / 'evaluation.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        return result
    finally:
        catalog.close()
