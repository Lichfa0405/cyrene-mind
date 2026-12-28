"""Independent port acceptance: six sources, legacy parity, synthetic fixtures only."""
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from memory_port.contracts import AccessDenied, MaterialInvalid, MemoryPort, MemoryUnavailable
from memory_port.sqlite_port import SqliteMemoryPort
from memory_port.synthetic_port import FixtureRecord, SyntheticMemoryPort
from thinker import evidence, memory_access
from thinker.privacy import sanitize_payload

OWNER = 'reader'
SCOPE = {
    'sources': ['event', 'l0', 'l1', 'l2', 'task', 'relationship'],
    'since': 10, 'until': 100,
    'projects': {
        'alpha': ['event:1', 'event:2', 'event:3', 'event:5', 'event:6', 'event:8',
                  'l0:1', 'l1:1', 'l2:1', 'l2:2', 'task:1', 'relationship:self'],
        'sibling': ['event:4'],
    },
    'links': {'l2:1': ['event:1', 'event:4', 'event:6'], 'l2:2': ['event:6']},
}
LEGACY = {'event_ids': [1, 2, 3, 6, 8], 'task_ids': [1], 'since': 10, 'until': 100}

# Independent fixture projection; no synthetic fixture is read from candidate SQL.
RECORDS = (
    FixtureRecord(OWNER, 'event:1', 10.0, 'user: raw linked blue', ('user', 'raw linked blue')),
    FixtureRecord(OWNER, 'event:2', 65.0, 'user: password=unrelated_test_value blue',
                  ('user', 'password=unrelated_test_value blue')),
    FixtureRecord(OWNER, 'event:3', 70.0, 'assistant: same time', ('assistant', 'same time')),
    FixtureRecord(OWNER, 'event:4', 99.0, 'user: sibling record', ('user', 'sibling record')),
    FixtureRecord(OWNER, 'event:5', 60.0, 'user: ' + 'X' * 250, ('user', 'X' * 250)),
    FixtureRecord(OWNER, 'event:6', 9.0, 'user: too old', ('user', 'too old')),
    FixtureRecord(OWNER, 'event:7', 90.0, 'user: ungranted record', ('user', 'ungranted record')),
    FixtureRecord('other', 'event:8', 94.0, 'user: other owner', ('user', 'other owner')),
    FixtureRecord(OWNER, 'l0:1', 100.0, 'environment / project color: blue'),
    FixtureRecord(OWNER, 'l1:1', 70.0, 'progress: blue'),
    FixtureRecord(OWNER, 'l2:1', 20.0, 'summary says blue'),
    FixtureRecord(OWNER, 'l2:2', 30.0, 'no authorized raw'),
    FixtureRecord(OWNER, 'task:1', 80.0, 'exhibit [active]\nblue pending',
                  ('exhibit', 'active', 'blue pending')),
    FixtureRecord(OWNER, 'relationship:self', 90.0, 'friend / recent_mood: calm'),
)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'fixture.db'
    with sqlite3.connect(path) as conn:
        conn.executescript('''
            CREATE TABLE event_stream(id INTEGER,user_id TEXT,role TEXT,content TEXT,created_at REAL);
            CREATE TABLE l0_profile(id INTEGER,user_id TEXT,category TEXT,key TEXT,value TEXT,updated_at REAL);
            CREATE TABLE l1_working(id INTEGER,user_id TEXT,key TEXT,value TEXT,updated_at REAL);
            CREATE TABLE l2_events(id INTEGER,user_id TEXT,event_time REAL,created_at REAL,content TEXT);
            CREATE TABLE tasks(id INTEGER,user_id TEXT,title TEXT,status TEXT,summary TEXT,updated_at REAL);
            CREATE TABLE relationship_state(user_id TEXT,stage TEXT,recent_mood TEXT,updated_at REAL);
            INSERT INTO event_stream VALUES
                (1,'reader','user','raw linked blue',10),
                (2,'reader','user','password=unrelated_test_value blue',65),
                (3,'reader','assistant','same time',70),
                (4,'reader','user','sibling record',99),
                (6,'reader','user','too old',9),
                (7,'reader','user','ungranted record',90),
                (8,'other','user','other owner',94);
            INSERT INTO l0_profile VALUES (1,'reader','environment','project color','blue',100);
            INSERT INTO l1_working VALUES (1,'reader','progress','blue',70);
            INSERT INTO l2_events VALUES (1,'reader',20,98,'summary says blue'),
                                         (2,'reader',NULL,30,'no authorized raw');
            INSERT INTO tasks VALUES (1,'reader','exhibit','active','blue pending',80);
            INSERT INTO relationship_state VALUES ('reader','friend','calm',90),
                                                  ('other','stranger','private',90);
        ''')
        conn.execute('INSERT INTO event_stream VALUES (5,?,?,?,?)',
                     (OWNER, 'user', 'X' * 250, 60))
    return path


@pytest.fixture(params=['sqlite', 'synthetic'])
def make_port(request, db):
    def make(scope=None, owner=OWNER):
        provided = deepcopy(SCOPE) if scope is None else scope
        if request.param == 'sqlite':
            return SqliteMemoryPort(db, owner, provided)
        return SyntheticMemoryPort(owner, provided, RECORDS)
    return make


def refs(rows):
    return [row['ref'] for row in rows]


def hashes(path: Path):
    return {item.name: sha256(item.read_bytes()).hexdigest() for item in path.parent.iterdir()
            if item.is_file()}


def test_six_sources_order_and_scope(make_port):
    port = make_port()
    rows = port.query({'project': 'alpha'})
    assert refs(rows) == ['l0:1', 'relationship:self', 'task:1', 'event:3', 'l1:1', 'event:2',
                          'event:5', 'l2:2', 'l2:1', 'event:1']
    assert {row['kind'] for row in rows} == set(SCOPE['sources'])
    assert all(len(row['version']) == 64 for row in rows)
    assert 'unrelated_test_value' not in str(rows)
    assert '[REDACTED]' in str(rows)
    assert 'sibling record' not in str(rows)
    assert 'other owner' not in str(rows)
    assert 'too old' not in str(rows)
    assert 'ungranted record' not in str(rows)
    # Event time, not insertion time; fallback to created_at if event_time NULL.
    assert {row['ref']: row['timestamp'] for row in rows}['l2:1'] == 20.0
    assert {row['ref']: row['timestamp'] for row in rows}['l2:2'] == 30.0


def test_first_and_append_budget_and_duplicate_exclusion(make_port):
    port = make_port()
    first = port.query({'project': 'alpha'}, limit=5)
    second = port.query({'project': 'alpha'}, limit=5, exclude_refs=refs(first))
    assert len(first) == len(second) == 5
    assert len(set(refs(first) + refs(second))) == 10
    assert refs(first + second) == refs(port.query({'project': 'alpha'}))
    tight = port.query({'project': 'alpha', 'sources': ['event']}, max_chars=36)
    assert refs(tight) == ['event:3']  # large and credential rows excluded before limit
    assert sum(len(row['quote']) for row in tight) <= 36
    assert port.query({}, limit=0) == []
    assert port.query({}, max_chars=0) == []


def test_links_same_project_time_and_remaining_budget(make_port):
    port = make_port()
    first = port.query({'project': 'alpha', 'sources': ['l2']})
    assert refs(first) == ['l2:2', 'l2:1']
    assert port.link_availability(refs(first), max_chars=100, max_items=1) == {
        'l2:2': False, 'l2:1': True}
    assert port.link_availability(refs(first), max_chars=100, max_items=0) == {
        'l2:2': False, 'l2:1': False}
    assert port.link_availability(refs(first), max_chars=100, exclude_refs=('event:1',)) == {
        'l2:2': False, 'l2:1': False}
    assert port.link_availability(refs(first), max_chars=5) == {'l2:2': False, 'l2:1': False}
    assert refs(port.query({'from_ref': 'l2:1', 'project': 'alpha', 'sources': ['event']})) == ['event:1']
    assert port.query({'from_ref': 'l2:2', 'project': 'alpha'}) == []
    with pytest.raises(AccessDenied):
        port.link_availability(['l2:333'], max_chars=100)


@pytest.mark.parametrize('query_request', [
    {'subject': 'other'}, {'project': 'missing'}, {'since': 9}, {'until': 101},
    {'sources': ['never']}, {'owner': 'other'}, {'path': '/not-a-source.db'},
    {'sql': 'SELECT * FROM event_stream'}, {'scope': SCOPE},
    {'refs': ['event:7']}, {'project': 'alpha', 'refs': ['event:4']},
    {'from_ref': 'l2:333'}, {'refs': ['event:1', 'event:1']},
])
def test_reject_forged_or_widened_requests(make_port, query_request):
    with pytest.raises(AccessDenied):
        make_port().query(query_request)


def test_owner_and_missing_returns_no_existence_hint(make_port):
    port = make_port()
    assert port.query({'refs': ['event:8']}) == []
    assert port.query({'refs': ['event:6']}) == []
    assert port.query({'keyword': 'record does not exist'}) == []


def test_bound_scope_copy_and_concurrent_narrow_views(make_port):
    scope = memory_access.narrow_scope(deepcopy(SCOPE), {'project': 'alpha'})
    alpha = make_port(scope)
    # Mutating caller-owned trusted config after binding cannot expand the port.
    scope['projects']['alpha'].append('event:4')
    scope['until'] = 101
    sibling = make_port(memory_access.narrow_scope(deepcopy(SCOPE), {'project': 'sibling'}))
    with ThreadPoolExecutor(max_workers=8) as workers:
        jobs = [workers.submit(p.query, {}) for p in [alpha, sibling] * 8]
    for idx, job in enumerate(jobs):
        assert ('event:4' in refs(job.result())) == bool(idx % 2)
    with pytest.raises(AccessDenied):
        alpha.query({'project': 'sibling'})
    result = alpha.query({'refs': ['l2:1']})
    result[0]['quote'] = 'tampered'
    assert 'tampered' not in str(alpha.query({'refs': ['l2:1']}))


def test_legacy_scope_and_snapshot(make_port):
    port = make_port(deepcopy(LEGACY))
    assert refs(port.query({})) == ['task:1', 'event:3', 'event:2', 'event:1']
    assert refs(port.snapshot()) == ['event:1', 'event:2', 'event:3', 'task:1']
    assert 'unrelated_test_value' not in str(port.snapshot())
    assert '[REDACTED]' in str(port.snapshot())
    with pytest.raises(AccessDenied):
        port.query({'project': 'alpha'})
    with pytest.raises(AccessDenied):
        port.query({'sources': ['l0']})


def test_same_input_as_original_and_no_writes(db):
    before = hashes(db)
    port = SqliteMemoryPort(db, OWNER, deepcopy(SCOPE))
    for request in ({}, {'project': 'alpha'}, {'since': 20, 'until': 80},
                    {'keyword': 'blue'}, {'sources': ['event']}, {'from_ref': 'l2:1'}):
        original = memory_access.query(db, OWNER, SCOPE, request)
        assert port.query(deepcopy(request)) == sanitize_payload(original)
    assert port.link_availability(['l2:1', 'l2:2'], max_chars=100) == memory_access.link_availability(
        db, OWNER, SCOPE, ['l2:1', 'l2:2'], max_chars=100)
    old = SqliteMemoryPort(db, OWNER, deepcopy(LEGACY))
    assert old.snapshot() == sanitize_payload(evidence.snapshot(db, OWNER, LEGACY))
    assert hashes(db) == before


def test_missing_and_corrupt_db_never_created_or_rebuilt(tmp_path):
    path = tmp_path / 'missing.db'
    with pytest.raises(MemoryUnavailable):
        SqliteMemoryPort(path, OWNER, deepcopy(SCOPE)).query({})
    assert not path.exists()
    path.write_bytes(b'not a database')
    before = path.read_bytes()
    with pytest.raises(MemoryUnavailable):
        SqliteMemoryPort(path, OWNER, deepcopy(SCOPE)).query({})
    assert path.read_bytes() == before


def test_snapshot_selection_cannot_replace_bound_grant(make_port):
    legacy = make_port(deepcopy(LEGACY))
    assert refs(legacy.snapshot({'event_ids': [2], 'task_ids': [], 'since': 60, 'until': 70})) == ['event:2']
    assert refs(legacy.snapshot({'sources': ['task']})) == ['task:1']
    for supplied in ({**LEGACY, 'event_ids': [7]}, {**LEGACY, 'since': 9},
                     {'path': '/untrusted.db'}):
        with pytest.raises(AccessDenied):
            legacy.snapshot(supplied)
    with pytest.raises(AccessDenied):
        make_port().snapshot(deepcopy(LEGACY))


def test_shared_protocol_and_redacted_expansion(db):
    scope = deepcopy(SCOPE)
    scope['projects']['alpha'].append('event:9')
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO event_stream VALUES (9,'reader','user','password=x',50)")
    data = (*RECORDS, FixtureRecord(OWNER, 'event:9', 50.0, 'user: password=x', ('user', 'password=x')))
    raw = memory_access.query(db, OWNER, scope, {'refs': ['event:9']})
    assert len(raw) == 1
    chars = len(raw[0]['quote'])
    assert len(sanitize_payload(raw)[0]['quote']) > chars
    for port in (SqliteMemoryPort(db, OWNER, scope), SyntheticMemoryPort(OWNER, scope, data)):
        assert isinstance(port, MemoryPort)
        assert port.query({'refs': ['event:9']}, max_chars=chars) == []
        row = port.query({'refs': ['event:9']})[0]
        assert row['version'] == raw[0]['version']
        assert row['quote'].endswith('password=[REDACTED]')


def test_bad_material_diagnostic_and_no_raw_text(db):
    legacy = {'event_ids': [1], 'task_ids': [], 'since': 10, 'until': 100}
    large = 'synthetic-marker-' + 'Z' * 2200
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE event_stream SET content=? WHERE id=1', (large,))
    data = (FixtureRecord(OWNER, 'event:1', 10.0, 'user: ' + large, ('user', large)),)
    for port in (SqliteMemoryPort(db, OWNER, legacy), SyntheticMemoryPort(OWNER, legacy, data)):
        with pytest.raises(MaterialInvalid) as exc:
            port.snapshot()
        assert 'synthetic-marker' not in str(exc.value)
        assert str(db) not in str(exc.value)
    with pytest.raises(MaterialInvalid):
        SyntheticMemoryPort(OWNER, SCOPE, (RECORDS[0], RECORDS[0]))


def test_synthetic_only_consumer_has_no_db_dependency(db, monkeypatch):
    from memory_port.demo import consume

    scope = deepcopy(SCOPE)
    scope['projects']['alpha'].remove('l2:2')  # latest visible summary has usable link
    scope['links'].pop('l2:2')
    before = hashes(db)
    real = consume(SqliteMemoryPort(db, OWNER, scope))
    assert hashes(db) == before
    assert refs(real['first']) == ['l2:1']
    assert refs(real['later']) == ['event:1']
    db.unlink()

    def refuse_database(*args, **kwargs):
        pytest.fail('synthetic adapter attempted to connect to SQLite')

    monkeypatch.setattr(sqlite3, 'connect', refuse_database)
    fake = SyntheticMemoryPort(OWNER, scope, RECORDS)
    assert consume(fake) == real
    assert not db.exists()


def test_stats_preserve_single_raw_admission_count_when_redaction_drops_row(db, monkeypatch):
    scope = deepcopy(SCOPE)
    scope['projects']['alpha'].append('event:9')
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO event_stream VALUES (9,'reader','user','password=x',50)")
    data = (*RECORDS, FixtureRecord(OWNER, 'event:9', 50.0, 'user: password=x', ('user', 'password=x')))
    original = memory_access.query
    request = {'refs': ['event:9']}
    raw = original(db, OWNER, scope, request)
    assert len(raw) == 1
    budget = len(raw[0]['quote'])
    assert len(sanitize_payload(raw)[0]['quote']) > budget
    calls = []

    def count_read(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(memory_access, 'query', count_read)
    for port, expected_calls in ((SqliteMemoryPort(db, OWNER, scope), 1),
                                 (SyntheticMemoryPort(OWNER, scope, data), 0)):
        calls.clear()
        stats = port.query_with_stats(request, max_chars=budget)
        assert len(calls) == expected_calls
        assert stats.matched == 1  # old matched=1 even with zero usable evidence
        assert stats.rows == ()
        assert 'password=x' not in repr(stats)
        calls.clear()
        assert port.query(request, max_chars=budget) == []
        assert len(calls) == expected_calls


def test_stats_regular_match_and_true_miss_parity(make_port, db):
    port = make_port()
    for query_request, expected in (({'project': 'alpha', 'keyword': 'blue'}, True),
                                    ({'keyword': 'absent marker'}, False)):
        raw = memory_access.query(db, OWNER, SCOPE, query_request)
        stats = port.query_with_stats(query_request)
        assert bool(raw) is expected
        assert stats.matched == len(raw)
        assert list(stats.rows) == sanitize_payload(raw) == port.query(query_request)
        assert 'unrelated_test_value' not in repr(stats)
        if stats.rows:
            stats.rows[0]['quote'] = 'tampered'
            assert all(row['quote'] != 'tampered' for row in stats.rows)
