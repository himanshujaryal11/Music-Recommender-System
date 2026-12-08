"""Package measured project results in a portable Tableau workbook.

Only aggregate results enter the package. Raw listening histories, credentials
and local absolute paths are never included. Run from any working directory.
"""
import csv
import hashlib
import json
import statistics
from copy import deepcopy
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'submission'
USER_NS = 'http://www.tableausoftware.com/xml/user'
ET.register_namespace('user', USER_NS)


def element(parent, tag, text=None, **attrs):
    item = ET.SubElement(parent, tag, {key.replace('_', '-'): str(value) for key, value in attrs.items()})
    if text is not None:
        item.text = str(text)
    return item


def format_rule(parent, name, attrs):
    rule = element(parent, 'style-rule', element=name)
    for attr, value in attrs.items():
        element(rule, 'format', attr=attr, value=value)
    return rule


def datasource(parent, name, filename, schema):
    ds = element(parent, 'datasource', caption=name, inline='true', name=name, version='18.1')
    connection = element(ds, 'connection', **{'class': 'federated'})
    named = element(element(connection, 'named-connections'), 'named-connection', name=name+'File', caption=filename)
    element(named, 'connection', **{'class': 'textscan', 'directory': 'Data', 'filename': filename,
                                  'character-set': 'UTF-8', 'header': 'yes', 'separator': ',',
                                  'text-qualifier': '"', 'force-header': 'yes', 'force-separator': 'yes'})
    relation_name = filename.replace('.', '#')
    relation = element(connection, 'relation', connection=name+'File', name=relation_name, table=f'[{relation_name}]', type='table')
    cols = element(relation, 'columns', header='yes', separator=',', character_set='UTF-8', locale='en_US', text_qualifier='"')
    records = element(connection, 'metadata-records')
    definitions = {}
    for i, (field, datatype, role, display) in enumerate(schema):
        element(cols, 'column', datatype=datatype, name=field, ordinal=i)
        record = element(records, 'metadata-record', **{'class': 'column'})
        for key, value in [('remote-name', field), ('remote-type', 129 if datatype == 'string' else 5 if datatype == 'real' else 20),
                           ('local-name', f'[{field}]'), ('parent-name', f'[{relation_name}]'),
                           ('remote-alias', field), ('ordinal', i), ('local-type', datatype),
                           ('aggregation', 'Count' if datatype == 'string' else 'Sum'), ('contains-null', 'false')]:
            element(record, key, value)
        kind = 'nominal' if datatype == 'string' else 'ordinal' if role == 'dimension' else 'quantitative'
        definition = element(ds, 'column', name=f'[{field}]', datatype=datatype, role=role, type=kind)
        if display: definition.set('default-format', display)
        definitions[field] = definition
    return definitions


def worksheet(parent, name, ds, definitions, dimension, measure, description, color, tooltip_fields):
    sheet = element(parent, 'worksheet', name=name)
    title = element(element(element(sheet, 'layout-options'), 'title'), 'formatted-text')
    element(title, 'run', name, fontname='Arial', fontsize=15, bold='true', fontcolor='#152d3c')
    table = element(sheet, 'table')
    view = element(table, 'view')
    element(element(view, 'datasources'), 'datasource', caption=ds, name=ds)
    deps = element(view, 'datasource-dependencies', datasource=ds)
    fields = list(dict.fromkeys([dimension, measure, *tooltip_fields]))
    ids = {}
    for field in fields:
        definition = definitions[field]
        deps.append(deepcopy(definition))
        role, kind = definition.get('role'), definition.get('type')
        derivation = 'None' if role == 'dimension' else 'Sum'
        suffix = 'nk' if kind == 'nominal' else 'ok' if kind == 'ordinal' else 'qk'
        instance = f'[{derivation.lower()}:{field}:{suffix}]'
        element(deps, 'column-instance', column=f'[{field}]', derivation=derivation, name=instance, pivot='key', type=kind)
        ids[field] = f'[{ds}].{instance}'
    element(view, 'aggregation', value='true')
    style = element(table, 'style')
    format_rule(style, 'worksheet', {'font-family': 'Arial', 'font-size': 11, 'color': '#243743', 'display-field-labels': 'false'})
    format_rule(style, 'header', {'font-size': 11, 'color': '#243743', 'border-style': 'none', 'width': 160})
    format_rule(style, 'gridline', {'line-pattern': 'none'})
    axis = format_rule(style, 'axis', {'font-size': 10})
    element(axis, 'format', attr='title', field=ids[measure], scope='cols', value=measure, **{'class': '0'})
    pane = element(element(table, 'panes'), 'pane')
    element(element(pane, 'view'), 'breakdown', value='auto')
    element(pane, 'mark', **{'class': 'Bar'})
    encodings = element(pane, 'encodings')
    element(encodings, 'text', column=ids[measure])
    for field in tooltip_fields: element(encodings, 'tooltip', column=ids[field])
    tip = element(element(pane, 'customized-tooltip', show_buttons='true'), 'formatted-text')
    element(tip, 'run', f'<{ids[dimension]}>\n', bold='true')
    for field in list(dict.fromkeys([measure, *tooltip_fields])):
        element(tip, 'run', f'{field}: <{ids[field]}>\n')
    element(tip, 'run', '\n'+description, fontcolor='#576972')
    marks = element(pane, 'style')
    format_rule(marks, 'mark', {'color': color, 'mark-labels-show': 'true', 'mark-labels-cull': 'true'})
    format_rule(marks, 'datalabel', {'font-size': 11, 'color': '#243743'})
    element(table, 'rows', ids[dimension])
    element(table, 'cols', ids[measure])
    return name


def dashboard(parent, name, ds, sheets, subtitle, conclusion, caution):
    dash = element(parent, 'dashboard', name=name)
    title = element(element(element(dash, 'layout-options'), 'title'), 'formatted-text')
    element(title, 'run', name, fontname='Arial', fontsize=24, bold='true', fontcolor='#152d3c')
    element(dash, 'size', maxheight=900, maxwidth=1280, minheight=900, minwidth=1280)
    element(element(dash, 'datasources'), 'datasource', caption=ds, name=ds)
    zones = element(dash, 'zones')
    base = element(zones, 'zone', id=1, type='layout-basic', x=0, y=0, w=100000, h=100000)
    element(base, 'zone', id=2, type='title', x=1800, y=1600, w=96400, h=6500)
    for i, (value, y, height, size, color) in enumerate([
        (subtitle, 8700, 5700, 12, '#576972'),
        (conclusion, 14800, 6600, 15, '#087f8c'),
        (caution, 90300, 8500, 11, '#576972')], start=3):
        zone = element(base, 'zone', id=i, type='text', x=1800, y=y, w=96400, h=height)
        element(element(zone, 'formatted-text'), 'run', value, fontname='Arial', fontsize=size, fontcolor=color)
    for i, sheet in enumerate(sheets):
        element(base, 'zone', id=10+i, name=sheet, show_title='true', x=1800+(i%2)*49100,
                y=22500+(i//2)*33600, w=47300, h=31600)
    return dash


def build():
    evaluation = json.loads((ROOT/'results/evaluation.json').read_text(encoding='utf-8'))
    benchmark = json.loads((ROOT/'results/benchmark.json').read_text(encoding='utf-8'))
    labels = {'popularity': 'Popularity', 'content': 'Content', 'listening': 'Shared listeners',
              'content_listening': 'Content plus listeners', 'hybrid': 'Full hybrid'}
    qschema = [('Method', 'string', 'dimension', None), ('Recovered targets', 'integer', 'measure', 'n0'),
               ('Recall at 10', 'real', 'measure', 'p1'), ('NDCG at 10', 'real', 'measure', 'n4'),
               ('Catalog coverage', 'real', 'measure', 'p2'), ('Content diversity', 'real', 'measure', 'n3'),
               ('Seconds per evaluated user', 'real', 'measure', 'n3'), ('Evaluated users', 'integer', 'measure', 'n0')]
    rschema = [('Interaction share percent', 'integer', 'dimension', 'n0'),
               ('Matched listening pairs', 'integer', 'measure', 'n0'), ('Processing seconds', 'real', 'measure', 'n2'),
               ('Fresh graph import seconds', 'real', 'measure', 'n2'), ('Median request seconds', 'real', 'measure', 'n3'),
               ('First request seconds', 'real', 'measure', 'n3'), ('Users', 'integer', 'measure', 'n0')]
    qrows = [[labels[k], round(v['recall_at_10']*evaluation['evaluated_users']), v['recall_at_10'], v['ndcg_at_10'],
              v['catalog_coverage'], v['diversity'], v['seconds'], evaluation['evaluated_users']]
             for k, v in evaluation['methods'].items()]
    rrows = [[round(r['fraction']*100), r['matched_pairs'], r['seconds'], r['graph_import_seconds'],
              statistics.median(r['full_hybrid_request_seconds']), r['full_hybrid_request_seconds'][0], r['users']]
             for r in benchmark['runs']]
    assert [r[1] for r in qrows] == [6, 0, 30, 14, 15]
    assert [r[0] for r in rrows] == [10, 25, 50, 100]
    workbook = ET.Element('workbook', {'version': '18.1', 'source-platform': 'win', 'locale': 'en_US'})
    element(workbook, 'style-theme', name='smooth')
    sources = element(workbook, 'datasources')
    qdefs = datasource(sources, 'Quality', 'quality.csv', qschema)
    rdefs = datasource(sources, 'Runtime', 'runtime.csv', rschema)
    actions = element(workbook, 'actions')
    for i, (dashname, field) in enumerate([('Recommendation quality', 'Method'), ('Runtime and scale', 'Interaction share percent')],1):
        action = element(actions, 'action', caption=f'Highlight {field}', name=f'[Action{i}]')
        element(action, 'activation', auto_clear='true', type='on-select')
        element(action, 'source', dashboard=dashname, type='sheet')
        command = element(action, 'command', command='tsc:brush')
        element(command, 'param', name='field-captions', value=field)
        element(command, 'param', name='target', value=dashname)
    sheets = element(workbook, 'worksheets')
    quality_sheets = []
    for title, measure, context in [
        ('Hidden songs recovered out of 100', 'Recovered targets', 'One hidden test target per user. Larger is better in this sample.'),
        ('Ranking quality NDCG at 10', 'NDCG at 10', 'NDCG rewards ranking the hidden target earlier. Range zero to one.'),
        ('Share of catalog recommended', 'Catalog coverage', 'Distinct recommended track IDs divided by 50,683 catalog tracks.'),
        ('Variation within recommendations', 'Content diversity', 'Mean content distance. More variation does not mean better music.')]:
        quality_sheets.append(worksheet(sheets, title, 'Quality', qdefs, 'Method', measure, context,
                                        '#087f8c', ['Recall at 10', 'Seconds per evaluated user', 'Evaluated users']))
    runtime_sheets = []
    for title, measure, context in [
        ('Spark processing time', 'Processing seconds', 'Reads full CSVs before hash selection. The full run is reused and overlapped other work.'),
        ('Fresh Neo4j import time', 'Fresh graph import seconds', 'Isolated databases. Server startup excluded. Heap 512 MB and page cache 256 MB.'),
        ('Median of ten recommendation requests', 'Median request seconds', 'Ten single-song requests: one initial index build and nine that reuse it. Not cold-start latency.'),
        ('First recommendation request', 'First request seconds', 'First request builds the metadata index. It does not include server startup.')]:
        runtime_sheets.append(worksheet(sheets, title, 'Runtime', rdefs, 'Interaction share percent', measure, context,
                                        '#315b78', ['Matched listening pairs', 'Users']))
    dashboards = element(workbook, 'dashboards')
    dashboard(dashboards, 'Recommendation quality', 'Quality', quality_sheets,
              '50,683 songs    962,037 listeners    9,711,301 records    Evaluation sample: 100 users',
              'Shared listeners recovered 30 targets. The full hybrid recovered 15, compared with 14 for the two-signal hybrid.',
              'Click a bar to highlight the same method across views. Hover for details. Click blank space to clear.\nFirst 100 eligible IDs in lexical order, not a random population sample. Diversity describes feature variation, not enjoyment.')
    dashboard(dashboards, 'Runtime and scale', 'Runtime', runtime_sheets,
              'Windows 11    12 logical processors    Spark local[2]    Full metadata catalog at every subset size',
              'Full processing: 950.49 s. Fresh full graph import: 524.35 s. Request medians mainly reflect reuse of the metadata index.',
              'Click a bar to highlight the same interaction share across views. Hover for counts and timing scope.\nShared machine, full CSV reads and overlapping workloads. These measurements do not establish distributed scaling or peak capacity.')
    windows = element(workbook, 'windows', **{'saved-dpi-scale-factor': '1.0', 'source-height': '1000', 'source-width': '1400'})
    for name, names in [('Recommendation quality', quality_sheets), ('Runtime and scale', runtime_sheets)]:
        window = element(windows, 'window', **{'class': 'dashboard', 'name': name, 'maximized': 'true'})
        viewpoints = element(window, 'viewpoints')
        for sheet in names: element(element(viewpoints, 'viewpoint', name=sheet), 'zoom', type='entire-view')
        element(window, 'active', id=-1)
    for name in quality_sheets+runtime_sheets:
        window = element(windows, 'window', **{'class': 'worksheet', 'name': name})
        element(element(window, 'viewpoint'), 'zoom', type='entire-view')
    element(workbook, 'thumbnails')
    ET.indent(workbook, space='  ')
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='tableau-music-') as directory:
        stage = Path(directory)
        (stage/'Data').mkdir()
        for filename, schema, rows in [('quality.csv', qschema, qrows), ('runtime.csv', rschema, rrows)]:
            with (stage/'Data'/filename).open('w', encoding='utf-8', newline='') as stream:
                writer = csv.writer(stream); writer.writerow([field[0] for field in schema]); writer.writerows(rows)
        ET.ElementTree(workbook).write(stage/'Music_Recommendation_Dashboard.twb', encoding='utf-8', xml_declaration=True)
        provenance = {'sources': {name: hashlib.sha256((ROOT/'results'/name).read_bytes()).hexdigest()
                                  for name in ['evaluation.json','benchmark.json']},
                      'scope': 'Aggregate measured results only. No raw dataset or user-level records.',
                      'tableau_open_verified': False,
                      'verification_limit': 'Desktop app access was not approved; workbook structure and source values were checked.'}
        (stage/'provenance.json').write_text(json.dumps(provenance, indent=2), encoding='utf-8')
        package = OUT/'Music_Recommendation_Dashboard.twbx'
        with ZipFile(package, 'w', ZIP_DEFLATED) as archive:
            for file in sorted(stage.rglob('*')):
                if file.is_file(): archive.write(file, file.relative_to(stage).as_posix())
    with ZipFile(package) as archive:
        assert archive.testzip() is None
        parsed = ET.fromstring(archive.read('Music_Recommendation_Dashboard.twb'))
        assert len(parsed.findall('./worksheets/worksheet')) == 8
        assert len(parsed.findall('./dashboards/dashboard')) == 2
        sheet_names = {s.get('name') for s in parsed.findall('./worksheets/worksheet')}
        for zone in parsed.findall('./dashboards/dashboard/zones/zone/zone'):
            if zone.get('name'): assert zone.get('name') in sheet_names
        for conn in parsed.findall('.//connection[@class="textscan"]'):
            assert f"{conn.get('directory')}/{conn.get('filename')}" in archive.namelist()
        assert len(list(csv.DictReader(archive.read('Data/quality.csv').decode().splitlines()))) == 5
        assert len(list(csv.DictReader(archive.read('Data/runtime.csv').decode().splitlines()))) == 4
    print(f'Created {package.name}: 2 dashboards, 8 worksheets, 2 embedded result tables.')


if __name__ == '__main__':
    build()
