"""Vectorized explicit distances over song metadata, never user interactions."""
import numpy as np
from music.data import FEATURES


class ContentIndex:
    def __init__(self, songs):
        ids, values, tags = [], [], []
        for song in songs:
            ids.append(song['track_id'])
            values.append([song.get(key) if song.get(key) is not None else np.nan for key in FEATURES])
            tags.append(set(song.get('tags', [])))
        self.ids = np.asarray(ids)
        self.positions = {key: i for i, key in enumerate(ids)}
        self.values = np.asarray(values, dtype=float).reshape((-1,len(FEATURES)))
        self.tags = tags

    def scores(self, seed):
        values = np.asarray([seed.get(key) if seed.get(key) is not None else np.nan for key in FEATURES])
        shared = np.isfinite(self.values) & np.isfinite(values)
        count = shared.sum(axis=1)
        squared = np.where(shared, self.values-values, 0)**2
        audio = 1-np.sqrt(squared.sum(axis=1)/np.maximum(count,1))
        numerator = np.where(count>0, .8*audio, 0)
        denominator = np.where(count>0, .8, 0)
        tags = set(seed.get('tags', []))
        if tags:
            overlap = np.asarray([len(tags & candidate)/len(tags | candidate) if candidate else 0 for candidate in self.tags])
            present = np.asarray([bool(candidate) for candidate in self.tags])
            numerator += .2*overlap
            denominator += .2*present
        return np.divide(numerator, denominator, out=np.full(len(self.ids), np.nan), where=denominator>0)

    def candidates_and_means(self, seeds, limit=200):
        sums, counts = np.zeros(len(self.ids)), np.zeros(len(self.ids))
        candidates = set()
        excluded = {seed['track_id'] for seed in seeds}
        for seed in seeds:
            scores = self.scores(seed)
            valid = np.isfinite(scores)
            sums += np.where(valid, scores, 0)
            counts += valid
            positions = np.flatnonzero(valid & (scores>0))
            positions = positions[np.lexsort((self.ids[positions], -scores[positions]))]
            chosen = 0
            for position in positions:
                key = str(self.ids[position])
                if key not in excluded:
                    candidates.add(key); chosen += 1
                    if chosen == limit: break
        means = np.divide(sums,counts,out=np.full(len(self.ids),np.nan),where=counts>0)
        return candidates, means
