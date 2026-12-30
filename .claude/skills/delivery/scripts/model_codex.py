"""Codex side of the model preflight. ``inspect(options)`` reports which model and effort a
Codex surface would request and where that choice comes from.

By default this only reads TOML under the Codex home and the project's ``.codex`` folders.
It starts no process and uses no network. With ``probe`` set to true and an absolute ``cli``
path it starts ``codex app-server`` over stdio and sends four methods only, which are
initialize, initialized, config/read and model/list. It never opens a thread, signs in or
starts a turn.

Results are configuration evidence. They never prove that a model ran. A setting that cannot
be resolved safely is returned as null with a warning code, never as a guess. File paths,
raw configuration, provider names chosen by the owner and process errors are never returned.
Standard library only, Python 3.11+, POSIX.

``visibility_limits`` lists informational codes for layers this result could not see. Files
alone do not show managed device settings, so a result without a completed probe names them.
An empty list means the client reported its own merged configuration. These codes stay out of
``warnings`` because they describe the method and not a problem that was found.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import time
import tomllib
from typing import NamedTuple

SURFACES = ('codex-review', 'codex-cli', 'codex-spawn', 'codex-fork', 'delivery-controller')
MODEL_ID = re.compile(r'(?!sk-)(?!.*//)[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}')
EFFORT = re.compile(r'[a-z][a-z0-9_-]{0,31}')
AGENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
USER_AGENT = re.compile(r'[^/\s]{1,64}/(\d{1,6}\.\d{1,6}\.\d{1,6}(?:-[0-9A-Za-z.]{1,32})?)(?:\s|$)')
BUILT_IN_PROVIDERS = ('openai', 'ollama', 'lmstudio', 'amazon-bedrock')
CATALOG_SOURCES = ('codex-app-server', 'claude-sdk', 'provided', 'bundled', 'cached')
KEYS = {'model': MODEL_ID, 'review_model': MODEL_ID, 'model_reasoning_effort': EFFORT}
# Codex ignores these in a project file, so a repository cannot redirect the owner's provider.
USER_ONLY_KEYS = ('model_provider', 'model_providers', 'profile', 'profiles')
# config/read origin types with a known meaning. Any other type is reported as app-server-config.
ORIGINS = {'user': 'user-config', 'project': 'project-config', 'system': 'system-config',
           'mdm': 'managed-config', 'legacyManagedConfigTomlFromFile': 'managed-config',
           'legacyManagedConfigTomlFromMdm': 'managed-config'}
# Checked for presence only.
SYSTEM_FILES = ('/etc/codex/config.toml', '/etc/codex/managed_config.toml')
SYSTEM_PATH = '/usr/bin:/bin:/usr/sbin:/sbin'
ADJUSTMENT_BASIS = 'codex-0.180.0-rule'
FILE_ONLY_LIMITS = ('managed-settings-unobserved',)
MAX_TOML_BYTES = 1 << 20
MAX_OUTPUT_BYTES = 8 << 20
MAX_PAGES = 20
PAGE_SIZE = 50
MAX_MODELS = 500
MAX_EFFORTS = 16
PROBE_SECONDS = 20.0
EXIT_SECONDS = 2.0


class Setting(NamedTuple):
    """A setting found at ``source``. A null value means it is set there but not resolvable."""
    value: str | None
    source: str


class ProbeError(Exception):
    """Carries a fixed warning code and nothing from the process."""


class Notes:
    """Ordered, unique warning codes."""

    def __init__(self):
        self.codes: dict[str, None] = {}

    def add(self, code: str) -> None:
        self.codes[code] = None


def _first(*settings: Setting | None) -> Setting | None:
    return next((item for item in settings if item is not None), None)


def _setting(raw, source: str, pattern: re.Pattern, notes: Notes, code: str) -> Setting | None:
    if raw is None:
        return None
    if isinstance(raw, str) and pattern.fullmatch(raw):
        return Setting(raw, source)
    notes.add(code)
    return Setting(None, source)


# --- configuration on disk ---------------------------------------------------------------

def _read_toml(path: Path) -> dict | None:
    """The parsed file, {} when it does not exist, None when it cannot be used."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except (OSError, ValueError):
        return None
    try:
        with os.fdopen(fd, 'rb') as handle:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            data = handle.read(MAX_TOML_BYTES + 1)
        return None if len(data) > MAX_TOML_BYTES else tomllib.loads(data.decode('utf-8'))
    except (OSError, ValueError, RecursionError):
        return None


def _table(value) -> dict:
    return value if isinstance(value, dict) else {}


def _absolute(value) -> Path | None:
    if not isinstance(value, (str, os.PathLike)) or '\0' in os.fspath(value):
        return None
    return Path(value) if os.path.isabs(value) else None


def _config_dir(options: dict, notes: Notes) -> tuple[Path | None, str]:
    if options.get('config_dir') is not None:
        raw, origin = options['config_dir'], 'option'
    elif os.environ.get('CODEX_HOME'):
        raw, origin = os.environ['CODEX_HOME'], 'environment'
    else:
        home = _absolute(options.get('home') or os.path.expanduser('~'))
        raw, origin = home and home / '.codex', 'default'
    path = _absolute(raw)
    if path is None:
        notes.add('config-dir-invalid')
    return path, origin


def _project_dirs(cwd: Path, user: dict, config_dir: Path) -> list[tuple[Path, str]]:
    """Each ``.codex`` folder from cwd up to the project root with its trust, closest first."""
    markers = user.get('project_root_markers', ['.git'])
    markers = [item for item in markers if isinstance(item, str) and item] if isinstance(markers, list) else []
    cwd = Path(os.path.realpath(cwd))
    chain = [cwd, *cwd.parents]
    root = next((item for item in chain if any(os.path.lexists(item / name) for name in markers)), cwd)
    projects = {}
    for name, entry in _table(user.get('projects')).items():
        if os.path.isabs(name) and '\0' not in name:
            projects[os.path.realpath(name)] = _table(entry).get('trust_level')
    found = []
    for folder in chain[:chain.index(root) + 1]:
        candidate = folder / '.codex'
        if not os.path.isdir(candidate) or os.path.realpath(candidate) == os.path.realpath(config_dir):
            continue
        level = projects.get(str(folder)) or projects.get(str(root))
        found.append((candidate, level if level in ('trusted', 'untrusted') else 'unknown'))
    return found


def _layered(key: str, layers: list, user: dict | None, notes: Notes) -> Setting | None:
    """The closest usable value. A project value of unknown trust that would change the result
    leaves the setting unresolved, because Codex applies it only once the project is trusted."""
    if user is None:
        below = Setting(None, 'user-config')
    else:
        below = _setting(user.get(key), 'user-config', KEYS[key], notes, 'config-value-invalid')
    for data, trust in reversed(layers):
        if data is None:
            below = Setting(None, 'project-config')
            continue
        value = _setting(data.get(key), 'project-config', KEYS[key], notes, 'config-value-invalid')
        if value is None:
            continue
        if trust == 'trusted':
            below = value
        elif below is None or value.value is None or value.value != below.value:
            notes.add('project-config-trust-unknown')
            below = Setting(None, 'project-trust-unknown')
    return below


def _project_layers(projects: list, notes: Notes) -> list:
    layers = []
    for folder, trust in projects:
        data = _read_toml(folder / 'config.toml')
        if data is None:
            notes.add('project-config-unreadable')
        elif any(key in data for key in USER_ONLY_KEYS):
            notes.add('project-provider-settings-ignored')
        if trust != 'untrusted':
            layers.append((data, trust))
        elif data is None or any(key in data for key in KEYS):
            notes.add('project-config-untrusted-ignored')
    return layers


def _profile(user: dict | None, notes: Notes) -> tuple[dict, bool]:
    """The profile named by the user file and whether the selection is resolved. Profile
    support differs between Codex versions, so its use is always reported."""
    name = _table(user).get('profile')
    if name is None:
        return {}, True
    notes.add('config-profile-version-dependent')
    profile = _table(user.get('profiles')).get(name) if isinstance(name, str) else None
    if not isinstance(profile, dict):
        notes.add('config-profile-not-found')
        return {}, False
    return profile, True


def _configured(user: dict | None, projects: list, probed: dict | None, notes: Notes) -> dict:
    """Configured settings by key, plus ``provider``. A probed effective configuration
    replaces the file layers, while the profile still ranks above both."""
    profile, is_resolved = _profile(user, notes)
    if probed is not None:
        base = {key: probed[key] for key in KEYS}
        if probed['profile'] != _table(user).get('profile'):
            notes.add('config-profile-mismatch')
            is_resolved = False
    else:
        layers = _project_layers(projects, notes)
        base = {key: _layered(key, layers, user, notes) for key in KEYS}
    settings = {}
    for key, pattern in KEYS.items():
        value = _setting(profile.get(key), 'profile-config', pattern, notes, 'config-value-invalid')
        if key == 'review_model' and value is not None:
            notes.add('profile-review-model-unverified')
            value = Setting(None, 'profile-config')
        settings[key] = _first(value, base[key]) if is_resolved else Setting(None, 'profile-config')
    settings['provider'] = _provider(user, profile, probed, notes)
    return settings


def _provider(user: dict | None, profile: dict, probed: dict | None, notes: Notes) -> str | None:
    if user is None and probed is None:
        return None
    raw = profile.get('model_provider')
    if raw is None:
        raw = probed['model_provider'] if probed is not None else user.get('model_provider')
    if raw is None:
        return 'openai'
    if isinstance(raw, str) and raw in BUILT_IN_PROVIDERS:
        return raw
    notes.add('custom-provider')
    return 'custom'


def _agent(options: dict, user: dict | None, config_dir: Path | None, projects: list,
           notes: Notes) -> tuple[Setting | None, Setting | None, bool]:
    """Model and effort fixed by the agent definition, and whether that definition is known."""
    model = _setting(options.get('agent_model'), 'agent-option', MODEL_ID, notes, 'agent-model-invalid')
    effort = _setting(options.get('agent_effort'), 'agent-option', EFFORT, notes, 'agent-effort-invalid')
    slug = options.get('agent')
    if slug is None or (model and effort):
        return model, effort, True
    if not isinstance(slug, str) or not AGENT.fullmatch(slug):
        notes.add('agent-invalid')
        return model, effort, False
    if user is None or config_dir is None or 'config_file' in _table(_table(user.get('agents')).get(slug)):
        notes.add('agent-definition-unresolved')
        return model, effort, False
    folders = [item for item in projects if item[1] != 'untrusted'] + [(config_dir, 'trusted')]
    for folder, trust in folders:
        data = _read_toml(folder / 'agents' / f'{slug}.toml')
        if data == {}:
            continue
        if data is None or trust != 'trusted' or data.get('name', slug) != slug:
            notes.add('agent-definition-unresolved')
            return model, effort, False
        return (_first(model, _setting(data.get('model'), 'agent-definition', MODEL_ID, notes,
                                       'agent-model-invalid')),
                _first(effort, _setting(data.get('model_reasoning_effort'), 'agent-definition', EFFORT,
                                        notes, 'agent-effort-invalid')), True)
    notes.add('agent-definition-not-found')
    return model, effort, False


# --- model catalog -----------------------------------------------------------------------

def _optional(value, pattern: re.Pattern) -> str | None:
    if value is not None and not (isinstance(value, str) and pattern.fullmatch(value)):
        raise ValueError('catalog field')
    return value


def _entry(hidden, efforts, upgrade, default_effort) -> dict:
    if hidden is not None and not isinstance(hidden, bool):
        raise ValueError('catalog hidden')
    if efforts is not None:
        if not isinstance(efforts, list) or len(efforts) > MAX_EFFORTS or None in efforts:
            raise ValueError('catalog efforts')
        efforts = [_optional(item, EFFORT) for item in efforts]
        if len(set(efforts)) != len(efforts):
            raise ValueError('catalog efforts')
    return {'hidden': hidden, 'efforts': efforts, 'upgrade': _optional(upgrade, MODEL_ID),
            'default_effort': _optional(default_effort, EFFORT)}


def _provided_catalog(raw, notes: Notes) -> dict | None:
    if raw is None:
        return None
    try:
        rows = raw['models']
        if len(rows) > MAX_MODELS or not all(isinstance(name, str) and MODEL_ID.fullmatch(name) for name in rows):
            raise ValueError('catalog models')
        models = {name: _entry(row.get('hidden'), row.get('efforts'), row.get('upgrade'),
                               row.get('default_effort')) for name, row in rows.items()}
        source = raw.get('source')
        return {'source': source if source in CATALOG_SOURCES else 'unknown',
                'default': _optional(raw.get('default'), MODEL_ID), 'models': models}
    except (AttributeError, KeyError, TypeError, ValueError):
        notes.add('provided-catalog-invalid')
        return None


def _listed_model(row) -> tuple[str, dict, bool]:
    """One model/list row, keyed by the name a request uses."""
    if not isinstance(row, dict) or not isinstance(row.get('model'), str) or row.get('id') != row['model']:
        raise ValueError('catalog identity')
    name = _optional(row['model'], MODEL_ID)
    efforts = row.get('supportedReasoningEfforts')
    if efforts is not None:
        efforts = [item['reasoningEffort'] for item in efforts]
    is_default = row.get('isDefault', False)
    if not isinstance(is_default, bool):
        raise ValueError('catalog default')
    return name, _entry(row.get('hidden'), efforts, row.get('upgrade'),
                        row.get('defaultReasoningEffort')), is_default


# --- opt-in app-server probe -------------------------------------------------------------

def _unique(pairs: list) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('duplicate key')
    return data


class _AppServer:
    """One bounded app-server process in its own process group."""

    def __init__(self, cli: Path, config_dir: Path, cwd: Path, home: Path):
        env = {'HOME': str(home), 'CODEX_HOME': str(config_dir), 'LANG': 'C.UTF-8',
               'PATH': f'{cli.parent}:{SYSTEM_PATH}'}
        if os.environ.get('TMPDIR'):
            env['TMPDIR'] = os.environ['TMPDIR']
        self.deadline = time.monotonic() + PROBE_SECONDS
        self.buffer = b''
        self.received = 0
        self.last_id = 0
        try:
            self.process = subprocess.Popen(
                [str(cli), 'app-server', '--listen', 'stdio://'], cwd=cwd, env=env, bufsize=0,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True)
        except (OSError, ValueError) as err:
            raise ProbeError('probe-start-failed') from err

    def _chunk(self, deadline: float) -> bytes:
        """The next output, b'' at end of output."""
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([self.process.stdout], [], [], remaining)[0]:
            raise ProbeError('probe-timeout')
        return os.read(self.process.stdout.fileno(), 65536)

    def _message(self) -> dict:
        while b'\n' not in self.buffer:
            chunk = self._chunk(self.deadline)
            if not chunk:
                raise ProbeError('probe-exited')
            self.received += len(chunk)
            if self.received > MAX_OUTPUT_BYTES:
                raise ProbeError('probe-output-limit')
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        try:
            message = json.loads(line, object_pairs_hook=_unique)
        except (ValueError, RecursionError) as err:
            raise ProbeError('probe-protocol-error') from err
        if not isinstance(message, dict):
            raise ProbeError('probe-protocol-error')
        return message

    def send(self, method: str, params: dict, request_id: int | None = None) -> None:
        message = {'method': method, 'params': params}
        if request_id is not None:
            message['id'] = request_id
        try:
            self.process.stdin.write(json.dumps(message).encode() + b'\n')
        except OSError as err:
            raise ProbeError('probe-exited') from err

    def call(self, method: str, params: dict) -> dict:
        self.last_id += 1
        self.send(method, params, self.last_id)
        while True:
            message = self._message()
            if 'id' not in message:
                continue  # a notification
            if type(message['id']) is not int or message['id'] != self.last_id or 'method' in message:
                raise ProbeError('probe-protocol-error')
            if 'error' in message:
                raise ProbeError('probe-request-rejected')
            if not isinstance(message.get('result'), dict):
                raise ProbeError('probe-protocol-error')
            return message['result']

    def _reaches_end(self) -> bool:
        deadline = time.monotonic() + EXIT_SECONDS
        try:
            while self._chunk(deadline):
                pass
        except ProbeError:
            return False
        return True

    def _signal(self, number: int) -> None:
        try:
            os.killpg(self.process.pid, number)
        except (ProcessLookupError, PermissionError):
            pass  # the group is already gone (macOS reports EPERM for an exited leader)

    def close(self) -> None:
        """Stop the whole group. The leader is reaped last, so its group id cannot be reused."""
        try:
            self.process.stdin.close()
            if not self._reaches_end():
                self._signal(signal.SIGTERM)
                self._reaches_end()
        finally:
            self._signal(signal.SIGKILL)
            self.process.wait()
            self.process.stdout.close()


def _probed_config(result: dict, notes: Notes) -> dict:
    config = result.get('config')
    if not isinstance(config, dict):
        raise ProbeError('probe-protocol-error')
    settings = {'profile': config.get('profile'), 'model_provider': config.get('model_provider')}
    for key, pattern in KEYS.items():
        origin = _table(_table(_table(result.get('origins')).get(key)).get('name')).get('type')
        source = ORIGINS.get(origin, 'app-server-config') if isinstance(origin, str) else 'app-server-config'
        settings[key] = _setting(config.get(key), source, pattern, notes, 'config-value-invalid')
    return settings


def _probed_catalog(server: _AppServer) -> dict:
    """Every page of the catalog, or an error. A partial catalog is never returned."""
    models, defaults, cursors, cursor = {}, [], set(), None
    for _ in range(MAX_PAGES):
        page = server.call('model/list', {'includeHidden': True, 'cursor': cursor, 'limit': PAGE_SIZE})
        try:
            for row in page['data']:
                name, entry, is_default = _listed_model(row)
                if name in models or len(models) >= MAX_MODELS:
                    raise ValueError('catalog rows')
                models[name] = entry
                if is_default:
                    defaults.append(name)
        except (KeyError, TypeError, ValueError) as err:
            raise ProbeError('probe-catalog-invalid') from err
        cursor = page.get('nextCursor')
        if cursor is None:
            if not models or len(defaults) > 1:
                raise ProbeError('probe-catalog-invalid')
            return {'source': 'codex-app-server', 'default': defaults[0] if defaults else None, 'models': models}
        if not isinstance(cursor, str) or cursor in cursors:
            raise ProbeError('probe-catalog-invalid')
        cursors.add(cursor)
    raise ProbeError('probe-catalog-incomplete')


def _probe(options: dict, config_dir: Path | None, cwd: Path | None,
           notes: Notes) -> tuple[dict | None, dict | None, str | None]:
    """Effective settings, catalog and client version, or three nulls with a warning."""
    if options.get('probe') is not True:
        return None, None, None
    cli = _absolute(options.get('cli'))
    home = _absolute(options.get('home') or os.path.expanduser('~'))
    if cli is None or not os.path.isfile(cli) or not os.access(cli, os.X_OK):
        notes.add('probe-cli-invalid')
        return None, None, None
    if config_dir is None or cwd is None or home is None:
        notes.add('probe-path-invalid')
        return None, None, None
    try:
        server = _AppServer(cli, config_dir, cwd, home)
        try:
            hello = server.call('initialize', {
                'clientInfo': {'name': 'sdlc_model_check', 'version': '1.0.0'},
                'capabilities': {'experimentalApi': False}})
            server.send('initialized', {})
            config = _probed_config(server.call('config/read', {'includeLayers': False, 'cwd': str(cwd)}), notes)
            catalog = _probed_catalog(server)
        finally:
            server.close()
    except ProbeError as err:
        notes.add(str(err))
        return None, None, None
    agent = hello.get('userAgent')
    version = USER_AGENT.match(agent) if isinstance(agent, str) else None
    if version is None:
        notes.add('client-version-unknown')
    return config, catalog, version and version[1]


# --- resolution --------------------------------------------------------------------------

def _main(flags: dict, configured: dict, catalog: dict | None, notes: Notes) -> tuple[Setting, Setting]:
    """Model and effort of an ordinary session or exec."""
    model = _first(flags['model'], flags['session_model'], configured['model'])
    if model is None and catalog and catalog['default'] and configured['provider'] == 'openai':
        notes.add('default-model-inferred')
        model = Setting(catalog['default'], 'catalog-default')
    return model or Setting(None, 'client-default'), _session_effort(flags, configured, notes)


def _session_effort(flags: dict, configured: dict, notes: Notes) -> Setting:
    """A live session that moved to another model may also have changed its effort."""
    session, base = flags['session_model'], configured['model']
    if flags['effort'] is None and flags['model'] is None and session is not None \
            and (base is None or base.value != session.value):
        notes.add('session-effort-unknown')
        return Setting(None, 'parent-session-unknown')
    return _first(flags['effort'], configured['model_reasoning_effort']) or Setting(None, 'model-default')


def _inherited(flags: dict, configured: dict, notes: Notes) -> tuple[Setting, Setting]:
    """What a child takes from its parent. Configuration alone does not identify the parent."""
    if flags['session_model'] is None:
        notes.add('parent-session-unknown')
        unknown = Setting(None, 'parent-session-unknown')
        return unknown, unknown
    return flags['session_model'], _session_effort(dict(flags, model=None, effort=None), configured, notes)


def _spawned(flags: dict, configured: dict, agent: tuple, notes: Notes) -> tuple[Setting, Setting, str]:
    """An agent definition that names a model or effort wins over the spawn request."""
    agent_model, agent_effort, is_known = agent
    control = 'role-default' if agent_model else 'per-invocation' if is_known else 'unknown'
    if agent_model and flags['model'] and agent_model.value != flags['model'].value:
        notes.add('agent-model-overrides-request')
    if agent_effort and flags['effort'] and agent_effort.value != flags['effort'].value:
        notes.add('agent-effort-overrides-request')
    model, effort = _first(agent_model, flags['model']), _first(agent_effort, flags['effort'])
    if effort is None and flags['model']:
        effort = Setting(None, 'unknown' if agent_model else 'model-default')
    if model is None or effort is None:
        parent_model, parent_effort = _inherited(flags, configured, notes)
        model, effort = model or parent_model, effort or parent_effort
    return model, effort, control


def _reviewed(flags: dict, configured: dict, main: Setting, notes: Notes) -> Setting:
    """Native review uses its own pin first. The main model is only the fallback."""
    review = _first(flags['review_model'], configured['review_model'])
    if review is None:
        return main
    if flags['model'] and review.value != flags['model'].value:
        notes.add('review-model-overrides-main-model')
    return review


def _adjusted_effort(main: Setting, review: Setting, effort: Setting, catalog: dict | None) -> str | None:
    """The level Codex is expected to substitute when a different review model does not support
    the inherited one. Null when nothing changes or the metadata cannot tell."""
    if not (main.value and review.value and effort.value) or main.value == review.value:
        return None
    if not catalog or catalog['source'] == 'unknown':
        return None
    entry = catalog['models'].get(review.value)
    if entry is None or entry['efforts'] is None or effort.value in entry['efforts']:
        return None
    efforts = entry['efforts']
    return efforts[(len(efforts) - 1) // 2] if efforts else entry['default_effort']


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _flags(options: dict, surface: str, notes: Notes) -> dict:
    flags = {name: _setting(options.get(name), source, pattern, notes, code) for name, source, pattern, code in (
        ('model', 'explicit', MODEL_ID, 'model-invalid'),
        ('session_model', 'parent-session', MODEL_ID, 'session-model-invalid'),
        ('review_model', 'explicit-review', MODEL_ID, 'review-model-invalid'),
        ('effort', 'explicit', EFFORT, 'effort-invalid'))}
    if surface == 'delivery-controller':
        flags['session_model'] = None  # the controller always starts a fresh exec
    return flags


def _unsupported(code: str) -> dict:
    return {'model': None, 'model_source': 'unknown', 'effort': None, 'effort_source': 'unknown',
            'catalog': None, 'client_version': None, 'warnings': [code], 'fallback': [],
            'config_digest': _digest(code), 'control': 'unknown'}


def inspect(options: dict) -> dict:
    """The requested model and effort for one Codex surface, as a JSON-safe dict."""
    surface = options.get('surface')
    if options.get('provider') not in (None, 'codex'):
        return _unsupported('provider-unsupported')
    if surface not in SURFACES:
        return _unsupported('surface-unsupported')
    notes = Notes()
    flags = _flags(options, surface, notes)
    config_dir, config_origin = _config_dir(options, notes)
    cwd = _absolute(options.get('cwd') or os.getcwd())
    if cwd is None:
        notes.add('cwd-invalid')
    if any(os.path.lexists(path) for path in SYSTEM_FILES):
        notes.add('system-config-not-read')
    # Without a working directory the project files are unknown, so no configured value is certain.
    user = _read_toml(config_dir / 'config.toml') if config_dir and cwd else None
    if config_dir and cwd and user is None:
        notes.add('user-config-unreadable')
    projects = _project_dirs(cwd, user or {}, config_dir) if cwd and config_dir else []
    probed, catalog, client_version = _probe(options, config_dir, cwd, notes)
    if catalog is None:
        catalog = _provided_catalog(options.get('catalog'), notes)
    if 'model_catalog_json' in (user or {}):
        notes.add('custom-model-catalog-configured')
    configured = _configured(user, projects, probed, notes)

    agent = (None, None, True)
    adjusted = None
    if surface == 'codex-fork':
        control = 'inherit-only'
        if flags['model'] or flags['effort'] or options.get('agent') is not None:
            notes.add('fork-ignores-request')
        model, effort = _inherited(flags, configured, notes)
    elif surface == 'codex-spawn':
        agent = _agent(options, user, config_dir, projects, notes)
        model, effort, control = _spawned(flags, configured, agent, notes)
    else:
        control = 'per-invocation'
        model, effort = _main(flags, configured, catalog, notes)
        if surface == 'codex-review':
            main, model = model, _reviewed(flags, configured, model, notes)
            adjusted = _adjusted_effort(main, model, effort, catalog)
        elif options.get('role') == 'review' and (flags['review_model'] or configured['review_model']):
            notes.add('review-model-not-used-by-exec')

    values = {key: configured[key] and configured[key].value for key in KEYS}
    result = {
        'model': model.value, 'model_source': model.source,
        'effort': effort.value, 'effort_source': effort.source,
        'catalog': catalog, 'client_version': client_version, 'fallback': [], 'control': control,
        'config_origin': config_origin, 'configured_model': values['model'],
        'review_model': (_first(flags['review_model'], configured['review_model']) or Setting(None, '')).value,
        'provider_id': configured['provider'],
        'visibility_limits': list(FILE_ONLY_LIMITS) if probed is None else [],
        'config_digest': _digest({
            'surface': surface, 'role': str(options.get('role')), 'config_dir': str(config_dir), 'cwd': str(cwd),
            'flags': flags, 'configured': values, 'provider': configured['provider'],
            'agent': [str(options.get('agent')), agent]}),
    }
    if agent[0]:
        result['agent_model'] = agent[0].value
    if adjusted:
        notes.add('effort-adjustment-inferred')
        result.update(adjusted_effort=adjusted, adjusted_effort_basis=ADJUSTMENT_BASIS)
    result['warnings'] = list(notes.codes)
    return result
