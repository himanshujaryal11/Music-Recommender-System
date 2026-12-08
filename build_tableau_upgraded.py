"""Extend the original Tableau package with the fair upgrade comparison."""
import csv
import hashlib
import io
import json
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from build_tableau import ROOT, OUT, dashboard, datasource, element, worksheet


def build():
    report = json.loads((ROOT / 'results/upgraded_evaluation.json').read_text(encoding='utf-8'))
    with ZipFile(OUT / 'Music_Recommendation_Dashboard.twbx') as original:
        files = {name: original.read(name) for name in original.namelist()}
    workbook_name = 'Music_Recommendation_Dashboard.twb'
    workbook = ET.fromstring(files[workbook_name])
    schema = [('Method', 'string', 'dimension', None)] + [
        (name, 'real', 'measure', formatting) for name, formatting in [
            ('Recall at 10', 'p1'), ('NDCG at 10', 'n4'), ('Within-list similarity', 'n3'),
            ('Distinct-artist share', 'p1'), ('Catalog coverage', 'p2'), ('Novelty proxy', 'n3'),
            ('Duplicate rate', 'p1'), ('Median request seconds', 'n3'), ('p95 request seconds', 'n3')]] + [
        ('Test users', 'integer', 'measure', 'n0')]
    rows = [[name, *[values[key] for key in ['recall_at_10', 'ndcg_at_10', 'intra_list_similarity',
              'artist_variety', 'catalog_coverage', 'novelty_proxy', 'duplicate_rate',
              'median_seconds', 'p95_seconds']], report['test_users']] for name, values in report['methods'].items()]
    definitions = datasource(workbook.find('datasources'), 'Upgrade', 'upgrade.csv', schema)
    quality, costs = [], []
    definitions_of_metrics = [
        ('Fair comparison recall', 'Recall at 10', 'Share of hidden targets found in ten recommendations. Larger is better for recovery.'),
        ('Fair comparison ranking', 'NDCG at 10', 'Rewards ranking a hidden target earlier. Values run from zero to one.'),
        ('Feature repetition', 'Within-list similarity', 'Mean content similarity between recommended pairs. Lower means less feature repetition, not proven enjoyment.'),
        ('Artist variety', 'Distinct-artist share', 'Distinct normalized artists divided by returned songs. The optional artist cap was disabled.'),
        ('Upgrade catalog coverage', 'Catalog coverage', 'Distinct recommended IDs across the sample divided by 50,683 catalog IDs.'),
        ('Less popular song exposure', 'Novelty proxy', 'One minus log(1+listeners) / log(1+maximum listeners). Higher means less popular, not proven discovery.'),
        ('Duplicate title and artist pairs', 'Duplicate rate', 'Repeated normalized title/artist pairs divided by returned songs. Lower is better.'),
        ('Comparison request median', 'Median request seconds', 'First 30 test requests with preloaded indexes and separate caches per method. Browser rendering and preview checks excluded.'),
    ]
    for i, (name, measure, description) in enumerate(definitions_of_metrics):
        result = worksheet(workbook.find('worksheets'), name, 'Upgrade', definitions, 'Method', measure,
                           description, '#087f8c' if i < 4 else '#315b78', ['Test users', 'p95 request seconds'])
        (quality if i < 4 else costs).append(result)
    sample = f"{report['validation_users']} validation users    {report['test_users']} test users    Up to five training songs per user    Same hidden targets"
    before = report['methods']['Original two-signal']
    after = report['methods']['Upgraded with variety']
    comparison = f"Original mix recovered {round(before['recall_at_10']*report['test_users'])} targets; upgraded mix recovered {round(after['recall_at_10']*report['test_users'])}. Read variety alongside recovery."
    caution = ('Seeded hash sample. Validation chooses balance before test. Historical tabs use a different protocol. '
               'Local PageRank uses bounded candidates, not the full Neo4j graph. Hover for metric definitions.')
    dashboard(workbook.find('dashboards'), 'Fair upgrade comparison', 'Upgrade', quality, sample, comparison, caution)
    latency = report['latency']
    timing = (f"New engine + request: {latency['cold_engine_and_request_seconds']:.3f} s. Repeated median: "
              f"{latency['warm_repeated_request_median_seconds']:.3f} s; p95: {latency['warm_repeated_request_p95_seconds']:.3f} s (30 repeats).")
    dashboard(workbook.find('dashboards'), 'Upgrade coverage and costs', 'Upgrade', costs, sample, timing,
              'Timings exclude browser rendering and optional previews. Novelty is a popularity proxy. No user enjoyment study was conducted. Hover for scope and p95 values.')
    for number, (name, sheets) in enumerate([('Fair upgrade comparison', quality), ('Upgrade coverage and costs', costs)], 3):
        action = element(workbook.find('actions'), 'action', caption='Highlight method', name=f'[Action{number}]')
        element(action, 'activation', auto_clear='true', type='on-select')
        element(action, 'source', dashboard=name, type='sheet')
        command = element(action, 'command', command='tsc:brush')
        element(command, 'param', name='field-captions', value='Method')
        element(command, 'param', name='target', value=name)
        window = element(workbook.find('windows'), 'window', **{'class': 'dashboard', 'name': name, 'maximized': 'true'})
        viewpoints = element(window, 'viewpoints')
        for sheet in sheets:
            element(element(viewpoints, 'viewpoint', name=sheet), 'zoom', type='entire-view')
        element(window, 'active', id=-1)
    for name in quality+costs:
        window = element(workbook.find('windows'), 'window', **{'class': 'worksheet', 'name': name})
        element(element(window, 'viewpoint'), 'zoom', type='entire-view')
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow([s[0] for s in schema])
    writer.writerows(rows)
    files['Data/upgrade.csv'] = stream.getvalue().encode('utf-8')
    provenance = json.loads(files['provenance.json'])
    provenance['sources']['upgraded_evaluation.json'] = hashlib.sha256((ROOT/'results/upgraded_evaluation.json').read_bytes()).hexdigest()
    provenance['test_users'] = report['test_users']
    files['provenance.json'] = json.dumps(provenance, indent=2).encode('utf-8')
    ET.indent(workbook, space='  ')
    files[workbook_name] = ET.tostring(workbook, encoding='utf-8', xml_declaration=True)
    output = OUT / 'Music_Recommendation_Upgraded_Dashboard.twbx'
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    with ZipFile(output) as archive:
        assert archive.testzip() is None
        parsed = ET.fromstring(archive.read(workbook_name))
        assert len(parsed.findall('./dashboards/dashboard')) == 4
        sheets = {s.get('name') for s in parsed.findall('./worksheets/worksheet')}
        assert len(sheets) == 16
        for zone in parsed.findall('./dashboards/dashboard/zones/zone/zone'):
            if zone.get('name'):
                assert zone.get('name') in sheets
        for connection in parsed.findall('.//connection[@class="textscan"]'):
            assert f"{connection.get('directory')}/{connection.get('filename')}" in archive.namelist()
        data = list(csv.DictReader(io.StringIO(archive.read('Data/upgrade.csv').decode('utf-8'))))
        assert len(data) == 4
        assert float(data[-1]['Recall at 10']) == after['recall_at_10']
    print(f'Created {output.name}: four dashboards, sixteen worksheets, three embedded tables. Native Tableau opening is unverified.')


if __name__ == '__main__':
    build()
