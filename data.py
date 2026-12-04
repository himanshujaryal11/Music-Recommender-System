"""Shared cleaning rules for inspection and Spark workers."""
import ast
import csv
import hashlib
import json
import math
import sqlite3
from pathlib import Path

FEATURES = {'danceability': (0, 1), 'energy': (0, 1), 'acousticness': (0, 1),
            'valence': (0, 1), 'tempo': (0, 250), 'loudness': (-60, 0)}


def tokens(value):
    if not value or str(value).strip().lower() in {'nan', 'none', 'null'}:
        return []
    text = str(value).strip()
    if text.startswith('['):
        try:
            values = ast.literal_eval(text)
            if isinstance(values, list):
                return sorted({str(v).strip().casefold() for v in values if str(v).strip()})
        except (ValueError, SyntaxError):
            pass
    return sorted({v.strip().casefold() for v in text.split(',') if v.strip()})


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def clean_song(row):
    result = {key: str(row.get(key) or '').strip() for key in
              ('track_id', 'spotify_id', 'name', 'artist', 'spotify_preview_url')}
    result['name'] = result['name'] or 'Untitled song'
    result['artist'] = result['artist'] or 'Unknown artist'
    result['tags'] = tokens(row.get('tags'))
    result['genres'] = tokens(row.get('genre'))
    duration = number(row.get('duration_ms'))
    result['duration_ms'] = int(duration) if duration is not None and duration >= 1 else None
    for key, (low, high) in FEATURES.items():
        value = number(row.get(key))
        result[key] = (value-low)/(high-low) if value is not None and low <= value <= high else None
    return result


def inspect(raw, destination):
    """Disk-backed exact counts; raw records never need to fit in memory."""
    raw, destination = Path(raw), Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(destination / 'inspection.sqlite')
    connection.executescript('DROP TABLE IF EXISTS ids; DROP TABLE IF EXISTS records;'
                            'CREATE TABLE ids(kind TEXT, id TEXT, PRIMARY KEY(kind,id));'
                            'CREATE TABLE records(kind TEXT, hash TEXT, PRIMARY KEY(kind,hash));')
    report = {}
    for filename, kind in [('Music Info.csv', 'songs'), ('User Listening History.csv', 'history')]:
        missing, count, duplicates = {}, 0, 0
        with (raw / filename).open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            columns = reader.fieldnames
            required = {'track_id'} | ({'user_id', 'playcount'} if kind == 'history' else {'name', 'artist'})
            if not required.issubset(columns or []):
                raise ValueError(f'{filename}: expected {sorted(required)}; found {columns}')
            for row in reader:
                count += 1
                for key, value in row.items():
                    if value is None or not value.strip():
                        missing[key] = missing.get(key, 0) + 1
                digest = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
                duplicates += connection.execute('INSERT OR IGNORE INTO records VALUES (?,?)', (kind, digest)).rowcount == 0
                for key in ('track_id', 'user_id', 'spotify_id'):
                    if row.get(key, '').strip():
                        connection.execute('INSERT OR IGNORE INTO ids VALUES (?,?)', (kind + ':' + key, row[key].strip()))
                if count % 100000 == 0:
                    connection.commit()
        connection.commit()
        report[kind] = {'rows': count, 'columns': columns, 'missing': missing, 'exact_duplicates': duplicates,
                        'unique_ids': dict(connection.execute('SELECT kind,count(*) FROM ids WHERE kind LIKE ? GROUP BY kind', (kind+':%',)))}
    report['history_tracks_with_metadata'] = connection.execute("SELECT count(*) FROM ids a JOIN ids b ON a.id=b.id WHERE a.kind='history:track_id' AND b.kind='songs:track_id'").fetchone()[0]
    connection.close()
    (destination / 'inspection.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report
