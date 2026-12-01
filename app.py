"""A simple search page backed by saved results, not the raw listening table."""
import html
import json
import logging
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components
from pyvis.network import Network
from music.store import Catalog
from music.engine import get_engine, playlist_csv
from music.media import spotify_link, preview_available

st.set_page_config(page_title='Spotify Song Recommender', layout='centered')
ROOT = Path(os.getenv('ARTIFACTS_DIR', 'artifacts'))
st.title('Welcome to the Spotify Song Recommender!')
st.write('Enter a song and its artist. Choose a match, then find songs to try next.')
if not (ROOT / 'catalog.sqlite').exists():
    st.info('Your music catalog is not ready yet. Download the two CSV files from Kaggle, then follow the preparation steps in the README. Come back here when preparation finishes.')
    st.stop()
if (ROOT / 'catalog_mode.json').exists():
    mode = json.loads((ROOT / 'catalog_mode.json').read_text())
    if mode.get('mode') == 'content_only':
        st.info('Content-only catalog: these suggestions use audio features and tags. Run the full preparation steps to add listening-history and graph evidence.')


@st.cache_data(ttl=3600, show_spinner=False)
def check_previews(urls):
    with ThreadPoolExecutor(max_workers=4) as workers:
        return dict(zip(urls, workers.map(preview_available, urls)))


@st.cache_resource(show_spinner=False)
def graph_service(uri, user, password):
    from music.graph import MusicGraph
    return MusicGraph(uri=uri, user=user, password=password)


def show_song(song, position=None):
    if position is None:
        st.write(f"**{song['name']}** by {song['artist']}")
    else:
        st.subheader(f"{position}. {song['name']} by {song['artist']}")
    url = song.get('spotify_preview_url')
    if st.session_state.get('load_previews', False) and st.session_state.get('preview_status', {}).get(url, False):
        st.audio(url, format='audio/mp3')
        st.caption('If the player cannot start, try the Spotify link. Availability can change.')
    elif not st.session_state.get('load_previews', False):
        st.caption('Previews are off. Enable audio previews above to check availability.')
    else:
        st.caption('Preview unavailable')
    link = spotify_link(song.get('spotify_id'))
    if link: st.link_button('Open in Spotify', link)


try:
    catalog = Catalog(ROOT / 'catalog.sqlite')
    engine = get_engine(ROOT / 'catalog.sqlite')
except Exception:
    logging.exception('Could not open serving database')
    st.error('The catalog could not be opened. Run the catalog-building step in the README again, then refresh this page.')
    st.stop()

title = st.text_input('Enter a song name:', key='song_name')
artist = st.text_input('Enter the artist name:', key='artist_name')
matches, approximate = engine.search(title.strip(), artist.strip()) if title.strip() or artist.strip() else ([], False)
if matches and approximate:
    st.caption('No exact match. These titles look similar; choose the recording you intended.')
if (title or artist) and not matches:
    st.info('No matching songs yet. Try a shorter part of the title, or clear the artist field.')
if len(matches) == 40:
    st.caption('Showing the first 40 matches. Add more of the title or artist to narrow the search.')
selected = st.selectbox('Choose the matching song', [song['track_id'] for song in matches],
    format_func=lambda key: next(f"{s['name']} — {s['artist']} ({key[-6:]})" for s in matches if s['track_id'] == key), index=None)
multi = st.checkbox('Use more than one song')
st.caption('New here? Add three favourite songs to give the list a broader starting point.')
if 'basket' not in st.session_state: st.session_state.basket = []
if multi:
    if st.button('Add selected song', disabled=selected is None):
        if selected not in st.session_state.basket:
            if len(st.session_state.basket) < 5: st.session_state.basket.append(selected)
            else: st.warning('You have five songs already. Remove one before adding another.')
    st.session_state.basket = st.multiselect('Your starting songs (up to five)', st.session_state.basket,
        default=st.session_state.basket, format_func=lambda key: f"{catalog.song(key)['name']} — {catalog.song(key)['artist']}")
seeds = st.session_state.basket if multi else ([selected] if selected else [])
count = st.selectbox('How many recommendations do you want?', [5, 10, 15, 20], index=1)
use_duration = st.checkbox('Build a playlist within a time limit')
target_minutes = st.number_input('Playlist time limit in minutes', min_value=5, max_value=180, value=30, step=5, disabled=not use_duration)
balance = st.slider('Recommendation balance: shared listeners → similar sound', 0, 100, 35)/100
variety = st.slider('Variety: familiar choices → more exploration', 0, 80, 30)/100
artist_limit = st.checkbox('Keep at most two songs per artist')
activity = st.selectbox('Choose a listening activity', ['Any', 'Calm', 'Workout', 'Upbeat'])
fresh = st.checkbox('Avoid songs shown earlier in this session')
st.checkbox('Load audio previews when available', key='load_previews')
st.caption('Calm: energy ≤ 0.4. Workout: energy ≥ 0.7. Upbeat: valence ≥ 0.6. These are simple feature rules, not mood predictions. Valence describes musical positivity.')
st.caption('PageRank follows connections from your choices. Listener weight decreases when fewer starting songs have listening evidence. Variety reduces repetition after scoring.')
for field in ['liked', 'disliked', 'seen']:
    if field not in st.session_state:
        st.session_state[field] = []
view = st.radio('Explore the project', ['Recommendations', 'Explore Connections', 'Data and Results'], horizontal=True)
if view == 'Recommendations':
    if st.button('Get Recommendations', type='primary', disabled=not seeds):
        started = time.perf_counter()
        with st.spinner('Finding songs that connect with your choices…'):
            try:
                results = engine.recommend(seeds, count=200 if use_duration else count, balance=balance, variety=variety,
                    max_per_artist=2 if artist_limit else 0, activity=activity,
                    target_minutes=target_minutes if use_duration else 0,
                    liked=st.session_state.liked, disliked=st.session_state.disliked,
                    seen=st.session_state.seen if fresh else ())
                st.session_state.results = results
                st.session_state.result_seeds = list(seeds)
                st.session_state.requested_count = count
                st.session_state.playlist_limit = target_minutes if use_duration else 0
                st.session_state.latency = time.perf_counter()-started
                st.session_state.seen = sorted(set(st.session_state.seen) | {r['song']['track_id'] for r in results})
            except Exception:
                logging.exception('Recommendation request failed')
                st.error('We could not build this list. Choose your starting songs again. If this continues, rebuild the saved catalog using the README.')
    if st.button('Clear my feedback and previously shown songs'):
        for field in ['liked', 'disliked', 'seen']:
            st.session_state[field] = []
        st.success('Your session choices have been cleared. Request a new list when ready.')
    st.caption(f"Session feedback: {len(st.session_state.liked)} liked, {len(st.session_state.disliked)} disliked. Likes become starting songs; dislikes and their duplicate recordings are excluded from the next request. Nothing is written to your dataset.")
    if 'results' in st.session_state:
        if st.session_state.load_previews:
            songs = [catalog.song(k) for k in st.session_state.result_seeds] + [r['song'] for r in st.session_state.results]
            urls = tuple(sorted({s.get('spotify_preview_url') for s in songs if s.get('spotify_preview_url')}))
            preview_started = time.perf_counter()
            st.session_state.preview_status = check_previews(urls)
            st.caption(f'Optional preview availability checks: {time.perf_counter()-preview_started:.2f} seconds. Remote playback may take longer.')
        st.subheader('Your selected songs')
        for seed in st.session_state.result_seeds: show_song(catalog.song(seed))
        st.caption('Personalized PageRank uses a bounded local graph of saved training neighbours and metadata. Neo4j remains available in Explore Connections.')
        st.subheader('Songs to try next')
        if st.session_state.get('playlist_limit'):
            seconds = sum(r['song'].get('duration_ms') or 0 for r in st.session_state.results)/1000
            st.info(f"Playlist length: {int(seconds//60)} minutes {int(seconds%60)} seconds, within your {st.session_state.playlist_limit}-minute limit. Songs with missing durations are skipped. The selection may leave unused time.")
        elif len(st.session_state.results) < st.session_state.requested_count:
            st.info('There are fewer supported matches than requested. Try a different starting song, choose Any activity, or turn off the artist limit and freshness option.')
        for index, result in enumerate(st.session_state.results, 1):
            show_song(result['song'], index)
            st.write(result['explanation'])
            key = result['song']['track_id']
            left, right = st.columns(2)
            if left.button('More like this', key='like_'+key):
                st.session_state.liked = list(dict.fromkeys(st.session_state.liked+[key]))[-5:]
                st.session_state.disliked = [k for k in st.session_state.disliked if k != key]
                st.rerun()
            if right.button('Skip this song', key='dislike_'+key):
                st.session_state.disliked = list(dict.fromkeys(st.session_state.disliked+[key]))
                st.session_state.liked = [k for k in st.session_state.liked if k != key]
                st.rerun()
            with st.expander('How this song was scored'):
                names = {'content':'Sound and tags', 'listening':'Shared listeners', 'graph':'Personalized PageRank'}
                st.table({'Evidence':[names.get(key,key) for key in result['signals']],
                          'Score':[f'{score:.3f}' if score is not None else 'Unavailable' for score in result['signals'].values()]})
                st.caption('Scores are percentile ranks among this request’s candidates. Zero means no positive evidence. These values are not probabilities of liking a song.')
            st.divider()
        st.download_button('Download this playlist as CSV', playlist_csv(st.session_state.results), 'my_music_playlist.csv', 'text/csv')
        st.caption('The download contains names, Spotify links, and available song durations. Time-limited selection respects the limit but does not guarantee an exact fit or publish to Spotify.')
        st.caption(f"Recommendations took {st.session_state.latency:.2f} seconds, excluding preview checks. Results stay here until you request a new list.")

if view == 'Explore Connections':
    st.write('Songs connect to artists, tags, genres, and listeners. A line shows a stored relationship, not proof that you will like a song.')
    if st.button('Show connections', disabled=not seeds):
        graph = None
        try:
            graph = graph_service(os.getenv('NEO4J_URI', 'bolt://localhost:7687'), os.getenv('NEO4J_USER', 'neo4j'), os.environ['NEO4J_PASSWORD'])
            fingerprint = catalog.db.execute("SELECT value FROM metadata WHERE key='training_fingerprint'").fetchone()
            if not fingerprint or not graph.matches_training(fingerprint[0]):
                raise ValueError('Import the matching training graph before exploring connections.')
            rows = graph.neighborhood(seeds[0])
            network = Network(height='450px', width='100%', bgcolor='white', cdn_resources='in_line')
            colors = {'Song': '#3b82f6', 'Artist': '#a855f7', 'Tag': '#eab308', 'Genre': '#16a34a', 'User': '#f97316'}
            network.add_node('Song:'+seeds[0], label=catalog.song(seeds[0])['name'], color=colors['Song'])
            for row in rows:
                target = row['kind']+':'+row['target']
                label = 'Listener '+row['target'][:6] if row['kind'] == 'User' else row['name']
                network.add_node(target, label=label, title=html.escape(row['kind']+': '+label), color=colors.get(row['kind'], '#777777'))
                relationship_names = {'LISTENED_TO':'Listened to', 'PERFORMED_BY':'Performed by', 'HAS_TAG':'Tagged as', 'HAS_GENRE':'Genre'}
                network.add_edge('Song:'+seeds[0], target, title=relationship_names.get(row['relationship'], 'Connected to'))
            components.html(network.generate_html(), height=470)
            st.caption('Blue: songs · Purple: artists · Yellow: tags · Green: genres · Orange: listeners. Drag nodes or hover for details. At most 40 nodes are shown.')
        except Exception:
            st.info('Connections are not ready. Start Neo4j and run the graph import described in the README, then try again.')

if view == 'Data and Results':
    report = ROOT / 'inspection.json'
    if report.exists():
        data = json.loads(report.read_text(encoding='utf-8'))
        st.subheader('Measured source data')
        users = data['history']['unique_ids'].get('history:user_id',0)
        st.write(f"Song rows: {data['songs']['rows']:,} · Listeners: {users:,} · Listening records: {data['history']['rows']:,}")
        st.json(data)
    else:
        st.info('Run the inspection command to measure the source files. No dataset counts are assumed.')
    import pandas as pd
    popular = pd.read_sql_query('SELECT s.name,s.artist,p.listeners,p.total_plays FROM popularity p JOIN songs s ON s.id=p.id ORDER BY p.total_plays DESC LIMIT 15', catalog.db)
    if not popular.empty:
        st.plotly_chart(px.bar(popular, x='name', y='total_plays', title='Most-played songs in training records', labels={'name':'Song','total_plays':'Total plays'}), use_container_width=True)
        artists = pd.read_sql_query('SELECT s.artist,sum(p.total_plays) AS plays FROM popularity p JOIN songs s ON s.id=p.id GROUP BY s.artist ORDER BY plays DESC LIMIT 15', catalog.db)
        st.plotly_chart(px.bar(artists, x='artist', y='plays', title='Most-played artists in training records'), use_container_width=True)
    tags, genres = Counter(), Counter()
    for song in catalog.songs():
        tags.update(song['tags']); genres.update(song['genres'])
    for label, counts in [('Tags', tags), ('Genres', genres)]:
        if counts:
            st.plotly_chart(px.bar(x=list(dict(counts.most_common(15))), y=list(dict(counts.most_common(15)).values()), labels={'x': label, 'y':'Songs'}, title=f'Most common {label.lower()}'), use_container_width=True)
    st.caption('A tag is a listener label, such as “happy”; a genre is a separate field. Missing labels are omitted. Plays count repeated listening; records count user–song pairs.')
    for name, x, y, title_text in [('activity','songs_per_user','users','Training songs per listener'), ('play_distribution','log2_plays','count','Play-count distribution (powers of two)')]:
        if (ROOT / name).exists():
            frame = pd.read_parquet(ROOT / name)
            if name == 'play_distribution':
                frame = frame.sort_values('log2_plays')
                frame['Play range'] = frame.log2_plays.map(lambda exponent: f'{2**int(exponent):,} to under {2**(int(exponent)+1):,}')
                x = 'Play range'
                title_text = 'How often a listener played a song'
            st.plotly_chart(px.bar(frame, x=x, y=y, title=title_text,
                labels={'count':'User–song records', 'users':'Listeners', 'songs_per_user':'Different songs per listener'}), use_container_width=True)
    for name in ['processing', 'graph_import', 'evaluation', 'benchmark', 'upgraded_evaluation']:
        path = ROOT / f'{name}.json'
        if path.exists():
            with st.expander(name.replace('_',' ').title()): st.json(json.loads(path.read_text(encoding='utf-8')))
        else: st.caption(f'{name.replace("_", " ").capitalize()}: no measured output yet.')
    if (ROOT / 'evaluation.json').exists():
        measured = json.loads((ROOT / 'evaluation.json').read_text())
        if measured.get('evaluated_users', 0):
            comparison = pd.DataFrame.from_dict(measured['methods'], orient='index').reset_index(names='Method')
            st.plotly_chart(px.bar(comparison, x='Method', y=['recall_at_10','ndcg_at_10'], barmode='group', title='Held-out recommendation quality'), use_container_width=True)
            st.caption(f"Measured on {measured['evaluated_users']} eligible users. Missing methods were not evaluated.")
    upgraded_path = ROOT / 'upgraded_evaluation.json'
    if not upgraded_path.exists():
        upgraded_path = Path(__file__).parent / 'results' / 'upgraded_evaluation.json'
    if upgraded_path.exists():
        upgraded = json.loads(upgraded_path.read_text(encoding='utf-8'))
        comparison = pd.DataFrame.from_dict(upgraded['methods'], orient='index').reset_index(names='Method')
        st.plotly_chart(px.bar(comparison, x='Method', y=['recall_at_10', 'ndcg_at_10'], barmode='group', title='Upgraded comparison on the same hidden songs'), use_container_width=True)
        st.caption(f"Saved project study: {upgraded['test_users']} sampled test users, up to five training seeds each. This is a different protocol from the historical study above; it is not a live evaluation of your session or a replacement catalog.")
    if (ROOT / 'benchmark.json').exists():
        measured = json.loads((ROOT / 'benchmark.json').read_text())
        if measured.get('runs'):
            timing = pd.DataFrame(measured['runs'])
            st.plotly_chart(px.line(timing, x='fraction', y='seconds', markers=True, labels={'fraction':'Share of interactions','seconds':'Processing seconds'}, title='Measured local processing time'), use_container_width=True)
            if 'graph_import_seconds' in timing and timing.graph_import_seconds.notna().any():
                st.plotly_chart(px.line(timing, x='fraction', y='graph_import_seconds', markers=True,
                    labels={'fraction':'Share of interactions','graph_import_seconds':'Import seconds'}, title='Fresh graph import time'), use_container_width=True)
            if 'full_hybrid_request_seconds' in timing:
                timing['Median request seconds'] = timing.full_hybrid_request_seconds.map(lambda values: pd.Series(values).median())
                st.plotly_chart(px.line(timing, x='fraction', y='Median request seconds', markers=True,
                    labels={'fraction':'Share of interactions'}, title='Full-hybrid recommendation time'), use_container_width=True)
            st.caption('These are local measurements on a shared machine. The full processing run is reused, and graph startup is excluded. Read the saved measurement notes before comparing timings.')
catalog.close()
