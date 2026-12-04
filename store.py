"""An indexed serving database; stream Parquet batches when building it."""
import json
import hashlib
import sqlite3
from pathlib import Path
from music.data import clean_song


def training_fingerprint(root):
    digest = hashlib.sha256()
    files = sorted((Path(root) / 'interactions' / 'split=train').glob('*.parquet'))
    if not files:
        raise FileNotFoundError('Training Parquet files are missing. Run the processing step first.')
    for path in files:
        digest.update(path.name.encode())
        with path.open('rb') as stream:
            while chunk := stream.read(1024*1024): digest.update(chunk)
    return digest.hexdigest()


def parquet_rows(path):
    import pyarrow.dataset as ds
    root = Path(path).resolve()
    # Stable fragment order is required when an interrupted graph import resumes by offset.
    files = [str(file) for file in sorted(root.rglob('*.parquet'))]
    for batch in ds.dataset(files, format='parquet', partitioning='hive', partition_base_dir=str(root)).to_batches(batch_size=4096):
        yield from batch.to_pylist()


def build(parquet, destination):
    parquet, destination = Path(parquet), Path(destination)
    temporary = destination.with_suffix('.building.sqlite')
    temporary.unlink(missing_ok=True)
    db = sqlite3.connect(temporary)
    db.executescript('CREATE TABLE songs(id TEXT PRIMARY KEY,name TEXT,artist TEXT,body TEXT);'
                    'CREATE TABLE neighbors(source TEXT,target TEXT,score REAL,PRIMARY KEY(source,target));'
                    'CREATE TABLE popularity(id TEXT PRIMARY KEY,listeners INTEGER,total_plays REAL);'
                    'CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);')
    with db:
        db.execute('INSERT INTO metadata VALUES (?,?)', ('training_fingerprint', training_fingerprint(parquet)))
        for row in parquet_rows(parquet / 'songs'):
            song = clean_song(row)
            db.execute('INSERT INTO songs VALUES (?,?,?,?)', (song['track_id'], song['name'], song['artist'], json.dumps(song)))
        db.executemany('INSERT INTO neighbors VALUES (:source,:target,:score)', parquet_rows(parquet / 'neighbors'))
        db.executemany('INSERT INTO popularity VALUES (:track_id,:listeners,:total_plays)', parquet_rows(parquet / 'popularity'))
    db.close()
    temporary.replace(destination)
    (parquet / 'catalog_mode.json').write_text(json.dumps({'mode':'content_and_listening', 'graph':'Available after matching graph import'}))


class Catalog:
    def __init__(self, path):
        self.db = sqlite3.connect(f'file:{Path(path).resolve().as_posix()}?mode=ro', uri=True)

    def search(self, title='', artist='', limit=40):
        # Bound results before rendering widgets. SQL parameters also protect apostrophes.
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT body FROM songs WHERE instr(lower(name),lower(?))>0 AND instr(lower(artist),lower(?))>0 ORDER BY name,artist,id LIMIT ?', (title, artist, limit))]

    def song(self, track_id):
        row = self.db.execute('SELECT body FROM songs WHERE id=?', (track_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def songs(self):
        for row in self.db.execute('SELECT body FROM songs ORDER BY id'):
            yield json.loads(row[0])

    def neighbors(self, seed):
        return dict(self.db.execute('SELECT target,score FROM neighbors WHERE source=?', (seed,)))

    def popular(self, limit=200):
        rows = self.db.execute('SELECT id,listeners FROM popularity ORDER BY listeners DESC,id LIMIT ?', (limit,)).fetchall()
        maximum = rows[0][1] if rows else 1
        return {key: value/maximum for key, value in rows}

    def close(self):
        self.db.close()
