"""Best-effort, read-only view of the model and effort a Claude Code invocation would request.

`inspect(options)` reads the user, project and local settings files, the agent definitions of
the selected profile and project, and a fixed set of environment variables. It never sends a
model turn, opens a network connection, writes a file or reads credentials. The only program it
can start is an explicitly supplied absolute CLI path with `--version`, in a disposable home,
when `probe` is True.

The result is configuration metadata, not proof of the model that ran. Layers that cannot be
seen from files (managed settings, launch flags, `/model`, plugins, account access) are named
in `warnings`. Raw values are returned only after they pass a strict check, and account-bearing
identifiers such as ARNs are withheld. Standard library only, Python 3.11+.

When `adjusted_effort` is a level other than `effort`, `adjusted_effort_basis` says why.
`settings-cap` is a visible maxEffortLevel and does not depend on the catalog. `catalog` is
inferred from the supplied catalog, so it is only as current as that catalog.
`settings-cap-and-catalog` means the cap applied first and the catalog lowered the level again.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tempfile

CLI_SURFACES = ('claude-cli', 'delivery-controller')
AGENT_SURFACE = 'claude-agent'
ROLES = ('review', 'implement', 'coordinate', 'verify')
FAMILIES = ('fable', 'haiku', 'opus', 'sonnet')
# Aliases whose target depends on the account or the permission mode, so they have no pin.
FLOATING_ALIASES = ('best', 'default', 'opusplan')
FIXED_BUILTINS = ('Explore', 'Plan')  # CLAUDE_CODE_SUBAGENT_MODEL alone does not change these
BUILTINS = (*FIXED_BUILTINS, 'general-purpose')
EFFORT_ORDER = ('low', 'medium', 'high', 'xhigh', 'max')
CATALOG_SOURCES = ('claude-sdk', 'provided', 'bundled', 'cached', 'unknown')
CLOUD_FLAGS = {'CLAUDE_CODE_USE_BEDROCK': 'bedrock', 'CLAUDE_CODE_USE_VERTEX': 'vertex',
               'CLAUDE_CODE_USE_FOUNDRY': 'foundry'}
ENDPOINT = 'ANTHROPIC_BASE_URL'  # presence only, the value is never used
SUBAGENT_MODEL = 'CLAUDE_CODE_SUBAGENT_MODEL'
SUBAGENT_EFFORT = 'CLAUDE_CODE_SUBAGENT_EFFORT'
EFFORT_LEVEL = 'CLAUDE_CODE_EFFORT_LEVEL'
NO_ACCESS_FALLBACK = 'CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK'
SUBAGENT_FORCE = 'CLAUDE_CODE_SUBAGENT_MODEL_FORCE'
VALUE_ENV = ('ANTHROPIC_MODEL', SUBAGENT_MODEL, SUBAGENT_FORCE, SUBAGENT_EFFORT, EFFORT_LEVEL,
             NO_ACCESS_FALLBACK,
             *(f'ANTHROPIC_DEFAULT_{family.upper()}_MODEL' for family in FAMILIES))
SETTING_KEYS = ('model', 'effortLevel', 'availableModels', 'fallbackModel', 'modelOverrides',
                'agent', 'maxEffortLevel', 'modelSettings')
SETTING_EFFORTS = ('low', 'medium', 'high', 'xhigh')  # the effortLevel key accepts no other level
MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}(\[1m\])?')
PRIVATE_ID = re.compile(r'arn:|sk-|.*(\d{12}|://|@[^@]*\.)', re.IGNORECASE)
TOKEN = re.compile(r'[a-z][a-z0-9_-]{0,31}')
AGENT_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}')
FIELD = re.compile(r'([A-Za-z][A-Za-z0-9_-]*):(?:\s+(.*))?')
VERSION = re.compile(r'(\d{1,5}\.\d{1,5}\.\d{1,5}) \(Claude Code\)')
CALL_EFFORT_VERSION = (2, 1, 292)  # first client with a per-call effort parameter
FORCE_VERSION = (2, 1, 257)  # first client with the subagent force flag
MAX_FALLBACKS = 3
MAX_FILE_BYTES = 1 << 20
MAX_AGENT_FILES = 512
MAX_CATALOG_ROWS = 256
PROBE_TIMEOUT = 10
UNOBSERVED = ('managed-settings-unobserved', 'launch-flags-unobserved',
              'account-access-unobserved', 'automatic-fallback-possible')


class _Notes(dict):
    """Ordered set of fixed warning codes."""

    def add(self, code: str) -> None:
        self[code] = None


# ---- values and files ---------------------------------------------------------------

def _model(value, notes: _Notes, code: str = 'model-value-withheld') -> str | None:
    if isinstance(value, str) and MODEL_ID.fullmatch(value) and not PRIVATE_ID.match(value):
        return value
    notes.add(code)
    return None


def _effort(value, notes: _Notes) -> str | None:
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        notes.add('effort-invalid')
        return None
    if value == 'auto':
        notes.add('effort-auto')
        return None
    if value not in EFFORT_ORDER:
        notes.add('effort-unrecognized')
    return value


def _enabled(value) -> bool:
    return isinstance(value, str) and value.strip().lower() in ('1', 'true', 'yes', 'on')


def _directory(value) -> Path | None:
    if isinstance(value, str) and os.path.isabs(value) and value.isprintable():
        return Path(os.path.normpath(value))
    return None


def _current_directory() -> str | None:
    try:
        return os.getcwd()
    except FileNotFoundError:
        return None  # reported by the caller as cwd-invalid


def _read_text(path: Path) -> str | None:
    """Text of a bounded regular file, or None when it is absent. Raises OSError or ValueError."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except (FileNotFoundError, NotADirectoryError):
        return None
    with open(descriptor, 'rb') as handle:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError('not a regular file')
        raw = handle.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError('file too large')
    return raw.decode('utf-8-sig')


def _refuse_constant(name: str):
    raise ValueError(f'non-finite number {name}')


def _read_settings(path: Path) -> dict | None:
    text = _read_text(path)
    if text is None:
        return None
    data = json.loads(text, parse_constant=_refuse_constant)
    if not isinstance(data, dict):
        raise ValueError('settings must be an object')
    return data


def _project_dirs(cwd: Path) -> list[Path]:
    """cwd and its parents up to the repository root, or cwd alone outside a repository."""
    chain = [cwd, *cwd.parents]
    for index, directory in enumerate(chain):
        if os.path.exists(directory / '.git'):
            return chain[:index + 1]
    return [cwd]


# ---- configuration layers -----------------------------------------------------------

def _settings_layers(config: Path | None, dirs: list[Path], notes: _Notes) -> list:
    """(scope, data) in precedence order, highest first."""
    paths = []
    if dirs:
        paths += [('local', dirs[0] / '.claude/settings.local.json'),
                  ('project', dirs[0] / '.claude/settings.json')]
    if config is not None:
        paths.append(('user', config / 'settings.json'))
    layers = []
    for scope, path in paths:
        try:
            data = _read_settings(path)
        except (OSError, ValueError, RecursionError):
            notes.add(f'settings-{scope}-unreadable')
            continue
        if data is not None:
            layers.append((scope, data))
    if any(scope != 'user' for scope, _ in layers):
        notes.add('workspace-trust-unobserved')
    if any(os.path.exists(parent / '.claude' / name) for parent in dirs[1:]
           for name in ('settings.json', 'settings.local.json')):
        notes.add('ancestor-settings-not-applied')
    return layers


def _is_relevant(key: str) -> bool:
    return key in VALUE_ENV or key in CLOUD_FLAGS or key == ENDPOINT


def _environment(layers: list, notes: _Notes) -> dict:
    """Relevant variables as {key: (value, source)}. A settings `env` entry replaces the
    process value, and a disagreement between any two layers is reported. A blank entry that
    hides a lower value gives a None value, because its effect in a live client was not
    observed. A blank that hides nothing counts as absent."""
    sources = [(f'settings-env-{scope}', data.get('env')) for scope, data in layers]
    merged: dict = {}
    blank_sources: dict = {}
    for source, values in [*sources, ('environment', dict(os.environ))]:
        if values is None:
            continue
        if not isinstance(values, dict):
            notes.add('settings-env-invalid')
            continue
        for key, value in values.items():
            if not _is_relevant(key):
                continue
            if not isinstance(value, str):
                notes.add('settings-env-invalid')
                continue
            if not value.strip():
                blank_sources.setdefault(key, source)
            elif key in merged:
                if merged[key][0] != value:
                    notes.add('environment-conflict')
            elif key in blank_sources:
                merged[key] = (None, blank_sources[key])
                notes.add('environment-conflict')
                notes.add('environment-blank-override')
            else:
                merged[key] = (value, source)
    return merged


def _is_hidden(env: dict, key: str) -> bool:
    """Whether a blank entry hides a lower value of this variable."""
    return key in env and env[key][0] is None


def _setting(layers: list, key: str) -> tuple:
    for scope, data in layers:
        if data.get(key) is not None:
            return data[key], f'settings-{scope}'
    return None, None


def _profile(options: dict, home: Path | None, notes: _Notes) -> tuple[Path | None, str]:
    """(configuration directory, how it was chosen). A bad choice never falls back."""
    active = os.environ.get('CLAUDE_CONFIG_DIR') or (str(home / '.claude') if home else None)
    explicit = options.get('config_dir')
    if explicit is not None:
        value, kind = explicit, 'explicit'
    else:
        value, kind = active, 'environment' if os.environ.get('CLAUDE_CONFIG_DIR') else 'default'
    directory = _directory(value)
    if directory is None:
        notes.add('config-dir-invalid')
    elif not os.path.isdir(directory):
        notes.add('config-dir-missing')
    if kind == 'explicit' and directory != _directory(active) \
            and any(_is_relevant(key) for key in os.environ):
        notes.add('process-environment-from-active-profile')
    return directory, kind


# ---- agent definitions --------------------------------------------------------------

def _frontmatter(text: str) -> dict:
    """Top-level scalar fields of a definition. A repeated key makes the header invalid."""
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != '---':
        return {}
    fields: dict = {}
    for line in lines[1:]:
        if line.rstrip() == '---':
            return fields
        match = FIELD.fullmatch(line.rstrip())
        if match is None:
            continue
        key, value = match[1], (match[2] or '').strip()
        if key in fields:
            raise ValueError('repeated field')
        quoted = re.fullmatch(r'''(["'])(.*?)\1\s*(?:#.*)?''', value)
        fields[key] = quoted[2] if quoted else re.split(r'(?:^|\s)#', value)[0].strip()
    raise ValueError('unterminated header')


def _definitions(root: Path, name: str, notes: _Notes) -> list[dict]:
    found, seen = [], 0
    for directory, folders, files in os.walk(root):
        folders.sort()
        for filename in sorted(files):
            if not filename.endswith('.md'):
                continue
            seen += 1
            if seen > MAX_AGENT_FILES:
                notes.add('agent-definitions-truncated')
                return found
            try:
                fields = _frontmatter(_read_text(Path(directory, filename)) or '')
            except (OSError, ValueError):
                notes.add('agent-definition-unreadable')
                continue
            if fields.get('name') == name:
                found.append({key: fields.get(key) or None for key in ('model', 'effort')})
    return found


def _definition(name: str, config: Path | None, dirs: list[Path], notes: _Notes) -> dict | None:
    """The nearest project definition, then the user one. None when no file declares `name`."""
    notes.add('agent-flag-and-plugin-layers-unobserved')
    roots = [('project', directory / '.claude/agents') for directory in dirs]
    if config is not None:
        roots.append(('user', config / 'agents'))
    for scope, root in roots:
        found = _definitions(root, name, notes)
        if found:
            if len(found) > 1:
                notes.add('agent-definition-ambiguous')
            return {**found[0], 'scope': scope, 'ambiguous': len(found) > 1}
    return None


# ---- catalog ------------------------------------------------------------------------

def _efforts(value) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > 16 \
            or not all(isinstance(item, str) and TOKEN.fullmatch(item) for item in value):
        raise ValueError('invalid effort list')
    return list(dict.fromkeys(value))


def _catalog_entry(row, name) -> tuple[str, dict]:
    """(model, normalized fields) from an SDK `supportedModels` row or a normalized entry."""
    if not isinstance(row, dict) or _model(name, _Notes()) is None:
        raise ValueError('invalid catalog row')
    efforts = _efforts(row.get('supportedEffortLevels', row.get('efforts')))
    if efforts is None and row.get('supportsEffort') is False:
        efforts = []
    hidden, upgrade, default = row.get('hidden'), row.get('upgrade'), row.get('default_effort')
    if hidden is not None and not isinstance(hidden, bool):
        raise ValueError('invalid hidden flag')
    if upgrade is not None and _model(upgrade, _Notes()) is None:
        raise ValueError('invalid upgrade')
    if default is not None:
        _efforts([default])
    return name, {'hidden': hidden, 'efforts': efforts, 'upgrade': upgrade,
                  'default_effort': default}


def normalize_catalog(raw, notes: _Notes) -> dict | None:
    """Normalize supplied Agent SDK metadata. No SDK is imported and nothing is fetched."""
    if raw is None:
        notes.add('catalog-missing')
        return None
    if isinstance(raw, list):
        raw = {'source': 'provided', 'data': raw}
    source = raw.get('source') if isinstance(raw, dict) else None
    if not isinstance(source, str) or source not in CATALOG_SOURCES:
        notes.add('catalog-invalid')
        return None
    data, normalized = raw.get('data'), raw.get('models')
    if isinstance(data, list):
        rows = [(row, row.get('value') if isinstance(row, dict) else None) for row in data]
    elif isinstance(normalized, dict):
        rows = [(row, name) for name, row in normalized.items()]
    else:
        rows = []
    models: dict = {}
    for row, name in rows[:MAX_CATALOG_ROWS]:
        try:
            name, entry = _catalog_entry(row, name)
        except ValueError:
            notes.add('catalog-rows-skipped')
            continue
        if name in models:
            models = {}
            break
        models[name] = entry
    if not models or len(rows) > MAX_CATALOG_ROWS:
        notes.add('catalog-invalid')
        return None
    default = raw.get('default')
    if not isinstance(default, str) or default not in models:
        default = 'default' if 'default' in models else None
    return {'source': source, 'default': default, 'models': models}


# ---- version probe ------------------------------------------------------------------

def _run_version(cli: str) -> str | None:
    with tempfile.TemporaryDirectory(prefix='sdlc-claude-version-') as holder:
        output = Path(holder, 'output')
        environment = {
            'HOME': holder, 'CLAUDE_CONFIG_DIR': holder, 'TMPDIR': holder,
            'PATH': os.pathsep.join((os.path.dirname(cli), '/usr/bin', '/bin')),
            'DISABLE_AUTOUPDATER': '1', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1'}
        with open(output, 'wb') as handle:
            process = subprocess.Popen(
                [cli, '--version'], cwd=holder, env=environment, stdin=subprocess.DEVNULL,
                stdout=handle, stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                status = process.wait(timeout=PROBE_TIMEOUT)
            except subprocess.TimeoutExpired:
                status = None
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass  # the group has already exited
                process.wait()
        with open(output, 'rb') as handle:
            text = handle.read(256).decode('utf-8', 'replace').strip()
    match = VERSION.fullmatch(text)
    return match[1] if status == 0 and match else None


def _client_version(options: dict, notes: _Notes) -> str | None:
    version = None
    if options.get('probe') is True:
        cli = options.get('cli')
        if _directory(cli) is None:
            notes.add('probe-needs-absolute-cli')
        else:
            try:
                version = _run_version(cli)
            except OSError:
                version = None
            if version is None:
                notes.add('probe-failed')
    if version is None:
        notes.add('client-version-unknown')
    return version


def _supports(version: str | None, minimum: tuple, feature: str, notes: _Notes) -> bool:
    """Whether the client has a feature. An unknown version is assumed recent and labelled."""
    if version is None:
        notes.add(f'{feature}-version-unknown')
        return True
    if tuple(int(part) for part in version.split('.')) < minimum:
        notes.add(f'{feature}-unsupported')
        return False
    return True


# ---- model resolution ---------------------------------------------------------------

def _resolve_alias(value: str | None, env: dict, notes: _Notes) -> tuple[str | None, str | None]:
    """(requested target, alias). An alias without a usable pin stays an alias."""
    if value is None:
        return None, None
    name = value.lower().removesuffix('[1m]')
    if name not in FAMILIES and name not in FLOATING_ALIASES:
        return value, None
    if name in FAMILIES:
        pin, _ = env.get(f'ANTHROPIC_DEFAULT_{name.upper()}_MODEL', (None, None))
        target = None if pin is None else _model(pin.strip(), notes, 'alias-pin-withheld')
        if target is not None:
            if value.lower().endswith('[1m]') and not target.endswith('[1m]'):
                target += '[1m]'
            return target, name
    notes.add('alias-resolution-unknown')
    return value.lower(), name


def _resolve_agent_alias(value: str | None, parent: tuple, env: dict,
                         notes: _Notes) -> tuple[str | None, str | None]:
    """(requested target, alias) for a definition or per-call model. A family alias runs on the
    parent's model when the parent (target, alias) is in that family, whatever the pin says."""
    name = (value or '').lower().removesuffix('[1m]')
    if name not in FAMILIES:
        return _resolve_alias(value, env, notes)
    target, parent_alias = parent
    family = parent_alias if parent_alias in FAMILIES else _family(target or '')
    if family is not None and family != name:
        return _resolve_alias(value, env, notes)
    if family == name == value.lower():
        notes.add('alias-follows-parent-model')
        return target, name
    # The parent family is unknown, or the [1m] form is not covered by the documented rule.
    if family is None:
        notes.add('alias-parent-family-unknown')
    notes.add('alias-resolution-unknown')
    return value.lower(), name


def _configured_model(env: dict, layers: list, notes: _Notes) -> tuple[str | None, str]:
    if 'ANTHROPIC_MODEL' in env:
        value, source = env['ANTHROPIC_MODEL']
        return None if value is None else _model(value.strip(), notes), source
    value, source = _setting(layers, 'model')
    if value is None:
        return None, 'account-default'
    return _model(value, notes), source


def _main_model(options: dict, configured: tuple, notes: _Notes) -> tuple[str | None, str]:
    """The main conversation's model, or the active parent's model for an agent call."""
    session = options.get('session_model')
    if options['surface'] == AGENT_SURFACE:
        if session is not None:
            return _model(session, notes), 'session'
        notes.add('session-model-unobserved')
    elif session is not None:
        notes.add('session-model-not-inherited')
    if options.get('model') is not None:
        return _model(options['model'], notes), 'explicit'
    if configured[1] == 'account-default':
        notes.add('default-model-account-dependent')
    return configured


def _agent_model(options: dict, definition: dict | None, env: dict, main: tuple,
                 version: str | None, notes: _Notes) -> tuple[str | None, str, bool, str]:
    """(model, source, inherits the main model, control) by the documented subagent order."""
    name = options.get('agent') or 'general-purpose'
    call = options.get('agent_model')
    if name == 'fork':
        if call is not None:
            notes.add('fork-ignores-model')
        return (*main, True, 'inherit-only')
    is_builtin_explore = name == 'Explore' and definition is None
    value, source = env.get(SUBAGENT_MODEL, (None, None))
    is_force_hidden = _is_hidden(env, SUBAGENT_FORCE)
    if (is_force_hidden or _enabled(env.get(SUBAGENT_FORCE, (None, None))[0])) \
            and _supports(version, FORCE_VERSION, 'subagent-force', notes):
        if is_force_hidden:
            return None, 'unknown', False, 'unknown'
        notes.add('subagent-model-forced')
        if source is not None:
            return (*_inherit_or_model(value, source, main, notes), 'role-default')
        notes.add('subagent-force-without-model')
        if is_builtin_explore:
            return (*_unknown_explore(notes), 'role-default')
        return (*main, True, 'role-default')
    if source is not None and (call is not None or (definition or {}).get('model')):
        notes.add('subagent-precedence-version-dependent')
    if call is not None:
        if isinstance(call, str) and call in FAMILIES:
            return call, 'per-call', False, 'per-invocation'
        notes.add('per-call-model-needs-alias')
    if is_builtin_explore:
        return (*_unknown_explore(notes), 'per-invocation')
    if definition is not None:
        if definition['ambiguous']:
            return None, 'unknown', False, 'per-invocation'
        if definition['model']:
            label = f'agent-definition-{definition["scope"]}'
            return (*_inherit_or_model(definition['model'], label, main, notes),
                    'per-invocation')
    elif name not in BUILTINS:
        return None, 'unknown', False, 'per-invocation'
    else:
        notes.add('builtin-agent-model-assumed')
    if source is not None and (definition is not None or name not in FIXED_BUILTINS):
        return (*_inherit_or_model(value, source, main, notes), 'per-invocation')
    return (*main, True, 'per-invocation')


def _unknown_explore(notes: _Notes) -> tuple[None, str, bool]:
    """The built-in Explore agent has its own default model, which no visible file names."""
    notes.add('explore-model-unknown')
    return None, 'unknown', False


def _inherit_or_model(value: str | None, source: str, main: tuple,
                      notes: _Notes) -> tuple[str | None, str, bool]:
    if value is None:  # hidden by a blank entry, already reported
        return None, source, False
    if value.strip() == 'inherit':
        return main[0], source, True
    return _model(value.strip(), notes), source, False


def _agent_target(options: dict, definition: dict | None, env: dict, main: tuple,
                  version: str | None, notes: _Notes) -> tuple:
    """(model, alias, source, control, whether it is the main model or None when unknown)."""
    requested, source, inherits, control = _agent_model(options, definition, env, main, version,
                                                        notes)
    parent = _resolve_alias(main[0], env, notes)
    if inherits:
        return (*parent, source, control, True)
    if source == 'per-call' or source.startswith('agent-definition-'):
        # Only a named parent settles the family. Configured defaults may not be the live model.
        observed = parent if main[1] in ('session', 'explicit') else (None, None)
        model, alias = _resolve_agent_alias(requested, observed, env, notes)
    else:
        model, alias = _resolve_alias(requested, env, notes)
    return model, alias, source, control, None if model is None else model == parent[0]


# ---- effort resolution --------------------------------------------------------------

def _main_effort(options: dict, layers: list, notes: _Notes) -> tuple[str | None, str]:
    if options.get('effort') is not None:
        return _effort(options['effort'], notes), 'explicit'
    if options['surface'] == AGENT_SURFACE:
        notes.add('session-effort-unobserved')
    if _setting(layers, 'modelSettings')[0] is not None:
        notes.add('per-model-effort-unresolved')
    value, source = _setting(layers, 'effortLevel')
    if value is None:
        return None, 'model-default'
    if value not in SETTING_EFFORTS:
        notes.add('effort-setting-not-accepted')
        return None, 'unknown'
    return value, source


def _agent_effort(options: dict, definition: dict | None, env: dict, layers: list,
                  version: str | None, is_main_model: bool | None,
                  notes: _Notes) -> tuple[str | None, str]:
    if options.get('agent') != 'fork':
        call = options.get('agent_effort')
        if call is not None and _supports(version, CALL_EFFORT_VERSION, 'per-call-effort', notes):
            return _effort(call, notes), 'per-call'
        is_known = definition is not None or options.get('agent') in (None, *BUILTINS)
        if not is_known or (definition is not None and definition['ambiguous']):
            return None, 'unknown'
        if definition is not None and definition['effort']:
            return (_effort(definition['effort'], notes),
                    f'agent-definition-{definition["scope"]}')
        notes.add('parent-turn-effort-unobserved')
        if _is_hidden(env, SUBAGENT_EFFORT):
            return None, 'unknown'
        if SUBAGENT_EFFORT in env:
            value, source = env[SUBAGENT_EFFORT]
            return _effort(value.strip(), notes), source
        if is_main_model is None:
            return None, 'unknown'
        if not is_main_model:
            notes.add('session-effort-not-applied')
            return None, 'model-default'
    elif options.get('agent_effort') is not None:
        notes.add('fork-ignores-effort')
    return _main_effort(options, layers, notes)


def _overriding_effort(options: dict, env: dict, notes: _Notes) -> tuple[str | None, str] | None:
    """CLAUDE_CODE_EFFORT_LEVEL, which wins over flags, definitions, calls and settings."""
    if EFFORT_LEVEL not in env:
        return None
    if _is_hidden(env, EFFORT_LEVEL):
        return None, 'unknown'
    value, source = env[EFFORT_LEVEL]
    requested = [options.get(key) for key in ('effort', 'agent_effort')]
    if any(item is not None and item != value.strip() for item in requested):
        notes.add('effort-request-overridden')
    if value.strip() == 'unset':  # like auto, sends no effort level
        notes.add('effort-auto')
        return None, source
    return _effort(value.strip(), notes), source


def _capped_effort(effort: str | None, layers: list, notes: _Notes) -> str | None:
    """`effort` limited by a visible maxEffortLevel. None when the cap cannot be settled."""
    caps = [data['maxEffortLevel'] for _, data in layers
            if data.get('maxEffortLevel') is not None]
    if not caps:
        return effort
    notes.add('effort-cap-configured')
    if effort is None:
        return None
    if effort not in EFFORT_ORDER or caps[0] not in EFFORT_ORDER \
            or any(cap != caps[0] for cap in caps):
        notes.add('effort-cap-uncertain')
        return None
    if EFFORT_ORDER.index(effort) <= EFFORT_ORDER.index(caps[0]):
        return effort
    notes.add('effort-capped')
    return caps[0]


def _adjusted_effort(effort: str, model: str | None, catalog: dict | None,
                     notes: _Notes) -> dict:
    """The level a catalog row suggests would run. Empty when support is unknown."""
    entry = (catalog or {'models': {}})['models'].get(model)
    supported = entry['efforts'] if entry else None
    if supported is None or (supported and effort not in supported
                             and effort not in EFFORT_ORDER):
        notes.add('effort-support-unknown')
        return {}
    if effort in supported:
        return {'adjusted_effort': effort}
    lower = [level for level in EFFORT_ORDER
             if level in supported and EFFORT_ORDER.index(level) < EFFORT_ORDER.index(effort)] \
        if supported else []
    notes.add('effort-adjusted' if lower else 'effort-unsupported')
    return {'adjusted_effort': lower[-1] if lower else None}


def _adjustment_basis(effort: str, capped: str, adjusted: str | None) -> dict:
    """What moved the requested level. Empty when no other level was settled."""
    if adjusted is None or adjusted == effort:
        return {}
    if capped == effort:
        return {'adjusted_effort_basis': 'catalog'}
    return {'adjusted_effort_basis':
            'settings-cap' if adjusted == capped else 'settings-cap-and-catalog'}


# ---- restrictions and fallback ------------------------------------------------------

def _family(model: str) -> str | None:
    parts = re.split(r'[^a-z0-9]+', model.lower())
    return next((family for family in FAMILIES if family in parts), None)


def _allowlist(layers: list, notes: _Notes) -> list[str] | None:
    """Entries merged over the visible scopes, or None when no scope sets one or one is
    malformed, because a partial list cannot show that a model is denied."""
    lists = [data['availableModels'] for _, data in layers
             if data.get('availableModels') is not None]
    if not lists:
        return None
    entries = []
    for value in lists:
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            notes.add('allowlist-invalid')
            return None
        entries += [item.lower() for item in value]
    return entries


def _is_allowed(model: str, alias: str | None, entries: list[str]) -> bool | None:
    """True, False, or None when the visible entries do not settle it."""
    if alias == 'default':
        return None
    names = {model.lower().removesuffix('[1m]'), alias} - {None}
    if any(name == entry or (entry not in FAMILIES and name.startswith(entry + '-'))
           for name in names for entry in entries):
        return True
    family = alias if alias in FAMILIES else _family(model)
    related = [entry for entry in entries if family and _family(entry) == family]
    if alias in FLOATING_ALIASES or (alias and related):
        return None
    if family not in related:
        return False
    return True if related == [family] else None


def _fallback(layers: list, env: dict, allowlist: list[str] | None, notes: _Notes) -> list[str]:
    if not _enabled(env.get(NO_ACCESS_FALLBACK, (None, None))[0]):
        notes.add('access-fallback-possible')
    configured = [data['fallbackModel'] for _, data in layers
                  if data.get('fallbackModel') is not None]
    if not configured:
        return []
    notes.add('fallback-chain-configured')
    if any(value != configured[0] for value in configured):
        notes.add('fallback-scope-conflict')
    if not isinstance(configured[0], list):
        notes.add('fallback-invalid')
        return []
    chain: dict = {}
    for item in configured[0]:
        model, alias = _resolve_alias(_model(item, notes, 'fallback-invalid'), env, notes)
        if model is None:
            continue
        if allowlist is not None and _is_allowed(model, alias, allowlist) is False:
            notes.add('fallback-entry-dropped')
            continue
        chain[model] = None
    if len(chain) > MAX_FALLBACKS:
        notes.add('fallback-entry-dropped')
    return list(chain)[:MAX_FALLBACKS]


def _restrictions(model: str | None, alias: str | None, allowlist: list[str] | None,
                  layers: list, notes: _Notes) -> dict:
    if model is None:
        return {}
    for _, data in layers:
        overrides = data.get('modelOverrides')
        if isinstance(overrides, dict) and model.removesuffix('[1m]') in overrides:
            notes.add('model-override-applies')
    if allowlist is None:
        return {}
    allowed = _is_allowed(model, alias, allowlist)
    if allowed is None:
        notes.add('allowlist-uncertain')
    elif not allowed:
        notes.add('model-not-in-allowlist')
    return {'allowlisted': allowed}


def _provider(env: dict, notes: _Notes) -> dict:
    if ENDPOINT in env:
        notes.add('custom-endpoint-configured')
    enabled = [name for key, name in CLOUD_FLAGS.items() if _enabled(env.get(key, (None,))[0])]
    is_flag_hidden = any(_is_hidden(env, key) for key in CLOUD_FLAGS)
    if enabled or is_flag_hidden or ENDPOINT in env:
        notes.add('provider-alias-may-differ')
    if len(enabled) > 1:
        notes.add('provider-conflict')
    return {'provider_id': enabled[0]} if len(enabled) == 1 and not is_flag_hidden else {}


# ---- entry point --------------------------------------------------------------------

def _digest(value) -> str:
    text = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()


def _unsupported(notes: _Notes) -> dict:
    notes.add('surface-unsupported')
    return {'model': None, 'model_source': 'unknown', 'effort': None, 'effort_source': 'unknown',
            'catalog': None, 'client_version': None, 'warnings': list(notes), 'fallback': [],
            'config_digest': _digest('unsupported'), 'control': 'unknown'}


def _label_inputs(options: dict, layers: list, notes: _Notes) -> None:
    """Name supplied or configured inputs this surface does not apply."""
    if options.get('role') is not None and options['role'] not in ROLES:
        notes.add('role-invalid')
    if options.get('review_model') is not None:
        notes.add('review-model-not-applicable')
    if options['surface'] == 'delivery-controller':
        notes.add('controller-flags-checked-separately')
    if options['surface'] != AGENT_SURFACE:
        if options.get('agent') is not None or _setting(layers, 'agent')[0] is not None:
            notes.add('session-agent-may-set-model')
        if options.get('agent_model') is not None or options.get('agent_effort') is not None:
            notes.add('agent-options-not-applicable')


def inspect(options: dict) -> dict:
    """Describe the model and effort that the visible configuration would request."""
    notes = _Notes()
    if not isinstance(options, dict) or options.get('provider') not in (None, 'claude') \
            or options.get('surface') not in (*CLI_SURFACES, AGENT_SURFACE):
        return _unsupported(notes)
    for code in UNOBSERVED:
        notes.add(code)
    home = _directory(options.get('home') or os.path.expanduser('~'))
    cwd = _directory(options.get('cwd') or _current_directory())
    if cwd is None:
        notes.add('cwd-invalid')
    config, profile = _profile(options, home, notes)
    dirs = _project_dirs(cwd) if cwd else []
    layers = _settings_layers(config, dirs, notes)
    env = _environment(layers, notes)
    _label_inputs(options, layers, notes)
    version = _client_version(options, notes)
    catalog = normalize_catalog(options.get('catalog'), notes)

    configured = _configured_model(env, layers, notes)
    main = _main_model(options, configured, notes)
    overriding = _overriding_effort(options, env, notes)
    definition = None
    if options['surface'] == AGENT_SURFACE:
        name = options.get('agent')
        if name is None:
            notes.add('agent-not-named')
        elif not isinstance(name, str) or not AGENT_NAME.fullmatch(name):
            notes.add('agent-name-invalid')
        elif name != 'fork':
            definition = _definition(name, config, dirs, notes)
            if definition is None and name not in BUILTINS:
                notes.add('agent-definition-not-found')
        model, alias, source, control, is_main = _agent_target(options, definition, env, main,
                                                               version, notes)
        effort = overriding or _agent_effort(options, definition, env, layers, version, is_main,
                                             notes)
    else:
        requested, source, control = *main, 'per-invocation'
        model, alias = _resolve_alias(requested, env, notes)
        effort = overriding or _main_effort(options, layers, notes)

    allowlist = _allowlist(layers, notes)
    result = {'model': model, 'model_source': source, 'effort': effort[0],
              'effort_source': effort[1], 'catalog': catalog, 'client_version': version,
              'control': control, 'profile': profile, 'configured_model': configured[0]}
    if alias is not None:
        result['alias'] = alias
    if control != 'inherit-only' and options.get('agent_model') in FAMILIES:
        result['agent_model'] = options['agent_model']
    capped = _capped_effort(effort[0], layers, notes)
    if capped is not None:
        adjustment = _adjusted_effort(capped, model, catalog, notes)
        if not adjustment and capped != effort[0]:
            adjustment = {'adjusted_effort': capped}  # the cap holds without catalog support
        result.update(adjustment)
        result.update(_adjustment_basis(effort[0], capped, result.get('adjusted_effort')))
    result.update(_restrictions(model, alias, allowlist, layers, notes))
    if options['surface'] == AGENT_SURFACE and result.get('allowlisted') is False:
        notes.add('subagent-model-replacement-expected')
    result.update(_provider(env, notes))
    result['fallback'] = _fallback(layers, env, allowlist, notes)
    result['config_digest'] = _digest({
        'config': config, 'cwd': cwd, 'version': version, 'definition': definition,
        'options': {key: options.get(key) for key in (
            'surface', 'role', 'model', 'session_model', 'effort', 'agent', 'agent_model',
            'agent_effort')},
        'settings': [(scope, {key: data.get(key) for key in SETTING_KEYS})
                     for scope, data in layers],
        # A None value records a blank that hides something, never what it hides.
        'env': {key: 'present' if key == ENDPOINT and entry[0] is not None else entry
                for key, entry in env.items()},
        'unreadable': [code for code in notes if code.endswith('-unreadable')]})
    result['warnings'] = list(notes)
    return result
