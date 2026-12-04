"""Neo4j stores relationships; traversal caps keep requests small."""
import itertools
import json
import logging
import os
import time
from pathlib import Path
from neo4j import GraphDatabase, Query
from music.data import clean_song
from music.store import parquet_rows, training_fingerprint


class MusicGraph:
    def __init__(self, uri=None, user=None, password=None):
        self.driver = GraphDatabase.driver(uri or os.getenv('NEO4J_URI', 'bolt://localhost:7687'),
            auth=(user or os.getenv('NEO4J_USER', 'neo4j'), password or os.environ['NEO4J_PASSWORD']),
            connection_timeout=5, max_connection_pool_size=10, connection_acquisition_timeout=5)

    def close(self):
        self.driver.close()

    def matches_training(self, fingerprint):
        records = self.query('MATCH (m:Import {id:"current"}) RETURN m.fingerprint AS fingerprint, m.status AS status')
        return bool(records) and records[0]['fingerprint'] == fingerprint and records[0]['status'] == 'complete'

    def query(self, text, **parameters):
        with self.driver.session() as session:
            return [r.data() for r in session.run(Query(text, timeout=15), **parameters)]

    def related(self, seed):
        rows = self.query('''
            MATCH (s:Song {id:$seed})
            CALL (s) { MATCH (s)--(bridge)
              WHERE bridge:Artist OR bridge:Tag OR bridge:Genre OR bridge:User
              RETURN bridge ORDER BY labels(bridge)[0], bridge.id LIMIT 30 }
            CALL (bridge) { MATCH (bridge)--(candidate:Song)
              RETURN candidate ORDER BY candidate.id LIMIT 50 }
            WITH candidate, count(DISTINCT bridge) AS paths
            WHERE candidate.id <> $seed
            RETURN candidate.id AS id, paths ORDER BY paths DESC, id LIMIT 200
        ''', seed=seed)
        return {r['id']: min(1, r['paths']/30) for r in rows}

    def neighborhood(self, seed):
        return self.query('''MATCH (s:Song {id:$seed})-[r]-(n)
            RETURN s.id AS source, n.id AS target, coalesce(n.name,n.id) AS name,
                   CASE WHEN n:Song THEN 'Song' WHEN n:Artist THEN 'Artist' WHEN n:User THEN 'User'
                   WHEN n:Tag THEN 'Tag' ELSE 'Genre' END AS kind,
                   type(r) AS relationship ORDER BY kind, target LIMIT 39''', seed=seed)


def import_graph(parquet, replace=False, resume=False):
    root = Path(parquet)
    graph = MusicGraph()
    started = time.perf_counter()
    try:
        if replace:
            # Explicit CLI switch required. Only project-labelled nodes are removed.
            while graph.query('MATCH (n:MusicProject) WITH n LIMIT 5000 DETACH DELETE n RETURN count(*) AS n')[0]['n']:
                pass
        existing = graph.query('MATCH (n:MusicProject) RETURN count(n) AS n')[0]['n']
        fingerprint = training_fingerprint(root)
        prior = graph.query('MATCH (m:Import {id:"current"}) RETURN m.fingerprint AS fingerprint, m.imported_pairs AS imported_pairs')
        if existing and not (resume and prior and prior[0]['fingerprint'] == fingerprint):
            raise ValueError('This graph already contains an import. Use a separate database or --replace-graph to replace project nodes.')
        completed = (prior[0].get('imported_pairs') or 0) if resume and prior else 0
        graph.query('MERGE (m:Import:MusicProject {id:"current"}) SET m.source=$source, m.fingerprint=$fingerprint, m.status="importing", m.imported_pairs=$completed', source=str(root.resolve()), fingerprint=fingerprint, completed=completed)
        for label in ('Song', 'User', 'Artist', 'Tag', 'Genre'):
            graph.query(f'CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE')
        def batches(rows):
            iterator = iter(rows)
            while batch := list(itertools.islice(iterator, 1000)):
                yield batch
        for rows in batches(clean_song(row) for row in parquet_rows(root / 'songs')):
            graph.query('''UNWIND $rows AS row
                MERGE (s:Song:MusicProject {id:row.track_id}) SET s.name=row.name
                FOREACH (_ IN CASE WHEN row.artist='Unknown artist' THEN [] ELSE [1] END |
                  MERGE (a:Artist:MusicProject {id:row.artist}) SET a.name=row.artist MERGE (s)-[:PERFORMED_BY]->(a))
                FOREACH (tag IN row.tags | MERGE (t:Tag:MusicProject {id:tag}) SET t.name=tag MERGE (s)-[:HAS_TAG]->(t))
                FOREACH (genre IN row.genres | MERGE (g:Genre:MusicProject {id:genre}) SET g.name=genre MERGE (s)-[:HAS_GENRE]->(g))
            ''', rows=rows)
        # Read only the training partition, never held-out edges.
        imported_pairs = completed
        for rows in batches(itertools.islice(parquet_rows(root / 'interactions' / 'split=train'), completed, None)):
            graph.query('''UNWIND $rows AS row MATCH (s:Song {id:row.track_id})
                MERGE (u:User:MusicProject {id:row.user_id})
                MERGE (u)-[r:LISTENED_TO]->(s) SET r.plays=row.playcount
                WITH count(*) AS imported MATCH (m:Import {id:"current"})
                SET m.imported_pairs=$completed''', rows=rows, completed=imported_pairs+len(rows))
            imported_pairs += len(rows)
            if imported_pairs % 100000 == 0:
                logging.info('Imported %s training user-song pairs', imported_pairs)
        result = {'seconds': time.perf_counter()-started, 'source': str(root.resolve()), 'interaction_split': 'train', 'imported_pairs': imported_pairs, 'resumed_from_pairs': completed, 'timing_scope':'This import invocation, including repeated metadata checks; excludes earlier interrupted work'}
        graph.query('MATCH (m:Import {id:"current"}) SET m.status="complete"')
        (root / 'graph_import.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        return result
    finally:
        graph.close()
