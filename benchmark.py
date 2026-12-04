"""Measure real subsets. Repeated records are never used to inflate scale."""
import json
import os
import platform
import time
from pathlib import Path
import psutil
from music.pipeline import run
from music.store import build, Catalog
from music.scoring import recommend


def benchmark(raw, output, portable=False, reuse_full=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    results = {'hardware': {'platform': platform.platform(), 'logical_cpus': os.cpu_count(),
               'ram_bytes': psutil.virtual_memory().total}, 'python': platform.python_version(),
               'sampling': 'Nested xxhash64(user_id,track_id,17) buckets of deduplicated pairs', 'runs': []}
    for fraction in [.1, .25, .5, 1.0]:
        root = output / f'subset-{int(fraction*100)}'
        if fraction == 1 and reuse_full:
            root = Path(reuse_full)
            measurement = json.loads((root / 'processing.json').read_text())
            if measurement['fraction'] != 1 or measurement['portable_parquet'] != portable:
                raise ValueError('The reusable full run has different processing settings.')
            measurement['reused_completed_run'] = True
        else:
            measurement = run(raw, root, fraction, portable=portable)
        started = time.perf_counter()
        build(root, root / 'catalog.sqlite')
        measurement['serving_build_seconds'] = time.perf_counter()-started
        catalog = Catalog(root / 'catalog.sqlite')
        seeds = [s['track_id'] for s in catalog.search(limit=10)]
        latencies = []
        for seed in seeds:
            started = time.perf_counter(); recommend(catalog, [seed]); latencies.append(time.perf_counter()-started)
        catalog.close()
        measurement['recommendation_seconds'] = latencies
        measurement['graph_import_seconds'] = None
        measurement['graph_status'] = 'Not run; import each subset into a separate graph to measure it.'
        if (root / 'graph_import.json').exists():
            graph_measurement = json.loads((root / 'graph_import.json').read_text())
            measurement['graph_import_seconds'] = graph_measurement['seconds']
            measurement['graph_status'] = graph_measurement.get('timing_scope','Measured import invocation')
        measurement['python_rss_after_run_bytes'] = psutil.Process().memory_info().rss
        results['runs'].append(measurement)
        (output / 'benchmark.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    return results


def compare_aggregation(raw, output, limit=100000):
    """Equivalent bounded input and aggregation, including Spark startup overhead."""
    import pandas as pd
    from pyspark.sql import SparkSession, functions as F
    sample = Path(output).parent / 'comparison-input.csv'
    pd.read_csv(Path(raw) / 'User Listening History.csv', nrows=limit).to_csv(sample, index=False)
    started = time.perf_counter()
    frame = pd.read_csv(sample)
    valid = frame.assign(playcount=pd.to_numeric(frame.playcount, errors='coerce')).dropna(subset=['user_id','track_id','playcount'])
    valid = valid[(valid.playcount > 0) & (valid.playcount < float('inf'))]
    expected = valid.groupby(['user_id','track_id']).playcount.max().reset_index().sort_values(['user_id','track_id']).reset_index(drop=True)
    pandas_seconds = time.perf_counter()-started
    started = time.perf_counter()
    spark = SparkSession.builder.master('local[2]').appName('Equivalent aggregation benchmark').getOrCreate()
    distributed = spark.read.option('header', True).csv(str(sample)).select('user_id','track_id',F.col('playcount').cast('double').alias('playcount'))
    actual = (distributed.filter((F.col('playcount') > 0) & (F.col('playcount') < float('inf'))).na.drop(subset=['user_id','track_id','playcount'])
              .groupBy('user_id','track_id').agg(F.max('playcount').alias('playcount')).toPandas().sort_values(['user_id','track_id']).reset_index(drop=True))
    spark_seconds = time.perf_counter()-started
    pd.testing.assert_frame_equal(expected, actual, check_dtype=False)
    spark.stop()
    result = {'rows':len(frame), 'pandas_seconds':pandas_seconds, 'spark_including_startup_seconds':spark_seconds, 'outputs_equal':True,
              'scope':'First bounded input rows; identical CSV read included in both timers; single laptop only'}
    sample.unlink()
    Path(output).write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result
