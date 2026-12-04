"""A reproducible validation choice followed by an untouched test comparison."""
import argparse
import hashlib
import heapq
import json
import math
import time
from pathlib import Path

import numpy as np
import pyarrow.dataset as ds

from music.engine import RecommendationEngine, identity
from music.evaluation import metrics
from music.scoring import content, recommend
from music.store import Catalog, parquet_rows, training_fingerprint


def sample_key(user, seed):
    return hashlib.sha256(f'{seed}:{user}'.encode()).hexdigest()


def sample_users(root, split, count, seed):
    selected = heapq.nsmallest(count, parquet_rows(root / 'interactions' / f'split={split}'),
                              key=lambda r: (sample_key(r['user_id'], seed), r['user_id']))
    targets = {r['user_id']: r['track_id'] for r in selected}
    observed = {user: [] for user in targets}
    training = ds.dataset(root / 'interactions' / 'split=train', format='parquet')
    for batch in training.to_batches(columns=['user_id', 'track_id'], filter=ds.field('user_id').isin(list(targets))):
        for row in batch.to_pylist():
            observed[row['user_id']].append(row['track_id'])
    # Match the app's five-song starting basket. Hidden tracks never select seeds.
    examples = []
    for user, target in targets.items():
        seeds = sorted(observed[user], key=lambda k: (sample_key(user+':'+k, seed), k))[:5]
        if target in seeds:
            raise ValueError('A held-out song was found in the training seeds.')
        examples.append((seeds, target))
    return examples, hashlib.sha256('\n'.join(sorted(targets)).encode()).hexdigest()


def summarize(rows, total_songs):
    timings = [r['seconds'] for r in rows]
    output = {key: float(np.mean([r[key] for r in rows])) for key in
              ['recall_at_10', 'ndcg_at_10', 'returned', 'artist_variety', 'duplicate_rate', 'novelty_proxy']}
    similarities = [r['similarity'] for r in rows if r['similarity'] is not None]
    output.update(intra_list_similarity=float(np.mean(similarities)) if similarities else None,
                  similarity_users=len(similarities), catalog_coverage=len({k for r in rows for k in r['ids']})/total_songs,
                  median_seconds=float(np.median(timings)), p95_seconds=float(np.percentile(timings, 95)))
    return output


def benchmark_requests(root, config, examples):
    """Time different requests with separate caches for each method.

    Sharing one engine between the two PageRank variants would let whichever ran
    second reuse the first variant's evidence. Isolated engines avoid that bias.
    Index construction is excluded here and measured separately as a cold start.
    """
    from music.content_index import ContentIndex
    result = {}
    for name in ['Original two-signal', 'Listening only', 'PageRank without variety', 'Upgraded with variety']:
        catalog = Catalog(Path(root) / 'catalog.sqlite')
        try:
            engine = None
            if name == 'Original two-signal':
                catalog.content_index = ContentIndex(catalog.songs())
            elif name != 'Listening only':
                engine = RecommendationEngine(Path(root) / 'catalog.sqlite')
            times = []
            for seeds, _ in examples:
                started = time.perf_counter()
                if engine:
                    engine.recommend(seeds, balance=config['balance'], variety=0 if name == 'PageRank without variety' else config['variety'])
                else:
                    recommend(catalog, seeds, method='content_listening' if name == 'Original two-signal' else 'listening')
                times.append(time.perf_counter()-started)
            result[name] = {'median_seconds': float(np.median(times)), 'p95_seconds': float(np.percentile(times, 95))}
        finally:
            catalog.close()
    return result


def run(root, destination, test_users=500, validation_users=100, seed=42):
    root, destination = Path(root), Path(destination)
    if min(test_users, validation_users) < 1:
        raise ValueError('Choose at least one user for each split.')
    catalog = Catalog(root / 'catalog.sqlite')
    try:
        actual = catalog.db.execute("SELECT value FROM metadata WHERE key='training_fingerprint'").fetchone()
        fingerprint = training_fingerprint(root)
        if not actual or actual[0] != fingerprint:
            raise ValueError('Rebuild the catalog from this training partition before evaluation.')
        print('Loading immutable song index', flush=True)
        load_start = time.perf_counter()
        engine = RecommendationEngine(root / 'catalog.sqlite')
        index_seconds = time.perf_counter()-load_start
        validation, validation_hash = sample_users(root, 'validation', validation_users, seed)
        configs = [{'balance': balance, 'variety': .3} for balance in [.15, .35, .6]]
        trials = []
        for config in configs:
            values = []
            for seeds, target in validation:
                rows = engine.recommend(seeds, **config)
                values.append(metrics([r['song']['track_id'] for r in rows], [target])['ndcg_at_10'])
            trials.append({**config, 'ndcg_at_10': float(np.mean(values))})
            print('Validation:', trials[-1], flush=True)
        # Deterministic tie breaking keeps the first configuration. Test is not read yet.
        chosen = max(trials, key=lambda t: t['ndcg_at_10'])
        config = {k: chosen[k] for k in ['balance', 'variety']}
        test, test_hash = sample_users(root, 'test', test_users, seed+1)
        listeners = dict(catalog.db.execute('SELECT id,listeners FROM popularity'))
        maximum = max(listeners.values(), default=1)
        records = {name: [] for name in ['Original two-signal', 'Listening only', 'PageRank without variety', 'Upgraded with variety']}
        for number, (seeds, target) in enumerate(test, 1):
            methods = {
                'Original two-signal': lambda: recommend(catalog, seeds, method='content_listening'),
                'Listening only': lambda: recommend(catalog, seeds, method='listening'),
                'PageRank without variety': lambda: engine.recommend(seeds, balance=config['balance'], variety=0),
                'Upgraded with variety': lambda: engine.recommend(seeds, **config),
            }
            # Rotate order to reduce systematic timing advantages from shared caches.
            order = list(methods)
            order = order[number % 4:]+order[:number % 4]
            for name in order:
                started = time.perf_counter()
                result = methods[name]()
                seconds = time.perf_counter()-started
                songs = [r['song'] for r in result]
                ids = [s['track_id'] for s in songs]
                similarities = [s for i, a in enumerate(songs) for b in songs[i+1:] if (s := content(a, b)) is not None]
                count = len(songs)
                records[name].append({**metrics(ids, [target]), 'seconds': seconds, 'ids': ids, 'returned': count,
                    'similarity': float(np.mean(similarities)) if similarities else None,
                    'artist_variety': len({s['artist'].casefold() for s in songs})/max(count, 1),
                    'duplicate_rate': (count-len({identity(s) for s in songs}))/max(count, 1),
                    'novelty_proxy': float(np.mean([1-math.log1p(listeners.get(k, 0))/math.log1p(maximum) for k in ids])) if ids else 0})
            if number % 25 == 0:
                print(f'Test users: {number}/{len(test)}', flush=True)
        # Separate cold engine + request from repeated requests. No preview network I/O.
        timing_seed = test[0][0]
        started = time.perf_counter()
        fresh_engine = RecommendationEngine(root / 'catalog.sqlite')
        fresh_engine.recommend(timing_seed, **config)
        cold = time.perf_counter()-started
        warm = []
        for _ in range(30):
            started = time.perf_counter()
            fresh_engine.recommend(timing_seed, **config)
            warm.append(time.perf_counter()-started)
        rng = np.random.default_rng(seed)
        # Paired bootstrap: both methods answer the same test users.
        # Restore original user order: records were appended once per user for each method.
        delta = np.asarray([b['recall_at_10']-a['recall_at_10'] for a, b in zip(records['Original two-signal'], records['Upgraded with variety'])])
        bootstrap = rng.choice(delta, size=(2000, len(delta)), replace=True).mean(axis=1)
        report = {'test_users': len(test), 'validation_users': len(validation), 'seed': seed,
                  'protocol': 'Uniform hash sample of eligible users; at most five deterministic training seeds per user; one hidden song per split. Validation chooses balance, then untouched test compares all methods. Test uses sampling seed+1.',
                  'training_fingerprint': fingerprint, 'validation_user_digest': validation_hash, 'test_user_digest': test_hash,
                  'validation_trials': trials, 'selected_settings': config,
                  'methods': {name: summarize(rows, len(engine.songs)) for name, rows in records.items()},
                  'paired_recall_difference_95pct_bootstrap': list(map(float, np.percentile(bootstrap, [2.5, 97.5]))),
                  'latency': {'index_load_seconds': index_seconds, 'cold_engine_and_request_seconds': cold,
                              'warm_repeated_request_median_seconds': float(np.median(warm)),
                              'warm_repeated_request_p95_seconds': float(np.percentile(warm, 95)), 'warm_repeats': 30},
                  'limitations': ['Local timings exclude browser rendering and optional audio preview network checks.',
                    'Novelty proxy is one minus log(1+listener count) divided by log(1+maximum listener count); it is not observed user satisfaction.',
                    'Original two-signal is the old content/listening ranker. Historical Neo4j hybrid results use a different 100-user protocol and are not a direct before/after comparison.',
                    'Local PageRank runs on a bounded candidate graph, not the complete Neo4j graph.',
                    'Candidate pool and five-seed limit can miss relevant songs. Accuracy estimates are sample results.']}
        isolated = benchmark_requests(root, config, test[:30])
        for name, timing in isolated.items():
            for metric in ['median_seconds', 'p95_seconds']:
                report['methods'][name]['mixed_shared_cache_'+metric] = report['methods'][name][metric]
                report['methods'][name][metric] = timing[metric]
        report['comparison_timing_scope'] = 'First 30 test users, preloaded metadata indexes, separate engine per method, distinct request combinations; browser and previews excluded. Mixed shared-cache evaluation timings are retained separately and are not fair method speed comparisons.'
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
        return report
    finally:
        catalog.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', default='artifacts')
    parser.add_argument('--output', default='results/upgraded_evaluation.json')
    parser.add_argument('--users', type=int, default=500)
    parser.add_argument('--validation-users', type=int, default=100)
    args = parser.parse_args()
    run(args.artifacts, args.output, args.users, args.validation_users)
