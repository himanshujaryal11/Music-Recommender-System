"""Measure CSV tables with Spark, including exact duplicate records."""
import json
import time
from pathlib import Path
from pyspark.sql import SparkSession, functions as F


def inspect_spark(raw, destination):
    started = time.perf_counter()
    raw, destination = Path(raw), Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    spark = SparkSession.builder.appName('Measure source music data').config('spark.sql.shuffle.partitions',8).getOrCreate()
    spark.sparkContext.setLogLevel('WARN')
    report, tables = {}, {}
    try:
        for filename, kind in [('Music Info.csv','songs'),('User Listening History.csv','history')]:
            frame = spark.read.option('header',True).option('multiLine', kind=='songs').option('escape','"').csv(str(raw/filename)).cache()
            tables[kind] = frame
            counts = frame.agg(F.count('*').alias('_rows'), *[F.sum(F.when(F.col(c).isNull() | (F.trim(F.col(c)) == ''),1).otherwise(0)).alias(c) for c in frame.columns]).first().asDict()
            ids = {}
            for key in ['track_id','user_id','spotify_id']:
                if key in frame.columns:
                    ids[kind+':'+key] = frame.select(F.trim(key).alias('id')).filter(F.length('id')>0).distinct().count()
            report[kind] = {'rows':counts['_rows'], 'columns':frame.columns,
                            'missing':{k:v for k,v in counts.items() if k!='_rows' and v},
                            'exact_duplicates':counts['_rows']-frame.distinct().count(), 'unique_ids':ids}
        left = tables['history'].select(F.trim('track_id').alias('id')).distinct()
        right = tables['songs'].select(F.trim('track_id').alias('id')).distinct()
        report['history_tracks_with_metadata'] = left.join(right,'id').count()
        report['inspection_seconds'] = time.perf_counter()-started
        report['engine'] = 'Spark '+spark.version
        (destination/'inspection.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        return report
    finally: spark.stop()
