"""Spark SQL cleans complete tables and builds a bounded shared-listener index."""
import json
import time
from pathlib import Path
from pyspark.sql import SparkSession, Window, functions as F


def split_interactions(interactions):
    # Hashing unique user-song pairs avoids putting duplicate evidence in both sets.
    order = Window.partitionBy('user_id').orderBy(F.xxhash64('user_id', 'track_id', F.lit(42)), 'track_id')
    users = Window.partitionBy('user_id')
    return (interactions.withColumn('_n', F.count('*').over(users))
            .withColumn('_rank', F.row_number().over(order))
            .withColumn('split', F.when((F.col('_n') >= 5) & (F.col('_rank') == 1), 'test')
                        .when((F.col('_n') >= 5) & (F.col('_rank') == 2), 'validation').otherwise('train'))
            .drop('_n', '_rank'))


def related_pairs(training, cap=50, neighbors=200):
    activity = training.groupBy('user_id').agg(F.count('*').alias('activity'))
    order = Window.partitionBy('user_id').orderBy(F.desc('playcount'), 'track_id')
    bounded = (training.join(activity, 'user_id').withColumn('rank', F.row_number().over(order))
               .filter(F.col('rank') <= cap).withColumn('weight', 1 / F.log2(F.col('activity') + 2)))
    support = bounded.groupBy('track_id').agg(F.sum('weight').alias('support'))
    a, b = bounded.alias('a'), bounded.alias('b')
    pairs = (a.join(b, (F.col('a.user_id') == F.col('b.user_id')) & (F.col('a.track_id') < F.col('b.track_id')))
             .select(F.col('a.track_id').alias('source'), F.col('b.track_id').alias('target'), F.col('a.weight').alias('weight'))
             .groupBy('source', 'target').agg(F.sum('weight').alias('shared')))
    pairs = (pairs.join(support.selectExpr('track_id as source', 'support as left_support'), 'source')
             .join(support.selectExpr('track_id as target', 'support as right_support'), 'target')
             .withColumn('score', F.col('shared') / F.sqrt(F.col('left_support') * F.col('right_support')))
             .select('source', 'target', 'score'))
    both = pairs.union(pairs.selectExpr('target as source', 'source as target', 'score'))
    rank = Window.partitionBy('source').orderBy(F.desc('score'), 'target')
    return both.withColumn('rank', F.row_number().over(rank)).filter(F.col('rank') <= neighbors).drop('rank')


def run(raw, output, fraction=1.0, partitions=8, cap=50, neighbors=200, portable=False):
    started = time.perf_counter()
    raw, output = Path(raw), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    spark = (SparkSession.builder.appName('Music relationships').config('spark.sql.shuffle.partitions', partitions)
             .config('spark.sql.ansi.enabled', 'false').getOrCreate())
    spark.sparkContext.setLogLevel('WARN')
    songs = spark.read.option('header', True).option('multiLine', True).option('escape', '"').csv(str(raw / 'Music Info.csv'))
    history = spark.read.option('header', True).csv(str(raw / 'User Listening History.csv'))
    for frame, required in [(songs, {'track_id', 'name', 'artist'}), (history, {'user_id', 'track_id', 'playcount'})]:
        if not required.issubset(frame.columns):
            raise ValueError(f'Expected {sorted(required)}, found {frame.columns}. Inspect the source files first.')
    songs = songs.withColumn('track_id', F.trim('track_id')).filter(F.length('track_id') > 0)
    # A stable whole-row sort resolves conflicting metadata without random dropDuplicates.
    order = Window.partitionBy('track_id').orderBy(F.to_json(F.struct(*[F.col(c) for c in sorted(songs.columns)])))
    songs = songs.withColumn('_rank', F.row_number().over(order)).filter('_rank=1').drop('_rank').cache()
    history = history.select(F.trim('user_id').alias('user_id'), F.trim('track_id').alias('track_id'), F.col('playcount').cast('double').alias('playcount'))
    valid = history.filter((F.length('user_id') > 0) & (F.length('track_id') > 0) &
                           (F.col('playcount') > 0) & (F.col('playcount') < float('inf')) & ~F.isnan('playcount'))
    # Max avoids double-counting repeated exports. Counts are implicit evidence, not ratings.
    unique = valid.groupBy('user_id', 'track_id').agg(F.max('playcount').alias('playcount'))
    if fraction < 1:
        unique = unique.filter(F.pmod(F.xxhash64('user_id', 'track_id', F.lit(17)), F.lit(10000)) < int(fraction*10000))
    unmatched = unique.join(songs.select('track_id'), 'track_id', 'left_anti')
    matched = unique.join(songs.select('track_id'), 'track_id', 'inner')
    splits = split_interactions(matched).cache()
    train = splits.filter("split='train'").drop('split').cache()
    train.createOrReplaceTempView('training')
    popularity = spark.sql('SELECT track_id, count(*) listeners, sum(playcount) total_plays FROM training GROUP BY track_id')
    counts = {'songs': songs.count(), 'raw_interactions': history.count(), 'valid_interactions_before_deduplication': valid.count(),
              'unmatched_pairs': unmatched.count(), 'matched_pairs': splits.count(),
              'users': splits.select('user_id').distinct().count(), 'training_pairs': train.count(),
              'listening_tracks': splits.select('track_id').distinct().count(),
              'training_tracks': train.select('track_id').distinct().count(),
              'validation_pairs': splits.filter("split='validation'").count(), 'test_pairs': splits.filter("split='test'").count()}
    def save(frame, name, partition=None):
        if portable:
            # Native Windows Hadoop may lack filesystem helpers. Stream, never collect,
            # completed Spark rows to bounded Arrow batches for the local file writer.
            import pyarrow as pa
            import pyarrow.parquet as pq
            import shutil
            target = output / name
            if target.exists():
                if target.resolve().parent != output.resolve():
                    raise ValueError('Output must stay inside the artifact directory')
                shutil.rmtree(target)
            target.mkdir(parents=True)
            groups = [(None, frame)] if not partition else [(value, frame.filter(F.col(partition) == value).drop(partition)) for value in ['train','validation','test']]
            for value, subset in groups:
                folder = target if value is None else target / f'{partition}={value}'
                folder.mkdir(exist_ok=True)
                writer, batch = None, []
                try:
                    for row in subset.toLocalIterator():
                        batch.append(row.asDict())
                        if len(batch) >= 10000:
                            table = pa.Table.from_pylist(batch)
                            if writer is None: writer = pq.ParquetWriter(folder / 'part-00000.parquet', table.schema)
                            writer.write_table(table); batch = []
                    if batch:
                        table = pa.Table.from_pylist(batch)
                        if writer is None: writer = pq.ParquetWriter(folder / 'part-00000.parquet', table.schema)
                        writer.write_table(table)
                    elif writer is None:
                        # Preserve empty table schemas for downstream readers.
                        types = {'string':pa.string(), 'double':pa.float64(), 'float':pa.float32(), 'long':pa.int64(), 'integer':pa.int32()}
                        schema = pa.schema([pa.field(field.name, types[field.dataType.typeName()]) for field in subset.schema])
                        table = pa.Table.from_pylist([], schema=schema)
                        pq.write_table(table, folder / 'part-00000.parquet')
                finally:
                    if writer: writer.close()
            return
        writer = frame.repartition(partitions).write.mode('overwrite')
        if partition:
            writer = writer.partitionBy(partition)
        writer.parquet(str(output / name))
    save(songs, 'songs')
    save(splits, 'interactions', 'split')
    save(unmatched, 'unmatched')
    save(popularity, 'popularity')
    save(related_pairs(train, cap, neighbors), 'neighbors')
    activity = train.groupBy('user_id').count().groupBy('count').count().toDF('songs_per_user', 'users')
    save(activity, 'activity')
    distribution = train.groupBy(F.floor(F.log2('playcount')).alias('log2_plays')).count()
    save(distribution, 'play_distribution')
    counts.update({'seconds': time.perf_counter()-started, 'fraction': fraction, 'partitions': partitions,
                   'history_cap': cap, 'neighbors_per_song': neighbors, 'spark_version': spark.version,
                   'master': spark.sparkContext.master, 'portable_parquet': portable,
                   'driver_memory': spark.sparkContext.getConf().get('spark.driver.memory','1g')})
    (output / 'processing.json').write_text(json.dumps(counts, indent=2), encoding='utf-8')
    spark.stop()
    return counts
