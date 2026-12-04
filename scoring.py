"""Explicit, reproducible similarities; no model fitting."""
import math
from music.data import FEATURES


def content(left, right):
    common = [key for key in FEATURES if left.get(key) is not None and right.get(key) is not None]
    audio = 1 - math.sqrt(sum((left[k]-right[k])**2 for k in common)/len(common)) if common else None
    a, b = set(left.get('tags', [])), set(right.get('tags', []))
    tags = len(a & b)/len(a | b) if a and b else None
    available = [(s, w) for s, w in [(audio, .8), (tags, .2)] if s is not None]
    return sum(s*w for s, w in available)/sum(w for _, w in available) if available else None


def blend(signals, weights):
    available = [(signals[key], weight) for key, weight in weights.items()
                 if signals.get(key) is not None and weight > 0 and math.isfinite(signals[key])]
    return sum(max(0, min(1, s))*w for s, w in available)/sum(w for _, w in available) if available else 0


def recommend(catalog, seeds, count=10, balance=.5, graph=None, method='hybrid'):
    seeds = sorted(set(seeds))
    if not seeds:
        return []
    seed_songs = [catalog.song(seed) for seed in seeds]
    if any(song is None for song in seed_songs):
        raise ValueError('A selected song is no longer in the catalog. Search and select it again.')
    if not 0 <= balance <= 1:
        raise ValueError('The recommendation balance must be between zero and one.')
    if method == 'popularity':
        scores = {key: {'popularity': value} for key, value in catalog.popular(count+len(seeds)).items()}
        weights = {'popularity': 1}
    else:
        listening = [catalog.neighbors(seed) if method != 'content' else {} for seed in seeds]
        relationships = [graph.related(seed) if graph and method == 'hybrid' else {} for seed in seeds]
        candidates, means = set(), None
        if method != 'listening':
            from music.content_index import ContentIndex
            if not hasattr(catalog, 'content_index'):
                catalog.content_index = ContentIndex(catalog.songs())
            candidates, means = catalog.content_index.candidates_and_means(seed_songs)
        candidates.update(key for neighbors in listening for key in neighbors)
        candidates.update(key for neighbors in relationships for key in neighbors)
        scores = {}
        for key in candidates - set(seeds):
            similarity = None
            if means is not None:
                position = catalog.content_index.positions.get(key)
                if position is None: continue
                similarity = float(means[position])
                if not math.isfinite(similarity): similarity = None
            scores[key] = {'content': similarity,
                           'listening': sum(n.get(key, 0) for n in listening)/len(seeds) if any(listening) else None,
                           'graph': sum(n.get(key, 0) for n in relationships)/len(seeds) if any(relationships) else None}
        weights = {'content': .8*balance, 'listening': .8*(1-balance), 'graph': .2}
        if method == 'content': weights = {'content': 1}
        elif method == 'listening': weights = {'listening': 1}
        elif method == 'content_listening': weights = {'content': balance, 'listening': 1-balance}
        elif method != 'hybrid': raise ValueError(f'Unknown method: {method}')
        if method in {'hybrid', 'content_listening'} and not any(listening):
            weights['content'] = max(weights.get('content', 0), .8)
    ranked = [(blend(signals, weights), key, signals) for key, signals in scores.items() if key not in seeds]
    results = []
    seen_spotify = {song['spotify_id'] for song in seed_songs if song.get('spotify_id')}
    for score, key, signals in sorted(ranked, key=lambda row: (-row[0], row[1])):
        if score <= 0:
            continue
        song = catalog.song(key)
        spotify_id = song.get('spotify_id')
        if spotify_id and spotify_id in seen_spotify:
            continue
        if spotify_id: seen_spotify.add(spotify_id)
        evidence = []
        for signal, explanation in [('content', 'similar audio features or tags'), ('listening', 'shared listeners in the training records'),
                                    ('graph', 'nearby artist, tag, genre, or listener relationships'), ('popularity', 'many training listeners')]:
            if signals.get(signal, 0) and weights.get(signal, 0): evidence.append(explanation)
        results.append({'song': song, 'score': score, 'signals': signals,
                        'explanation': 'Suggested because of ' + ', '.join(evidence) + '.'})
        if len(results) >= count: break
    return results
