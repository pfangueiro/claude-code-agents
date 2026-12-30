#!/usr/bin/env python3
"""Show which model a run would request, before anything runs.

This read-only command reports the model and effort that the current configuration selects for
one provider and one way of running it, where each value comes from, and what is still unknown.
It never sends a model turn, reads credentials, changes a setting or profile, or writes a file.
A provider CLI is started for metadata only when --probe and an absolute --cli are both given.

Commands
    check        Preflight for one provider and surface. READY, FAIL or INCOMPLETE.
    status       State and version of the owner's optional model policy.
    preview      Explain what the policy would approve for a request. Not a retained record.
    select       Print the selection record to keep. A plan, never an execution.
    verify       Compare a finished run with its retained selection.
    preferences  Print the portable, inactive preference data. It carries no authority.

READY describes a preflight. It never means that a model was used or verified. Exit status is 0
for READY, PLAN_READY, INHERIT or PASS, 1 for FAIL, 2 for a usage error and 3 for INCOMPLETE.
Python 3.11+, standard library only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True  # read-only includes writing no .pyc files beside the sources
RUNTIME_DIR = Path(__file__).resolve().parent


def _load_sibling(name: str, filename: str):
    """Load a co-located module by exact path under a private name, once per interpreter."""
    path = RUNTIME_DIR / filename
    loaded = sys.modules.get(name)
    location = getattr(loaded, '__file__', None)
    if location and Path(location).resolve() == path:
        return loaded
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f'{filename} is not loadable')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


inputs = _load_sibling('sdlc_model_check_inputs', 'controller_inputs.py')
InputError = inputs.InputError

CHECK_SCHEMA = 'sdlc-model-preflight/v1'
STATUS_SCHEMA = 'sdlc-model-routing-summary/v1'
PREVIEW_SCHEMA = 'sdlc-model-preview/v1'
PROVIDER_MODULES = {'codex': 'model_codex.py', 'claude': 'model_claude.py'}
SURFACES = {'codex-review': 'codex', 'codex-cli': 'codex', 'codex-spawn': 'codex',
            'codex-fork': 'codex', 'claude-cli': 'claude', 'claude-agent': 'claude',
            'delivery-controller': None}
AGENT_SURFACES = ('codex-spawn', 'codex-fork', 'claude-agent')
ROLES = ('review', 'implement', 'coordinate', 'verify')
DEFAULT_ROLE = {'codex': 'coordinate', 'claude': 'implement'}
CONTROLS = ('per-invocation', 'role-default', 'inherit-only', 'unknown')
CATALOG_SOURCES = ('codex-app-server', 'claude-sdk', 'provided', 'bundled', 'cached', 'unknown')
CATALOG_OWNER = {'codex-app-server': 'codex', 'claude-sdk': 'claude'}
CATALOG_KEYS = ('source', 'default', 'models')
SDK_KEYS = ('source', 'data')
ENTRY_KEYS = ('hidden', 'efforts', 'upgrade', 'default_effort')
REPORT_KEYS = ('model', 'model_source', 'effort', 'effort_source', 'catalog', 'client_version',
               'warnings', 'fallback', 'config_digest', 'control')
MAX_CATALOG_BYTES = 1 << 20
MAX_MODELS = 512
MAX_ITEMS = 32
CATALOG_MAX_AGE = _dt.timedelta(hours=24)
MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}(?:\[1m\])?')
# Values that fit the identifier shape but can carry an endpoint or an account number.
PRIVATE_MODEL = re.compile(r'://|^arn:|@.*\.|\d{12}', re.IGNORECASE)
TOKEN = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}')
LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._:+-]{0,63}')
EXIT = {'READY': 0, 'PLAN_READY': 0, 'INHERIT': 0, 'PASS': 0, 'FAIL': 1, 'INCOMPLETE': 3}

FAILURES = {
    'requested-model-not-effective': 'Another setting wins over the model you asked for. Check the '
                                     'model source above, then change that setting or drop the flag.',
    'requested-effort-not-effective': 'Another setting wins over the effort you asked for. Check the '
                                      'effort source above.',
    'effort-adjusted': 'The client would change the effort you asked for. Choose an effort that the '
                       'model supports.',
    'effort-unsupported': 'The current catalog does not list this effort for this model. Choose one '
                          'of the listed efforts.',
}
GAPS = {
    'provider-module-unavailable': 'The provider check is missing from this copy. Update the '
                                   'framework installation or use a complete checkout.',
    'provider-inspection-failed': 'The provider check stopped with an error. No conclusion was drawn.',
    'provider-report-invalid': 'The provider check returned unusable or unsafe values, which were '
                               'withheld.',
    'provider-warnings': 'The provider check reported warnings that need a look. They are listed below.',
    'model-unknown': 'No configured model could be identified, so the provider default would apply. '
                     'Name one with --model to check it.',
    'model-control-role-default': 'This surface applies the role default, so an explicit model is not '
                                  'guaranteed to win.',
    'model-control-inherit-only': 'This surface inherits the parent model and ignores an explicit one.',
    'model-control-unknown': 'It is not known whether this surface honors an explicit model.',
    'catalog-unavailable': 'No model catalog was available, so support was not checked. Use --probe '
                           'with --cli, or --catalog.',
    'catalog-not-current': 'The catalog is stored or dated and may be stale. Refresh it before relying '
                           'on it.',
    'catalog-age-unknown': 'The age of the catalog is unknown. Add observed_at to a supplied catalog, '
                           'or use --probe with --cli.',
    'model-unlisted': 'The catalog does not list this model. It may still be accepted, so this is '
                      'unknown rather than unsupported.',
    'model-hidden': 'The catalog lists this model as hidden from the picker. Access for this account '
                    'was not shown.',
    'effort-unsupported-unconfirmed': 'The catalog does not list this effort, but the catalog is not '
                                      'known to be current.',
    'effort-support-unknown': 'The catalog does not say which efforts this model supports.',
}
NOTES = {
    'inherited': 'This is inherited configuration, not a verified choice.',
    'upgrade-offered': 'The catalog suggests moving to another model. The configured model is still '
                       'listed, so moving is your decision.',
    'not-catalog-default': 'The configured model differs from the catalog default. That alone does not '
                           'make it outdated.',
    'main-model-not-agent': 'The --model value sets the main session. Use --agent-model for the agent.',
    'session-model-differs': 'The active session model differs from the model this run would request.',
    'fallback-configured': 'A fallback is configured, so another model may answer.',
    'client-adjusts-effort': 'The client would adjust the configured effort.',
    'controller-policy-separate': 'The persistent controller applies a model policy only after a '
                                  'separate owner opt-in. This check does not read or change it.',
}
LIMITATIONS = (
    'No model turn was run. This result is not evidence of which model answers.',
    'A provider can reroute or fall back during a run. Check the finished run with verify.',
    'Catalog order, defaults and upgrades are provider data, not a ranking or proof of the latest model.',
    'A supplied catalog is not proven to belong to this account.',
    'Price, quota and account access were not checked. Nothing was purchased or billed.',
)
# Dated provider notices are data. They never change the result or rank a model. No retirement date
# is stored because none has been confirmed against the source.
ADVISORIES = (
    {'code': 'chatgpt-retirement-notice', 'provider': 'codex', 'provider_id': 'openai',
     'auth_class': 'chatgpt', 'models': ('gpt-5.6-sol', 'gpt-5.6-terra'),
     'source': 'https://developers.openai.com/codex/models',
     'text': 'Retirement has been flagged for this model when Codex is used with a ChatGPT sign-in. '
             'Confirm the date and any plan exceptions at the source. API key access follows a '
             'separate schedule.'},
)
APPLICABILITY = {'applies': 'applies to this sign-in type',
                 'unverified': 'sign-in type not verified, so this may not apply'}


# ---- validation -------------------------------------------------------------------

def _safe_model(value) -> str:
    inputs._match(value, MODEL_ID, 'model')
    inputs._no_credentials(value, 'model')
    if PRIVATE_MODEL.search(value):
        raise InputError('schema', 'model has a private or endpoint form')
    return value


def _safe_label(value) -> str:
    inputs._match(value, LABEL, 'label')
    inputs._no_credentials(value, 'label')
    return value


def _token(value) -> str:
    return inputs._match(value, TOKEN, 'token')


def _optional(validator, value):
    return None if value is None else validator(value)


def _items(validator, value) -> list:
    return [validator(item) for item in inputs._list(value, 'list', max_len=MAX_ITEMS)]


def _entry(value, *, closed: bool) -> dict:
    if type(value) is not dict or (closed and set(value) != set(ENTRY_KEYS)):
        raise InputError('schema', f'each catalog model needs exactly {list(ENTRY_KEYS)}')
    hidden = value.get('hidden')
    if hidden is not None:
        inputs._bool(hidden, 'hidden')
    efforts = value.get('efforts')
    return {'hidden': hidden, 'efforts': None if efforts is None else _items(_token, efforts),
            'upgrade': _optional(_safe_model, value.get('upgrade')),
            'default_effort': _optional(_token, value.get('default_effort'))}


def normalize_catalog(value, *, closed: bool) -> dict:
    """Validated copy of a normalized catalog. Owner input is closed, provider extras are dropped."""
    if type(value) is not dict or (closed and set(value) != set(CATALOG_KEYS)):
        raise InputError('schema', f'the catalog needs exactly {list(CATALOG_KEYS)}')
    source = inputs._enum(value.get('source'), CATALOG_SOURCES, 'catalog source')
    models = value.get('models')
    if type(models) is not dict or len(models) > MAX_MODELS:
        raise InputError('schema', f'catalog models must be an object of at most {MAX_MODELS} models')
    return {'source': source, 'default': _optional(_safe_model, value.get('default')),
            'models': {_safe_model(name): _entry(entry, closed=closed)
                       for name, entry in models.items()}}


def read_catalog(path: str, provider: str) -> tuple[dict, _dt.datetime | None]:
    """(catalog for the provider module, observation time) from one private JSON file."""
    target = inputs.private_file(path)
    raw = inputs._read_regular(target, 'catalog', MAX_CATALOG_BYTES, 0o600)
    try:
        data = inputs._parse_json(raw, 'catalog')
    except InputError as err:
        raise InputError('schema', 'the catalog is not strict UTF-8 JSON') from err
    if type(data) is not dict:
        raise InputError('schema', 'the catalog must be a JSON object')
    stamp = data.pop('observed_at', None)
    observed_at = None
    if stamp is not None:
        inputs._match(stamp, inputs.UTC_STAMP, 'catalog observed_at')
        try:
            observed_at = _dt.datetime.fromisoformat(stamp[:-1] + '+00:00')
        except ValueError as err:
            raise InputError('schema', 'catalog observed_at is not a valid UTC time') from err
    if set(data) == set(SDK_KEYS) and data['source'] == 'claude-sdk':
        entries = inputs._list(data['data'], 'catalog data', max_len=MAX_MODELS)
        if any(type(entry) is not dict for entry in entries):
            raise InputError('schema', 'catalog data must list model objects')
        catalog = data
    else:
        catalog = normalize_catalog(data, closed=True)
    if CATALOG_OWNER.get(catalog['source'], provider) != provider:
        raise InputError('schema', 'the catalog belongs to the other provider')
    return catalog, observed_at


def _digest(value) -> str:
    return inputs._match(value, inputs.DIGEST, 'digest')


def _control(value) -> str:
    return inputs._enum(value, CONTROLS, 'control')


REPORT_FIELDS = {
    'model': _safe_model, 'model_source': _safe_label, 'effort': _token, 'effort_source': _safe_label,
    'client_version': _safe_label, 'config_digest': _digest, 'control': _control,
    'catalog': lambda value: normalize_catalog(value, closed=False),
    'warnings': lambda value: _items(_token, value), 'fallback': lambda value: _items(_safe_model, value),
    'configured_model': _safe_model, 'review_model': _safe_model, 'alias': _safe_model,
    'agent_model': _safe_model, 'adjusted_effort': _token, 'provider_id': _safe_label, 'auth_class': _token,
}
NON_NULL = ('model_source', 'effort_source', 'warnings', 'fallback', 'config_digest', 'control')


def clean_report(raw) -> tuple[dict, bool]:
    """(allowlisted safe fields, whether every value was usable). Unsafe values become None."""
    source = raw if type(raw) is dict else {}
    is_valid = set(REPORT_KEYS) <= set(source) and all(source.get(key) is not None for key in NON_NULL)
    report = {}
    for key, validator in REPORT_FIELDS.items():
        try:
            report[key] = _optional(validator, source.get(key))
        except InputError:
            report[key], is_valid = None, False
    report['control'] = report['control'] or 'unknown'
    report['warnings'] = report['warnings'] or []
    report['fallback'] = report['fallback'] or []
    return report, is_valid


# ---- preflight decision -----------------------------------------------------------

def inspect_provider(options: dict) -> tuple[dict, list[str]]:
    """(clean report, gaps). A missing or failing provider module is reported, never hidden."""
    provider = options['provider']
    filename = PROVIDER_MODULES[provider]
    if not (RUNTIME_DIR / filename).is_file():
        return clean_report(None)[0], ['provider-module-unavailable']
    try:
        raw = _load_sibling(f'sdlc_model_check_{provider}', filename).inspect(dict(options))
    except Exception:  # the message may hold private data, so only the fixed code is reported
        return clean_report(None)[0], ['provider-inspection-failed']
    report, is_valid = clean_report(raw)
    return report, [] if is_valid else ['provider-report-invalid']


def requested_target(options: dict) -> dict:
    """The explicit model and effort that govern this surface, or None where inherited."""
    if options['surface'] in AGENT_SURFACES:
        return {'model': options['agent_model'], 'effort': options['agent_effort']}
    return {'model': options['review_model'] or options['model'], 'effort': options['effort']}


def catalog_freshness(catalog: dict | None, *, is_probed: bool, is_supplied: bool,
                      observed_at: _dt.datetime | None, now: _dt.datetime) -> str:
    if catalog is None:
        return 'unavailable'
    if catalog['source'] in ('cached', 'bundled'):
        return 'not-current'
    if is_supplied:
        if observed_at is None or observed_at > now + inputs.CLOCK_SKEW:
            return 'unknown'
        return 'current' if now - observed_at <= CATALOG_MAX_AGE else 'not-current'
    return 'current' if is_probed and catalog['source'] in CATALOG_OWNER else 'unknown'


def availability_of(model: str | None, catalog: dict | None) -> str:
    if model is None or catalog is None:
        return 'unknown'
    entry = catalog['models'].get(model)
    if entry is None:
        return 'unlisted'
    return 'hidden' if entry['hidden'] else 'listed'


def _request_findings(options: dict, requested: dict, report: dict) -> tuple[list, list, list]:
    failures, gaps, notes = [], [], []
    model, effort = requested['model'], requested['effort']
    if model is None:
        notes.append('inherited')
        if options['surface'] in AGENT_SURFACES and options['model']:
            notes.append('main-model-not-agent')
    else:
        if report['model'] is not None and model not in (report['model'], report['alias']):
            failures.append('requested-model-not-effective')
        if report['control'] != 'per-invocation':
            gaps.append(f'model-control-{report["control"]}')
    if effort is not None and effort != report['effort']:
        failures.append('requested-effort-not-effective')
    if report['adjusted_effort'] not in (None, report['effort']):
        if effort is None:
            notes.append('client-adjusts-effort')
        else:
            failures.append('effort-adjusted')
    if options['session_model'] and report['model'] and options['session_model'] != report['model']:
        notes.append('session-model-differs')
    if options['surface'] == 'delivery-controller':
        notes.append('controller-policy-separate')
    if report['fallback']:
        notes.append('fallback-configured')
    return failures, gaps, notes


def _catalog_findings(report: dict, freshness: str) -> tuple[list, list, list]:
    failures, gaps, notes = [], [], []
    catalog, model = report['catalog'], report['model']
    freshness_gap = {'unavailable': 'catalog-unavailable', 'not-current': 'catalog-not-current',
                     'unknown': 'catalog-age-unknown'}.get(freshness)
    if freshness_gap:
        gaps.append(freshness_gap)
    if model is None:
        return failures, ['model-unknown', *gaps], notes
    availability = availability_of(model, catalog)
    if availability in ('unlisted', 'hidden'):
        gaps.append(f'model-{availability}')
    if availability in ('unknown', 'unlisted'):
        return failures, gaps, notes
    entry = catalog['models'][model]
    if entry['upgrade'] not in (None, model):
        notes.append('upgrade-offered')
    elif catalog['default'] not in (None, model):
        notes.append('not-catalog-default')
    if report['effort'] is not None:
        if entry['efforts'] is None:
            gaps.append('effort-support-unknown')
        elif report['effort'] not in entry['efforts']:
            if freshness == 'current':
                failures.append('effort-unsupported')
            else:
                gaps.append('effort-unsupported-unconfirmed')
    return failures, gaps, notes


def advisories_for(provider: str, report: dict) -> list[dict]:
    """Provider notices for this model. Known API or third-party access is an exception."""
    found = []
    for notice in ADVISORIES:
        is_other_context = (notice['provider'] != provider or report['model'] not in notice['models']
                            or report['provider_id'] not in (None, notice['provider_id'])
                            or report['auth_class'] not in (None, 'unknown', notice['auth_class']))
        if is_other_context:
            continue
        is_confirmed = (report['auth_class'] == notice['auth_class']
                        and report['provider_id'] == notice['provider_id'])
        found.append({'code': notice['code'], 'source': notice['source'], 'text': notice['text'],
                      'applicability': 'applies' if is_confirmed else 'unverified'})
    return found


def build_check(options: dict, *, observed_at=None, now=None) -> dict:
    """Preflight record for one provider and surface. It never claims an executed model."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    report, gaps = inspect_provider(options)
    requested = requested_target(options)
    catalog = report['catalog']
    freshness = catalog_freshness(catalog, is_probed=options['probe'],
                                  is_supplied=options['catalog'] is not None,
                                  observed_at=observed_at, now=now)
    failures, more_gaps, notes = _request_findings(options, requested, report)
    catalog_failures, catalog_gaps, catalog_notes = _catalog_findings(report, freshness)
    failures += catalog_failures
    gaps += more_gaps + catalog_gaps
    if report['warnings']:
        gaps.append('provider-warnings')
    effective_keys = ('model', 'model_source', 'effort', 'effort_source', 'adjusted_effort', 'alias',
                      'configured_model', 'review_model', 'agent_model', 'control')
    return {
        'schema': CHECK_SCHEMA, 'result': 'FAIL' if failures else 'INCOMPLETE' if gaps else 'READY',
        'reasons': failures + gaps, 'notes': notes + catalog_notes,
        'mode': 'inherited' if requested['model'] is None else 'requested',
        'executed': False, 'verified': False, 'provider': options['provider'],
        'surface': options['surface'], 'role': options['role'],
        'requested': dict(requested, session_model=options['session_model']),
        'effective': {key: report[key] for key in effective_keys},
        'availability': availability_of(report['model'], catalog),
        'catalog': None if catalog is None else dict(catalog, freshness=freshness),
        'fallback': report['fallback'], 'advisories': advisories_for(options['provider'], report),
        'provider_warnings': report['warnings'], 'provider_id': report['provider_id'],
        'auth_class': report['auth_class'], 'client_version': report['client_version'],
        'config_digest': report['config_digest'], 'limitations': list(LIMITATIONS)}


def _catalog_lines(record: dict) -> list[str]:
    catalog = record['catalog']
    if catalog is None:
        return ['  Catalog: not available']
    lines = [f'  Catalog: {catalog["source"]}, freshness {catalog["freshness"]}, '
             f'this model is {record["availability"]}']
    if catalog['default']:
        lines.append(f'  Catalog default: {catalog["default"]} (not necessarily the latest)')
    entry = catalog['models'].get(record['effective']['model'])
    if entry and entry['efforts'] is not None:
        lines.append(f'  Supported efforts: {", ".join(entry["efforts"]) or "none listed"}')
    if entry and entry['upgrade']:
        lines.append(f'  Offered upgrade: {entry["upgrade"]}')
    return lines


def render_check(record: dict) -> str:
    effective = record['effective']
    lines = [f'Model preflight: {record["result"]} (nothing was run)',
             f'  Run: {record["provider"]} through {record["surface"]}, role {record["role"]}',
             f'  Model: {effective["model"] or "unknown"} (from {effective["model_source"] or "unknown source"})',
             f'  Effort: {effective["effort"] or "native default"} '
             f'(from {effective["effort_source"] or "unknown source"})']
    for label, key in (('model', 'model'), ('effort', 'effort')):
        if record['requested'][key]:
            lines.append(f'  You asked for {label}: {record["requested"][key]}')
    if effective['adjusted_effort'] not in (None, effective['effort']):
        lines.append(f'  Effort after client adjustment: {effective["adjusted_effort"]}')
    lines += _catalog_lines(record)
    if record['fallback']:
        lines.append(f'  Configured fallback: {", ".join(record["fallback"])}')
    if record['reasons']:
        lines.append('Needs attention:')
        lines += [f'  - {FAILURES.get(code) or GAPS[code]} [{code}]' for code in record['reasons']]
    if record['provider_warnings']:
        lines.append(f'  Provider warnings: {", ".join(record["provider_warnings"])}')
    if record['notes'] or record['advisories']:
        lines.append('Good to know:')
        lines += [f'  - {NOTES[code]}' for code in record['notes']]
        lines += [f'  - {notice["text"]} ({APPLICABILITY[notice["applicability"]]}) {notice["source"]}'
                  for notice in record['advisories']]
    lines.append('Limits:')
    lines += [f'  - {text}' for text in record['limitations']]
    return '\n'.join(lines)


# ---- policy commands --------------------------------------------------------------

def _routing():
    return _load_sibling('sdlc_model_check_routing', 'model_routing.py')


def policy_helper():
    """(module that owns select and verify for the current policy, state, version)."""
    routing = _routing()
    current = routing.status()
    if current.get('version') == 1:
        return _load_sibling('sdlc_model_check_policy_v1', 'model_policy.py'), current
    return routing, current


def summarize_status(current: dict) -> dict:
    """Only the state and version. Routes, paths and approvals stay out of this summary."""
    state = current.get('state')
    version = current.get('version')
    return {'schema': STATUS_SCHEMA,
            'state': state if state in ('missing', 'invalid', 'inactive', 'active') else 'invalid',
            'version': version if type(version) is int else None,
            'handled_by': 'model_policy.py' if version == 1 else 'model_routing.py'}


def render_policy_status(record: dict) -> str:
    meaning = {'missing': 'No model policy is set. Runs inherit the native configuration.',
               'inactive': 'A model policy exists and is inactive. Runs inherit the native configuration.',
               'active': 'A model policy is active. It approves requests and does not run them.',
               'invalid': 'The model policy is present but unusable. Nothing is approved until its owner '
                          'repairs it.'}[record['state']]
    lines = [f'Model policy: {record["state"]}', f'  {meaning}']
    if record['version'] is not None:
        lines.append(f'  Version {record["version"]}, handled by {record["handled_by"]}')
    if record['version'] == 1:
        lines.append('  Version 1 covers attended runs only and does not apply to the persistent controller.')
    lines.append('  Status does not check a model. Use check for that.')
    return '\n'.join(lines)


def build_preview(selection: dict, current: dict) -> dict:
    selected = selection.get('selected')
    decision = selection.get('decision')
    if decision not in ('PLAN_READY', 'INHERIT') or (decision == 'PLAN_READY' and type(selected) is not dict):
        decision = 'INCOMPLETE'
    summary = summarize_status(current)
    return {'schema': PREVIEW_SCHEMA, 'decision': decision, 'reasons': list(selection.get('reasons') or []),
            'selected': {key: selected.get(key) for key in ('provider', 'model', 'effort', 'fallback')}
            if decision == 'PLAN_READY' else None,
            'policy_state': summary['state'], 'policy_version': summary['version'],
            'handled_by': summary['handled_by'], 'executed': False}


def render_preview(record: dict) -> str:
    lines = [f'Model plan preview: {record["decision"]} (nothing was run)']
    if record['decision'] == 'INHERIT':
        lines.append('  No active policy applies. The run would inherit the native configuration.')
    elif record['decision'] == 'INCOMPLETE':
        lines.append('  The policy does not approve this request yet. Do not start it as a selected run.')
    else:
        selected = record['selected']
        lines += [f'  Approved request: {selected["provider"]} model {selected["model"]}, '
                  f'effort {selected["effort"] or "native default"}',
                  f'  Uses a fallback route: {"yes" if selected["fallback"] else "no"}',
                  '  Use select to create the record to keep, then verify after the run.']
    if record['reasons']:
        lines.append(f'  Reasons: {", ".join(record["reasons"])}')
    if record['policy_version'] == 1:
        lines.append('  This is a version 1 policy, handled by model_policy.py.')
    return '\n'.join(lines)


# ---- CLI --------------------------------------------------------------------------

class Parser(argparse.ArgumentParser):
    def error(self, message):
        if message.startswith('unrecognized arguments'):  # the values could be private
            message = 'an option or value is not recognized here and is not repeated in this message'
        super().error(f'{message}\nNothing was run.')


def _argument(validator, description: str):
    def convert(value):
        try:
            return validator(value)
        except InputError as err:
            raise argparse.ArgumentTypeError(f'must be {description}') from err
    return convert


MODEL_ARGUMENT = _argument(_safe_model, 'a plain model name, not a URL, ARN or account path')
EFFORT_ARGUMENT = _argument(_token, 'a lowercase effort name such as low or high')
AGENT_ARGUMENT = _argument(lambda value: inputs._match(value, inputs.SAFE_ID, 'agent'), 'a plain agent name')
PATH_ARGUMENT = _argument(lambda value: inputs._abs_path(os.path.abspath(value), 'path'), 'a plain path')
CLI_ARGUMENT = _argument(lambda value: inputs._executable(value, 'cli'),
                         'the absolute path of an existing executable')


def _add_check(commands) -> None:
    check = commands.add_parser(
        'check', allow_abbrev=False, help='show the model a run would request, without running it',
        description='Show which model and effort a run would request and what is still unknown. By '
                    'default this only reads configuration. It never sends a model turn, reads '
                    'credentials or changes profiles and settings.')
    check.add_argument('--provider', choices=tuple(PROVIDER_MODULES),
                       help='needed unless --surface already names the provider')
    check.add_argument('--surface', choices=tuple(SURFACES),
                       help='how the run starts (default claude-cli or codex-cli, and codex-review '
                            'for a Codex review)')
    check.add_argument('--role', choices=ROLES, help='default implement for Claude, coordinate for Codex')
    check.add_argument('--model', type=MODEL_ARGUMENT, help='main model you plan to pass')
    check.add_argument('--effort', type=EFFORT_ARGUMENT, help='main effort you plan to pass')
    check.add_argument('--session-model', type=MODEL_ARGUMENT, help='model active in the parent session')
    check.add_argument('--review-model', type=MODEL_ARGUMENT, help='explicit model for native Codex review')
    check.add_argument('--agent', type=AGENT_ARGUMENT, help='agent name')
    check.add_argument('--agent-model', type=MODEL_ARGUMENT, help='explicit model for the agent')
    check.add_argument('--agent-effort', type=EFFORT_ARGUMENT, help='explicit effort for the agent')
    check.add_argument('--config-dir', type=PATH_ARGUMENT, help='one provider configuration folder to read')
    check.add_argument('--cwd', type=PATH_ARGUMENT, help='project folder of the run (default this folder)')
    check.add_argument('--catalog', type=PATH_ARGUMENT, metavar='FILE',
                       help='private JSON model catalog (mode 0600), optionally with observed_at')
    check.add_argument('--probe', action='store_true',
                       help='also ask the CLI named by --cli for metadata, without a model turn')
    check.add_argument('--cli', type=CLI_ARGUMENT, metavar='ABSOLUTE_PATH',
                       help='trusted provider CLI for --probe (PATH is never searched)')
    check.add_argument('--json', action='store_true', help='print stable JSON')


def build_parser(invocation: str = 'model_check.py') -> argparse.ArgumentParser:
    parser = Parser(prog=invocation, description=__doc__, allow_abbrev=False,
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command')
    _add_check(commands)
    status = commands.add_parser('status', allow_abbrev=False, help='show the state of the owner policy')
    status.add_argument('--json', action='store_true', help='print stable JSON')
    for name, text in (('preview', 'explain the approved request without creating a record'),
                       ('select', 'print the selection record to keep, without running it')):
        command = commands.add_parser(name, allow_abbrev=False, help=text)
        command.add_argument('--request', required=True, type=PATH_ARGUMENT, help='request JSON (mode 0600)')
        command.add_argument('--capabilities', type=PATH_ARGUMENT, help='host evidence JSON (mode 0600)')
        if name == 'preview':
            command.add_argument('--json', action='store_true', help='print stable JSON')
    verify = commands.add_parser('verify', allow_abbrev=False, help='compare a finished run with its selection')
    verify.add_argument('--selection', required=True, type=PATH_ARGUMENT, help='retained select output')
    verify.add_argument('--request', required=True, type=PATH_ARGUMENT, help='the same request')
    verify.add_argument('--capabilities', type=PATH_ARGUMENT, help='the same host evidence')
    source = verify.add_mutually_exclusive_group(required=True)
    source.add_argument('--stream', type=PATH_ARGUMENT, help='native provider JSONL log of the run')
    source.add_argument('--observation', type=PATH_ARGUMENT, help='host observation JSON of the run')
    commands.add_parser('preferences', allow_abbrev=False, help='print portable inactive preference data')
    return parser


def check_options(args, parser) -> tuple[dict, _dt.datetime | None]:
    """Provider module options from parsed arguments. A flag that would be ignored is an error."""
    provider = args.provider or SURFACES.get(args.surface)
    if provider is None:
        parser.error('choose a provider with --provider codex or --provider claude')
    if args.surface and SURFACES[args.surface] not in (None, provider):
        parser.error('--surface belongs to the other provider')
    if args.probe != (args.cli is not None):
        parser.error('--probe and --cli are used together. PATH is never searched')
    role = args.role or ('review' if args.surface == 'codex-review' else DEFAULT_ROLE[provider])
    is_codex_review = provider == 'codex' and (role == 'review' or args.review_model is not None)
    surface = args.surface or ('codex-review' if is_codex_review else f'{provider}-cli')
    if args.review_model and surface != 'codex-review':
        parser.error('--review-model applies only to --surface codex-review')
    if (args.agent_model or args.agent_effort) and surface not in AGENT_SURFACES:
        parser.error('--agent-model and --agent-effort apply only to an agent, spawn or fork surface')
    catalog = observed_at = None
    if args.catalog:
        try:
            catalog, observed_at = read_catalog(args.catalog, provider)
        except InputError as err:
            parser.error(f'--catalog was refused ({err.code}). Use a private file with mode 0600 and the '
                         'documented catalog fields')
    options = {'provider': provider, 'surface': surface, 'role': role, 'home': str(Path.home()),
               'cwd': args.cwd or os.getcwd(), 'config_dir': args.config_dir, 'catalog': catalog,
               'probe': args.probe, 'cli': args.cli}
    for name in ('model', 'session_model', 'review_model', 'effort', 'agent', 'agent_model', 'agent_effort'):
        options[name] = getattr(args, name)
    return options, observed_at


def _print_json(record: dict) -> None:
    print(json.dumps(record, indent=2, sort_keys=True))


def _run_policy(args) -> int:
    if args.command == 'preferences':
        _print_json(_routing().preferences())
        return 0
    if args.command == 'status':
        record = summarize_status(_routing().status())
        _print_json(record) if args.json else print(render_policy_status(record))
        return EXIT['INCOMPLETE'] if record['state'] == 'invalid' else 0
    helper, current = policy_helper()
    if args.command == 'verify':
        record = helper.verify(args.selection, args.request, args.capabilities,
                               stream_path=args.stream, observation_path=args.observation)
        code = EXIT.get(record.get('outcome'), EXIT['INCOMPLETE'])
    else:
        record = helper.select(args.request, args.capabilities)
        if args.command == 'preview':
            preview = build_preview(record, current)
            _print_json(preview) if args.json else print(render_preview(preview))
            return EXIT[preview['decision']]
        code = EXIT.get(record.get('decision'), EXIT['INCOMPLETE'])
        sys.stderr.write('This is a plan to keep. Nothing was run.\n')
    if current.get('version') == 1:
        sys.stderr.write('A version 1 policy is in use, so model_policy.py handled this command.\n')
    _print_json(record)
    return code


def main(argv=None, *, invocation: str = 'model_check.py') -> int:
    parser = build_parser(invocation)
    try:
        args = parser.parse_args(argv)
        if args.command is None:
            parser.print_help()
            return 0
        if args.command == 'check':
            options, observed_at = check_options(args, parser)
            record = build_check(options, observed_at=observed_at)
            _print_json(record) if args.json else print(render_check(record))
            return EXIT[record['result']]
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    try:
        return _run_policy(args)
    except Exception as exc:  # the message may hold a private path, so only its type is shown
        sys.stderr.write(f'The model policy helper could not complete ({type(exc).__name__}). '
                         'The result is INCOMPLETE and nothing was run.\n')
        return EXIT['INCOMPLETE']


if __name__ == '__main__':
    raise SystemExit(main())
