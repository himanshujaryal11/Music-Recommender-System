"""Time fresh local Neo4j imports in disposable, isolated databases.

Requires an unpacked Neo4j 5.26 distribution and Java 17. It never changes the
application graph, its password, or its data directory. Each test uses port 7697.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import uuid
import psutil

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from music.graph import MusicGraph, import_graph
from music.store import Catalog
from music.scoring import recommend


def run(neo4j_home, java_home, workspace):
    neo4j_home, java_home = Path(neo4j_home).resolve(), Path(java_home).resolve()
    workspace = Path(workspace).resolve() / ('graph-benchmark-' + uuid.uuid4().hex[:8])
    workspace.mkdir(parents=True)
    java = java_home / 'bin' / ('java.exe' if os.name == 'nt' else 'java')
    classpath = str(neo4j_home / 'lib' / '*')
    password = secrets.token_urlsafe(24)
    results = {'neo4j':'5.26.0', 'heap':'512m', 'page_cache':'256m', 'port':7697,
               'scope':'Fresh isolated local databases; startup excluded from import time; ten sequential requests after import',
               'runs':[]}
    for percent in [10,25,50,100]:
        with socket.socket() as check:
            check.bind(('127.0.0.1',7697))
        folder = workspace / str(percent)
        config = folder / 'conf'; config.mkdir(parents=True)
        settings = {'server.directories.data':str(folder/'data'), 'server.directories.logs':str(folder/'logs'),
                    'server.directories.run':str(folder/'run'), 'server.bolt.listen_address':'127.0.0.1:7697',
                    'server.http.enabled':'false', 'server.memory.heap.initial_size':'512m',
                    'server.memory.heap.max_size':'512m', 'server.memory.pagecache.size':'256m',
                    'db.tx_log.rotation.retention_policy':'256M size', 'db.tx_log.rotation.size':'64M',
                    'dbms.usage_report.enabled':'false'}
        (config/'neo4j.conf').write_text('\n'.join(f'{key}={value.replace(chr(92),"/")}' for key,value in settings.items()))
        environment = dict(os.environ, NEO4J_HOME=str(neo4j_home), NEO4J_CONF=str(config), JAVA_HOME=str(java_home))
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        initialized = subprocess.run([str(java),'-cp',classpath,'org.neo4j.cli.AdminTool','dbms','set-initial-password',password],
                                     env=environment,capture_output=True,creationflags=flags)
        if initialized.returncode:
            diagnostic=(initialized.stdout+initialized.stderr).decode(errors='replace').replace(password,'[redacted]')
            (folder/'initialization.log').write_text(diagnostic)
            raise RuntimeError(f'Could not initialize the disposable graph. See {folder / "initialization.log"}')
        with (folder/'console.log').open('w') as log:
            process = subprocess.Popen([str(java),'-cp',classpath,'org.neo4j.server.startup.Neo4jBoot','console'],
                                       env=environment,stdout=log,stderr=subprocess.STDOUT,creationflags=flags)
            graph = None
            try:
                os.environ.update(NEO4J_URI='bolt://127.0.0.1:7697',NEO4J_USER='neo4j',NEO4J_PASSWORD=password)
                graph = MusicGraph()
                deadline=time.monotonic()+180
                while True:
                    try:
                        graph.driver.verify_connectivity(); break
                    except Exception:
                        if process.poll() is not None or time.monotonic()>deadline:
                            raise RuntimeError(f'The disposable graph did not start. See {folder / "console.log"}')
                        time.sleep(1)
                root = PROJECT/'artifacts' if percent==100 else PROJECT/'artifacts/benchmarks'/f'subset-{percent}'
                print(f'Starting fresh {percent}% graph import',flush=True)
                imported = import_graph(root)
                catalog=Catalog(root/'catalog.sqlite')
                timings=[]
                try:
                    for song in catalog.search(limit=10):
                        started=time.perf_counter()
                        recommend(catalog,[song['track_id']],graph=graph)
                        timings.append(time.perf_counter()-started)
                finally: catalog.close()
                results['runs'].append({'fraction':percent/100,'import_seconds':imported['seconds'],
                                        'training_edges':imported['imported_pairs'],'full_hybrid_request_seconds':timings})
                (PROJECT/'results/graph-benchmark.json').write_text(json.dumps(results,indent=2))
                print(f'Completed {percent}% graph in {imported["seconds"]:.2f} seconds',flush=True)
            finally:
                if graph: graph.close()
                # These processes belong only to the isolated database launched above.
                # Stop them after all measured transactions have committed.
                if process.poll() is None:
                    parent=psutil.Process(process.pid)
                    children=parent.children(recursive=True)
                    for child in children: child.terminate()
                    parent.terminate()
                    _, alive=psutil.wait_procs(children+[parent],timeout=10)
                    for child in alive: child.kill()
    return results


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--neo4j-home',required=True)
    parser.add_argument('--java-home',required=True)
    parser.add_argument('--work-dir',required=True)
    args=parser.parse_args()
    run(args.neo4j_home,args.java_home,args.work_dir)
