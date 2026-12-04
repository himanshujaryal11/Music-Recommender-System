"""Reusable song index, personalized graph ranking, and varied playlists.

Only public catalog evidence is cached. Likes, dislikes, and seen songs are
passed with each request and stay in the caller's session.
"""
import csv
import io
import math
import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import numpy as np

from music.content_index import ContentIndex
from music.data import FEATURES
from music.scoring import content
from music.store import Catalog


def normalized(value):
    return ' '.join(re.findall(r'\w+', (value or '').casefold()))


def identity(song):
    return normalized(song.get('name')), normalized(song.get('artist'))


def percentile_scores(values):
    """Put positive evidence on a comparable scale, preserving ties and zeros."""
    positive = np.sort([v for v in values.values() if v > 0 and math.isfinite(v)])
    return {key: float(np.searchsorted(positive, value, side='right') / len(positive))
            if value > 0 and len(positive) and math.isfinite(value) else 0.0
            for key, value in values.items()}


def personalized_pagerank(nodes, edges, seeds, damping=.85, tolerance=1e-9, iterations=100):
    """Follow weighted links, repeatedly returning to the selected songs.

    Dangling songs (no outgoing links) return their mass to the seed songs.
    Edges are sparse triples; no dense song-by-song matrix is allocated.
    """
    positions = {key: i for i, key in enumerate(nodes)}
    selected = sorted(set(seeds) & positions.keys())
    if not selected:
        return {key: 0.0 for key in nodes}
    if not 0 < damping < 1:
        raise ValueError('The graph damping value must be between zero and one.')
    restart = np.zeros(len(nodes))
    for key in selected:
        restart[positions[key]] = 1 / len(selected)
    valid = [(positions[a], positions[b], w) for a, b, w in edges
             if a in positions and b in positions and w > 0 and math.isfinite(w)]
    source = np.asarray([e[0] for e in valid], dtype=int)
    target = np.asarray([e[1] for e in valid], dtype=int)
    weights = np.asarray([e[2] for e in valid], dtype=float)
    outgoing = np.bincount(source, weights=weights, minlength=len(nodes))
    transition = weights / outgoing[source]
    rank = restart.copy()
    for _ in range(iterations):
        incoming = np.bincount(target, weights=rank[source] * transition, minlength=len(nodes))
        updated = (1-damping)*restart + damping*(incoming + rank[outgoing == 0].sum()*restart)
        if np.abs(updated-rank).sum() < tolerance:
            rank = updated
            break
        rank = updated
    return dict(zip(nodes, map(float, rank)))


def matches_activity(song, activity):
    """These are transparent audio-feature rules, not predictions of emotion."""
    if activity == 'Any':
        return True
    energy, valence = song.get('energy'), song.get('valence')
    if activity == 'Calm':
        return energy is not None and energy <= .4
    if activity == 'Workout':
        return energy is not None and energy >= .7
    if activity == 'Upbeat':
        return valence is not None and valence >= .6
    raise ValueError('Choose Any, Calm, Workout, or Upbeat.')


class RecommendationEngine:
    def __init__(self, path):
        self.path = Path(path)
        catalog = Catalog(path)
        try:
            self.songs = {s['track_id']: s for s in catalog.songs()}
        finally:
            catalog.close()
        self.index = ContentIndex(self.songs.values())

    @lru_cache(maxsize=512)
    def neighbors(self, seed):
        # A fresh connection avoids sharing SQLite connection state across users.
        catalog = Catalog(self.path)
        try:
            return tuple(catalog.neighbors(seed).items())
        finally:
            catalog.close()

    @lru_cache(maxsize=64)
    def sound_scores(self, seed):
        values = self.index.scores(self.songs[seed])
        values.setflags(write=False)
        return values

    def search(self, title='', artist='', limit=40):
        title, artist = normalized(title), normalized(artist)
        direct = [s for s in self.songs.values()
                  if title in normalized(s['name']) and artist in normalized(s['artist'])]
        if direct:
            return sorted(direct, key=lambda s: (s['name'], s['artist'], s['track_id']))[:limit], False
        # Fuzzy matching is a fallback only; users still explicitly choose a song.
        ranked = []
        for song in self.songs.values():
            name, performer = normalized(song['name']), normalized(song['artist'])
            a = SequenceMatcher(None, title, name).ratio() if title else 1
            b = SequenceMatcher(None, artist, performer).ratio() if artist else 1
            if a >= .6 and b >= .6:
                ranked.append((a+b, song['track_id']))
        return [self.songs[key] for _, key in sorted(ranked, key=lambda r: (-r[0], r[1]))[:limit]], True

    @lru_cache(maxsize=24)
    def evidence(self, seeds):
        means, counts = np.zeros(len(self.songs)), np.zeros(len(self.songs))
        listener = Counter()
        supported = 0
        for seed in seeds:
            scores = self.sound_scores(seed)
            valid = np.isfinite(scores)
            means += np.where(valid, scores, 0)
            counts += valid
            neighbors = dict(self.neighbors(seed))
            supported += bool(neighbors)
            for key, value in neighbors.items():
                listener[key] += value / len(seeds)
        means = np.divide(means, counts, out=np.zeros(len(means)), where=counts > 0)
        # Partial selection avoids sorting the full catalog. Include cutoff ties
        # before sorting by ID so equal scores remain reproducible.
        take = min(400, len(means))
        threshold = np.partition(means, len(means)-take)[len(means)-take] if take else 0
        candidates = sorted((str(self.index.ids[i]) for i in np.flatnonzero(means >= threshold)),
                            key=lambda k: (-means[self.index.positions[k]], k))[:take]
        listener_top = sorted(listener, key=lambda k: (-listener[k], k))[:400]
        nodes = sorted((set(candidates) | set(listener_top) | set(seeds)) & self.songs.keys())
        node_set = set(nodes)
        edges = []
        catalog = Catalog(self.path)
        try:
            # One connection and bounded batches replace hundreds of connection
            # handshakes. Window ranking caps each source before transferring rows.
            for start in range(0, len(nodes), 400):
                batch = nodes[start:start+400]
                marks = ','.join('?' for _ in batch)
                query = ('SELECT source,target,score FROM (SELECT source,target,score,'
                         'row_number() OVER (PARTITION BY source ORDER BY score DESC,target) AS rank '
                         f'FROM neighbors WHERE source IN ({marks})) WHERE rank<=30')
                for key, target, score in catalog.db.execute(query, batch):
                    if target in node_set:
                        edges.append((key, target, score))
        finally:
            catalog.close()
        # Bounded metadata links let songs without listening histories participate.
        groups = {}
        for key in nodes:
            song = self.songs[key]
            labels = [('artist', normalized(song['artist']))] + [('tag', t) for t in song.get('tags', [])]
            for label in labels:
                if label[1]:
                    groups.setdefault(label, []).append(key)
        for members in groups.values():
            for i, key in enumerate(members):
                for offset in range(1, min(len(members), 6)):
                    target = members[(i+offset) % len(members)]
                    edges.extend([(key, target, .05), (target, key, .05)])
        graph = personalized_pagerank(nodes, edges, seeds)
        sound = {key: float(means[self.index.positions[key]]) for key in nodes}
        listeners = {key: listener.get(key, 0) for key in nodes}
        # Seeds carry restart mass and must not set the candidate calibration scale.
        keep = set(nodes)-set(seeds)
        calibrated = [percentile_scores({k: values[k] for k in keep}) for values in (sound, listeners, graph)]
        return calibrated, supported / len(seeds)

    def recommend(self, seeds, count=10, balance=.35, variety=.3, max_per_artist=0,
                  liked=(), disliked=(), seen=(), activity='Any', adaptive=True, target_minutes=0):
        if not 0 <= balance <= 1 or not 0 <= variety <= 1 or count < 1 or max_per_artist < 0:
            raise ValueError('Check the recommendation count, balance, variety, and artist limit.')
        if not math.isfinite(target_minutes) or target_minutes < 0:
            raise ValueError('Choose a nonnegative playlist duration.')
        remaining_ms = int(target_minutes * 60000)
        matches_activity({}, activity)  # Validate even when the catalog has no matches.
        seeds = tuple(sorted((set(seeds) | set(liked)) - set(disliked)))
        if not seeds:
            return []
        if any(key not in self.songs for key in seeds):
            raise ValueError('A selected song is missing. Search for it again.')
        signals, support = self.evidence(seeds)
        sound, listener, graph = signals
        # Support means a seed has saved neighbors, not a learned confidence score.
        listener_weight = .8*(1-balance)*(support if adaptive else 1)
        weights = {'content': .8-listener_weight, 'listening': listener_weight, 'graph': .2}
        excluded = set(seeds) | set(disliked) | set(seen)
        excluded_songs = [self.songs[k] for k in excluded if k in self.songs]
        identities = {identity(s) for s in excluded_songs}
        spotify = {s['spotify_id'] for s in excluded_songs if s.get('spotify_id')}
        candidates = []
        for key in sound:
            song = self.songs[key]
            if key in excluded or identity(song) in identities or song.get('spotify_id') in spotify or not matches_activity(song, activity):
                continue
            score = weights['content']*sound[key] + weights['listening']*listener[key] + weights['graph']*graph[key]
            if score > 0:
                candidates.append((score, key))
        candidates.sort(key=lambda row: (-row[0], row[1]))
        candidates = candidates[:200]
        selected, artists, redundancy = [], Counter(), {}
        while candidates and len(selected) < count:
            best = None
            for score, key in candidates:
                song = self.songs[key]
                artist = normalized(song['artist'])
                if target_minutes and (not song.get('duration_ms') or song['duration_ms'] > remaining_ms):
                    continue
                if identity(song) in identities or song.get('spotify_id') in spotify or (max_per_artist and artists[artist] >= max_per_artist):
                    continue
                if selected:
                    similarity = content(song, selected[-1]['song'])
                    redundancy[key] = max(redundancy.get(key, 0), similarity or 0)
                mmr = (1-variety)*score - variety*redundancy.get(key, 0)
                choice = (mmr, score, key)
                if best is None or choice[:2] > best[:2]:
                    best = choice
            if best is None:
                break
            _, score, key = best
            song = self.songs[key]
            closest = max((self.songs[k] for k in seeds), key=lambda s: content(song, s) or 0)
            shared_tags = sorted(set(song.get('tags', [])) & set(closest.get('tags', [])))
            features = sorted((abs(song[f]-closest[f]), f) for f in FEATURES
                              if song.get(f) is not None and closest.get(f) is not None)
            reasons = []
            if features and weights['content'] > 0:
                reasons.append(f"close {features[0][1]} to {closest['name']}")
            if shared_tags and weights['content'] > 0:
                reasons.append('shared tags: '+', '.join(shared_tags[:2]))
            if listener[key] > 0 and listener_weight > 0:
                reasons.append('shared training listeners')
            if graph[key] > 0:
                reasons.append('a connection through the local song graph')
            selected.append({'song': song, 'score': score, 'signals': {'content': sound[key], 'listening': listener[key], 'graph': graph[key]},
                             'weights': weights.copy(), 'explanation': 'Suggested for '+('; '.join(reasons) or 'available catalog evidence')+'.'})
            identities.add(identity(song))
            if song.get('spotify_id'):
                spotify.add(song['spotify_id'])
            artists[normalized(song['artist'])] += 1
            if target_minutes:
                remaining_ms -= song['duration_ms']
            candidates = [(s, k) for s, k in candidates if k != key]
        return selected


@lru_cache(maxsize=2)
def _engine_version(path, size, modified):
    return RecommendationEngine(path)


def get_engine(path):
    path = Path(path).resolve()
    stat = path.stat()
    return _engine_version(str(path), stat.st_size, stat.st_mtime_ns)


def playlist_csv(results):
    """Export metadata, escaping spreadsheet formulas in untrusted song titles."""
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(['Position', 'Song', 'Artist', 'Spotify link', 'Duration seconds'])
    from music.media import spotify_link
    for i, row in enumerate(results, 1):
        song = row['song']
        cells = [song['name'], song['artist'], spotify_link(song.get('spotify_id')) or '']
        cells = ["'"+v if v.lstrip().startswith(('=', '+', '-', '@')) else v for v in cells]
        writer.writerow([i, *cells, song['duration_ms']/1000 if song.get('duration_ms') else ''])
    return stream.getvalue()
