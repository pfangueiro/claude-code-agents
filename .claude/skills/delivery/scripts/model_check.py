#!/usr/bin/env python3
"""Show which model a run would request, before anything runs.

This read-only command reports the model and effort that the current configuration selects for
one provider and one way of running it, where each value comes from, and what is still unknown.
It never sends a model turn, reads credentials, changes a setting or profile, or writes a file.
A provider CLI is started for metadata only when --probe and an absolute --cli are both given.
Codex then reports its effective configuration and catalog. Claude reports only its version.

Commands
    check        Preflight for one provider and surface. READY, FAIL or INCOMPLETE.
    scope        Host digests for the owner's strict version 2 evidence. Runs nothing.
    status       State and version of the owner's optional model policy, and this host's digest.
    preview      Explain what the policy would approve for a request. Not a retained record.
    select       Print the selection record to keep. A plan, never an execution.
    verify       Compare a finished run with its retained selection.
    preferences  Print the portable, inactive preference data. It carries no authority.

READY describes a preflight. It never means that a model was used or verified. Exit status is 0
for READY, PLAN_READY, INHERIT, PASS or a known scope, 1 for FAIL, 2 for a usage error and 3 for
INCOMPLETE.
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
SCOPE_SCHEMA = 'sdlc-model-scope-summary/v1'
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
OPAQUE_KEY = re.compile(r'[0-9a-f]{32}', re.IGNORECASE)  # API keys are often long hex text
TOKEN = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}')
COMPONENT = re.compile(r'[a-z][a-z0-9_]{0,63}')
LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._:+-]{0,63}')
REVIEW_CONFLICT = 'review-model-override-conflict'
REVIEW_UNVERIFIED = 'review-model-setting-unverified'
REVIEW_INVALID = 'review-config-value-invalid'
REVIEW_UNRESOLVED = 'review-model-setting-unresolved'
REVIEW_SYSTEM = 'review-system-config-not-read'
REVIEW_HOLDS = (REVIEW_CONFLICT, REVIEW_UNVERIFIED, REVIEW_INVALID, REVIEW_UNRESOLVED, REVIEW_SYSTEM)
# Why an adjusted effort differs. A visible cap is binding without a catalog. A catalog basis is
# only as current as the catalog, and a version rule holds only for the client version it names.
CAP_BASES = ('settings-cap', 'settings-cap-and-catalog')
VERSION_RULE = re.compile(r'codex-(\d+\.\d+\.\d+)-rule')
CURRENT = ('current', 'fetched-now')
EXIT = {'READY': 0, 'PLAN_READY': 0, 'INHERIT': 0, 'PASS': 0, 'FAIL': 1, 'INCOMPLETE': 3}

FAILURES = {
    'requested-model-not-effective': 'Another setting wins over the model you asked for. Check the '
                                     'model source above, then change that setting or drop the flag.',
    'requested-effort-not-effective': 'Another setting wins over the effort you asked for. Check the '
                                      'effort source above.',
    'effort-adjusted': 'The client would change the effort you asked for. Choose an effort that the '
                       'model supports.',
    'effort-unsupported': 'The catalog does not list this effort for this model. Choose one of the '
                          'listed efforts.',
    'model-not-allowlisted': 'The availableModels setting excludes this model. Choose an allowed model '
                             'or ask the owner of that setting.',
}
GAPS = {
    'provider-module-unavailable': 'The provider check is missing from this copy. Update the '
                                   'framework installation or use a complete checkout.',
    'provider-inspection-failed': 'The provider check stopped with an error. No conclusion was drawn.',
    'provider-report-invalid': 'The provider check returned unusable or unsafe values, which were '
                               'withheld.',
    'provider-warnings': 'Something in the configuration could change this result.',
    'model-unknown': 'The visible configuration does not settle the model. Name one with --model, or '
                     '--agent-model for an agent.',
    'requested-effort-unknown': 'The effort that would apply is unknown, so the effort you asked for is not '
                                'confirmed.',
    'alias-unresolved': 'This is an alias and its current target is unknown. Pass a full model name to '
                        'check one exact model.',
    'model-control-role-default': 'This surface applies the role default, so an explicit model is not '
                                  'guaranteed to win.',
    'model-control-inherit-only': 'This surface inherits the parent model and ignores an explicit one.',
    'model-control-unknown': 'It is not known whether this surface honors an explicit model.',
    'catalog-unavailable': 'No model catalog was available, so support was not checked. Use --probe '
                           'with --cli, or --catalog.',
    'catalog-not-current': 'The catalog is stored or dated and may be stale. Refresh it before relying '
                           'on it.',
    'catalog-age-unknown': 'The age of the catalog is unknown. Add observed_at to a supplied catalog.',
    'model-unlisted': 'The catalog does not list this model. It may still be accepted, so this is '
                      'unknown rather than unsupported.',
    'model-hidden': 'The catalog lists this model as hidden from the picker. Access for this account '
                    'was not shown.',
    'model-visibility-unknown': 'The catalog names this model without saying whether it is offered, so '
                                'support is unknown.',
    'effort-unsupported-unconfirmed': 'The catalog does not list this effort, but the catalog is not '
                                      'known to be current.',
    'effort-adjusted-unconfirmed': 'The client may change the effort you asked for. That rests on a '
                                   'catalog that is not known to be current, or on a rule seen in '
                                   'another client version. Refresh the catalog or choose a listed effort.',
    'effort-support-unknown': 'The catalog does not say which efforts this model supports.',
}
# Replacement advice for a model whose catalog entry lists no effort, so no level can be chosen.
NO_EFFORT_HELP = {
    'effort-unsupported': 'The catalog lists no effort level for this model, so another level would not help. '
                          'Leave out the effort you asked for, or choose a model that lists effort support. '
                          'If the effort is inherited, take the effort source above to its owner.',
    'effort-adjusted': 'The client would change the effort you asked for, and the catalog lists no effort '
                       'level for this model.',
    'effort-adjusted-unconfirmed': 'The client may change the effort you asked for, and the catalog lists no '
                                   'effort level for this model. That rests on a catalog that is not known to '
                                   'be current, or on a rule seen in another client version. Refresh the catalog.',
}
# A Claude --probe reports the client version only, so it is never offered as a catalog source.
CLAUDE_GAPS = {
    'catalog-unavailable': 'No model catalog was available, so support was not checked. Supply Agent SDK '
                           'model metadata with --catalog.',
}
NOTES = {
    'inherited': 'This is inherited configuration, not a verified choice.',
    'upgrade-offered': 'The catalog suggests moving to another model. The configured model is still '
                       'listed, so moving is your decision.',
    'not-catalog-default': 'The configured model differs from the catalog default. That alone does not '
                           'make it outdated.',
    'main-model-not-agent': 'The --model value sets the main session. Use --agent-model for the agent.',
    'main-effort-not-agent': 'The --effort value sets the main session and was not used here. Use '
                             '--agent-effort for the agent.',
    'review-model-not-used': 'The --review-model value was not used. It applies only to native Codex '
                             'review (--surface codex-review). Use --model for this surface.',
    'session-model-differs': 'The active session model differs from the model this run would request.',
    'fallback-configured': 'A fallback is configured, so another model may answer.',
    'client-adjusts-effort': 'The client would adjust the configured effort.',
    'client-may-adjust-effort': 'The client may adjust the configured effort. This is inferred and was '
                                'not confirmed for this client version or catalog.',
    'controller-policy-separate': 'The persistent controller applies a model policy only after a '
                                  'separate owner opt-in. This check does not read or change it.',
}
# Provider warnings that name a fixed visibility limit, or that another finding already covers.
# Any code that is not known here blocks READY.
INFORMATIONAL = frozenset((
    'managed-settings-unobserved', 'launch-flags-unobserved', 'account-access-unobserved',
    'automatic-fallback-possible', 'access-fallback-possible', 'fallback-chain-configured',
    'fallback-scope-conflict', 'fallback-invalid', 'fallback-entry-dropped', 'client-version-unknown',
    'ancestor-settings-not-applied', 'session-model-not-inherited', 'controller-flags-checked-separately',
    'alias-resolution-unknown', 'alias-follows-parent-model', 'default-model-account-dependent', 'catalog-missing', 'catalog-rows-skipped',
    'effort-support-unknown', 'effort-adjusted', 'effort-unsupported', 'effort-setting-may-not-persist', 'effort-auto',
    'effort-request-overridden', 'model-not-in-allowlist', 'subagent-model-forced', 'fork-ignores-model',
    'fork-ignores-effort', 'fork-ignores-request', 'review-model-overrides-main-model',
    'review-model-not-used-by-exec', 'project-provider-settings-ignored', 'project-config-untrusted-ignored',
    'effort-adjustment-inferred', 'agent-model-overrides-request', 'agent-effort-overrides-request'))
# These concern an agent definition or parent session that a complete per-call choice replaces.
PER_CALL_COVERED = frozenset(('session-model-unobserved', 'agent-not-named',
                              'agent-flag-and-plugin-layers-unobserved'))
WARNING_HELP = {
    'config-dir-missing': 'The configuration folder does not exist. Check --config-dir.',
    'cwd-missing': 'The project folder does not exist. Check --cwd.',
    'config-value-invalid': 'A configured value is not a plain name and was withheld. Correct it.',
    'model-value-withheld': 'A configured model is not a plain name and was withheld. Correct it.',
    'user-config-unreadable': 'The user configuration could not be read. Repair the file.',
    'settings-user-unreadable': 'The user settings could not be read. Repair the file.',
    'project-config-trust-unknown': 'Project settings apply only after you trust the project.',
    'workspace-trust-unobserved': 'Project settings apply only after you trust the workspace.',
    'system-config-not-read': 'System configuration exists. Use --probe with --cli to include it.',
    'probe-request-rejected': 'The client refused the metadata request. Check its version and sign-in.',
    'probe-timeout': 'The client did not answer in time.',
    'probe-failed': 'The client did not report a usable version. Check --cli.',
    'parent-session-unknown': 'The parent model is unknown. Name it with --session-model.',
    'session-model-unobserved': 'The parent model is unknown. Name it with --session-model.',
    'session-effort-unknown': 'The effort of the active session is unknown.',
    'per-call-effort-version-unknown': 'Older clients ignore a per-call effort. Use --probe with --cli.',
    'per-call-model-needs-alias': 'A Claude agent call accepts a family alias such as opus.',
    'process-environment-from-active-profile': 'Model variables in this shell belong to another profile. '
                                               'Run from a clean environment.',
    'environment-conflict': 'The shell and the settings disagree about a model variable.',
    'environment-blank-override': 'A blank env entry in the settings hides a value from a lower layer, so the '
                                  'result is unknown. Remove the blank entry or give it a value.',
    'custom-endpoint-configured': 'A custom endpoint is configured, so models may differ.',
    'custom-provider': 'A custom provider is configured, so the catalog may not describe it.',
    'effort-cap-configured': 'A maxEffortLevel setting limits the effort.',
    'effort-capped': 'The maxEffortLevel setting lowers this effort.',
    'effort-cap-uncertain': 'The maxEffortLevel settings disagree or name an unknown level, so the '
                            'effort is not settled.',
}
# Layers that this method cannot see. They are named in text and never block READY on their own.
VISIBILITY = {'managed-settings-unobserved': 'managed device settings',
              'launch-flags-unobserved': 'launch flags',
              'account-access-unobserved': 'account access'}
LIMITATIONS = (
    'No model turn was run. This result is not evidence of which model answers.',
    'A provider can reroute or fall back during a run. Check the finished run with verify.',
    'Catalog order, defaults and upgrades are provider data, not a ranking or proof of the latest model.',
    'A catalog fetched in this call can still come from the client cache.',
    'A supplied catalog is not proven to belong to this account.',
    'READY is not an approved selection and binds no launch. Use select with an owner policy.',
    'Price, quota, billing and account access were not checked.',
)
TEXT_LIMITS = ('Limits: a provider can reroute or fall back, so check the finished run with verify. Account '
               'access, price, quota and billing were not checked.')
# Dated provider notices are data. They never change the result or rank a model.
ADVISORIES = (
    {'code': 'chatgpt-retirement-notice', 'provider': 'codex', 'provider_id': 'openai',
     'auth_class': 'chatgpt', 'models': {'gpt-5.6-sol': 'GPT-6.2 Sol', 'gpt-5.6-terra': 'GPT-6.1 Terra'},
     'retired_for_most_on': '2026-12-02', 'switching_from': '2026-12-23',
     'source': 'https://learn.chatgpt.com/docs/models#GPT-56-sol-and-terra-retirement',
     'text': 'With a ChatGPT sign-in, the provider lists this model as retired for most users on '
             '2026-12-02 and switches affected threads from 2026-12-23. Exceptions include Daybreak Blue '
             'and UAE residency. {candidate} is the named replacement to consider. This does not show '
             'that your setting or thread changed, or that a request would be rejected.'},
)
APPLICABILITY = {'applies': 'applies to this sign-in type',
                 'unverified': 'sign-in type not verified, so this may not apply'}


# ---- validation -------------------------------------------------------------------

def _safe_model(value) -> str:
    inputs._match(value, MODEL_ID, 'model')
    inputs._no_credentials(value, 'model')
    if PRIVATE_MODEL.search(value) or OPAQUE_KEY.search(value):
        raise InputError('schema', 'model has a private or endpoint form')
    return value


def _safe_label(value) -> str:
    inputs._match(value, LABEL, 'label')
    inputs._no_credentials(value, 'label')
    return value


def _token(value) -> str:
    inputs._match(value, TOKEN, 'token')
    inputs._no_credentials(value, 'token')
    if OPAQUE_KEY.search(value):
        raise InputError('schema', 'token has a private form')
    return value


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
    'allowlisted': lambda value: inputs._bool(value, 'allowlisted'),
    'adjusted_effort_basis': _token, 'visibility_limits': lambda value: _items(_token, value),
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
    report['visibility_limits'] = report['visibility_limits'] or []
    return report, is_valid


# ---- preflight decision -----------------------------------------------------------

def provider_options(options: dict) -> dict:
    """Options in the terms of the provider module. For a Codex child its `model` is the spawn request,
    which competes with the agent definition, and the main model is what the child inherits."""
    if options['provider'] != 'codex' or options['surface'] not in AGENT_SURFACES:
        return dict(options)
    return dict(options, model=options['agent_model'], effort=options['agent_effort'], agent_model=None,
                agent_effort=None, session_model=options['session_model'] or options['model'])


def inspect_provider(options: dict) -> tuple[dict, list[str]]:
    """(clean report, gaps). A missing or failing provider module is reported, never hidden."""
    provider = options['provider']
    filename = PROVIDER_MODULES[provider]
    if not (RUNTIME_DIR / filename).is_file():
        return clean_report(None)[0], ['provider-module-unavailable']
    try:
        raw = _load_sibling(f'sdlc_model_check_{provider}', filename).inspect(provider_options(options))
    except Exception:  # the message may hold private data, so only the fixed code is reported
        return clean_report(None)[0], ['provider-inspection-failed']
    report, is_valid = clean_report(raw)
    for key, code in (('config_dir', 'config-dir-missing'), ('cwd', 'cwd-missing')):
        if options[key] and not os.path.isdir(options[key]) and code not in report['warnings']:
            report['warnings'].append(code)
    return report, [] if is_valid else ['provider-report-invalid']


def requested_target(options: dict) -> dict:
    """The explicit model and effort that govern this surface, or None where inherited."""
    if options['surface'] in AGENT_SURFACES:
        return {'model': options['agent_model'], 'effort': options['agent_effort']}
    review_model = options['review_model'] if options['surface'] == 'codex-review' else None
    return {'model': review_model or options['model'], 'effort': options['effort']}


def _is_alias_unresolved(report: dict) -> bool:
    model = report['model']
    return None not in (model, report['alias']) and model.lower().removesuffix('[1m]') == report['alias']


def _is_requested_model(requested: str, report: dict) -> bool:
    """Whether the effective model is the requested one, directly or through its alias."""
    if requested == report['model']:
        return True
    is_long = requested.lower().endswith('[1m]')
    return (requested.lower().removesuffix('[1m]') == report['alias']
            and (not is_long or report['model'].endswith('[1m]')))


def is_informational(code: str, report: dict, is_fetched: bool) -> bool:
    """Whether a provider warning leaves this choice settled. An unknown code never does."""
    if code == 'system-config-not-read':
        return is_fetched  # the client merged its system layers into the answer
    if code == 'provider-alias-may-differ':
        return report['alias'] is None
    if code == 'workspace-trust-unobserved':
        sources = f'{report["model_source"]} {report["effort_source"]}'
        return report['alias'] is None and 'project' not in sources and 'local' not in sources
    if code in PER_CALL_COVERED:
        return report['model_source'] == report['effort_source'] == 'per-call'
    return code in INFORMATIONAL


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
    return 'fetched-now' if is_probed and catalog['source'] in CATALOG_OWNER else 'unknown'


def availability_of(model: str | None, catalog: dict | None) -> str:
    if model is None or catalog is None:
        return 'unknown'
    entry = catalog['models'].get(model)
    if entry is None:
        return 'unlisted'
    return {True: 'hidden', False: 'listed', None: 'visibility-unknown'}[entry['hidden']]


def is_adjustment_confirmed(report: dict, freshness: str) -> bool:
    """Whether the adjusted effort is certain for this client. A visible cap always is. Anything
    inferred needs a current catalog, and a version rule also needs that exact client version."""
    basis = report['adjusted_effort_basis']
    if basis in CAP_BASES:
        return True
    rule = VERSION_RULE.fullmatch(basis or '')
    return freshness in CURRENT and (rule is None or rule[1] == report['client_version'])


def visibility_limits(report: dict) -> list[str]:
    """Codes of the layers this result could not see, from either provider, without repeats."""
    return list(dict.fromkeys(code for code in report['visibility_limits'] + report['warnings']
                              if code in VISIBILITY))


def is_effort_unknown(effort: str | None, source: str | None, warnings: list) -> bool:
    """Whether a missing effort is unknown, rather than a known automatic level or model default."""
    if effort is not None:
        return False
    if source in (None, 'unknown'):
        return True
    return source != 'model-default' and 'effort-auto' not in warnings


def _request_findings(options: dict, requested: dict, report: dict,
                      freshness: str) -> tuple[list, list, list]:
    failures, gaps, notes = [], [], []
    model, effort = requested['model'], requested['effort']
    if model is None:
        notes.append('inherited')
        if options['surface'] in AGENT_SURFACES and options['model']:
            notes.append('main-model-not-agent')
    else:
        if report['model'] is not None and not _is_requested_model(model, report):
            failures.append('requested-model-not-effective')
        if report['control'] != 'per-invocation':
            gaps.append(f'model-control-{report["control"]}')
    is_automatic = effort == 'auto' and report['effort'] is None and 'effort-auto' in report['warnings']
    if effort is not None and is_effort_unknown(report['effort'], report['effort_source'], report['warnings']):
        gaps.append('requested-effort-unknown')
    elif effort is not None and effort != report['effort'] and not is_automatic:
        failures.append('requested-effort-not-effective')
    if report['allowlisted'] is False:
        failures.append('model-not-allowlisted')
    if _is_alias_unresolved(report):
        gaps.append('alias-unresolved')
    if options['effort'] and options['provider'] == 'codex' and options['surface'] in AGENT_SURFACES:
        notes.append('main-effort-not-agent')
    if options['review_model'] and options['surface'] != 'codex-review':
        notes.append('review-model-not-used')
    if report['adjusted_effort'] not in (None, report['effort']):
        is_confirmed = is_adjustment_confirmed(report, freshness)
        if effort is None:
            notes.append('client-adjusts-effort' if is_confirmed else 'client-may-adjust-effort')
        elif is_confirmed:
            failures.append('effort-adjusted')
        else:
            gaps.append('effort-adjusted-unconfirmed')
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
    if availability in ('unlisted', 'hidden', 'visibility-unknown'):
        gaps.append(f'model-{availability}')
    if availability in ('unknown', 'unlisted'):
        return failures, gaps, notes
    entry = catalog['models'][model]
    if entry['upgrade'] not in (None, model):
        notes.append('upgrade-offered')
    elif catalog['default'] not in (None, model):
        notes.append('not-catalog-default')
    effort = report['adjusted_effort'] or report['effort']  # an adjustment is reported on its own
    if effort is not None:
        if entry['efforts'] is None:
            gaps.append('effort-support-unknown')
        elif effort not in entry['efforts']:
            if freshness in CURRENT:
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
        candidate = notice['models'][report['model']]
        found.append({'code': notice['code'], 'source': notice['source'], 'candidate': candidate,
                      'text': notice['text'].format(candidate=candidate),
                      'retired_for_most_on': notice['retired_for_most_on'],
                      'switching_from': notice['switching_from'],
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
    failures, more_gaps, notes = _request_findings(options, requested, report, freshness)
    catalog_failures, catalog_gaps, catalog_notes = _catalog_findings(report, freshness)
    failures += catalog_failures
    gaps += more_gaps + catalog_gaps
    is_fetched = freshness == 'fetched-now'
    blocking = [code for code in report['warnings'] if not is_informational(code, report, is_fetched)]
    if blocking:
        gaps.append('provider-warnings')
    effective_keys = ('model', 'model_source', 'effort', 'effort_source', 'adjusted_effort',
                      'adjusted_effort_basis', 'alias', 'configured_model', 'review_model', 'agent_model',
                      'control')
    is_adjusted = report['adjusted_effort'] not in (None, report['effort'])
    return {
        'schema': CHECK_SCHEMA, 'result': 'FAIL' if failures else 'INCOMPLETE' if gaps else 'READY',
        'reasons': failures + gaps, 'notes': notes + catalog_notes,
        'mode': 'inherited' if requested['model'] is None else 'requested',
        'executed': False, 'verified': False, 'provider': options['provider'],
        'surface': options['surface'], 'role': options['role'],
        'requested': dict(requested, session_model=options['session_model']),
        'effective': {key: report[key] for key in effective_keys},
        'availability': availability_of(report['model'], catalog),
        'catalog': None if catalog is None else dict(catalog, freshness=freshness, may_be_cached=is_fetched),
        'fallback': report['fallback'], 'advisories': advisories_for(options['provider'], report),
        'adjustment_confirmed': is_adjustment_confirmed(report, freshness) if is_adjusted else None,
        'provider_warnings': report['warnings'], 'blocking_warnings': blocking,
        'visibility_limits': visibility_limits(report),
        'provider_id': report['provider_id'], 'auth_class': report['auth_class'],
        'client_version': report['client_version'],
        'config_digest': report['config_digest'], 'limitations': list(LIMITATIONS)}


def _catalog_lines(record: dict) -> list[str]:
    catalog = record['catalog']
    if catalog is None:
        return ['  Catalog: not available']
    cache = ' (the client may answer from its own cache)' if catalog['may_be_cached'] else ''
    lines = [f'  Catalog: {catalog["source"]}, freshness {catalog["freshness"]}{cache}',
             f'  This model in the catalog: {record["availability"]}']
    if catalog['default']:
        lines.append(f'  Catalog default: {catalog["default"]} (not necessarily the latest)')
    entry = catalog['models'].get(record['effective']['model'])
    if entry and entry['efforts'] is not None:
        lines.append(f'  Supported efforts: {", ".join(entry["efforts"]) or "none listed"}')
    if entry and entry['upgrade']:
        lines.append(f'  Offered upgrade: {entry["upgrade"]}')
    return lines


def _reason_lines(record: dict) -> list[str]:
    texts = {**FAILURES, **GAPS, **(CLAUDE_GAPS if record['provider'] == 'claude' else {})}
    models = record['catalog']['models'] if record['catalog'] else {}
    if models.get(record['effective']['model'], {}).get('efforts') == []:
        texts.update(NO_EFFORT_HELP)
    lines = [f'  - {texts[code]} [{code}]' for code in record['reasons']]
    return lines + [f'    - {WARNING_HELP.get(code, "See the provider configuration.")} [{code}]'
                    for code in record['blocking_warnings']]


def _adjustment_label(record: dict) -> str:
    """Why the effort would change and whether that is certain here. Only fixed text and a version."""
    basis = record['effective']['adjusted_effort_basis']
    rule = VERSION_RULE.fullmatch(basis or '')
    if basis in CAP_BASES:
        return ' (capped by maxEffortLevel)'
    if rule:
        seen = f'rule seen in Codex {rule[1]}'
        return f' ({seen})' if record['adjustment_confirmed'] else f' ({seen}, not confirmed for this client)'
    if record['adjustment_confirmed']:
        return ' (inferred from the catalog)'
    return ' (not confirmed, inferred from a catalog that is not known to be current)'


def _configuration_lines(record: dict) -> list[str]:
    effective, warnings = record['effective'], record['provider_warnings']
    is_unknown = is_effort_unknown(effective['effort'], effective['effort_source'], warnings)
    lines = ['Configuration (what the run would request)',
             f'  Run: {record["provider"]} through {record["surface"]}, role {record["role"]}',
             f'  Model: {effective["model"] or "unknown"} (from {effective["model_source"] or "unknown source"})',
             f'  Effort: {effective["effort"] or ("unknown" if is_unknown else "native default")} '
             f'(from {effective["effort_source"] or "unknown source"})']
    lines += [f'  You asked for {key}: {record["requested"][key]}' for key in ('model', 'effort')
              if record['requested'][key]]
    if effective['alias'] and not _is_alias_unresolved(effective):
        target = ('follows the model of the parent session' if 'alias-follows-parent-model' in warnings
                  else 'is pinned to this model')
        lines.append(f'  Alias: {effective["alias"]} {target}')
    if effective['adjusted_effort'] not in (None, effective['effort']):
        lines.append(f'  Effort after client adjustment: {effective["adjusted_effort"]}{_adjustment_label(record)}')
    if record['fallback']:
        lines.append(f'  Configured fallback: {", ".join(record["fallback"])}')
    else:
        lines.append('  Fallback: none seen in the configuration, which does not rule one out')
    return lines


def render_check(record: dict) -> str:
    lines = [f'Model preflight: {record["result"]} (no model turn was run)']
    if record['result'] == 'READY':
        lines.append('  The visible configuration and catalog agree. This is not proof of access or use.')
    lines += _configuration_lines(record)
    lines += ['Evidence (what was checked)', f'  Client version: {record["client_version"] or "not known"}',
              *_catalog_lines(record)]
    if record['visibility_limits']:
        unseen = ', '.join(VISIBILITY[code] for code in record['visibility_limits'])
        lines.append(f'  Not visible from here: {unseen}')
    if record['reasons']:
        lines += ['Needs attention:', *_reason_lines(record)]
    if record['notes'] or record['advisories']:
        lines.append('Good to know:')
        lines += [f'  - {NOTES[code]}' for code in record['notes']]
        lines += [f'  - {notice["text"]} ({APPLICABILITY[notice["applicability"]]}) {notice["source"]}'
                  for notice in record['advisories']]
    lines.append(TEXT_LIMITS)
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


def _checked(validator, value, default=None):
    """The validated value, or the default when it is absent or unsafe to repeat."""
    try:
        return default if value is None else validator(value)
    except InputError:
        return default


def summarize_status(current: dict) -> dict:
    """The state, version, reason codes of an unusable policy and the digest of this host.
    Routes, paths and approvals stay out of this summary."""
    state = current.get('state')
    version = current.get('version')
    state = state if state in ('missing', 'invalid', 'inactive', 'active') else 'invalid'
    reasons = _checked(lambda value: _items(_token, value), current.get('reasons'), [])
    return {'schema': STATUS_SCHEMA, 'state': state,
            'version': version if type(version) is int else None,
            'handled_by': 'model_policy.py' if version == 1 else 'model_routing.py',
            'reasons': reasons if state == 'invalid' else [],
            'machine_sha256': _checked(_digest, current.get('machine_sha256'))}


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
    if 'policy-host-mismatch' in record['reasons']:
        lines.append('  It was activated for another machine or user, so it selects nothing here. Its owner '
                     'must activate it for this host.')
    if record['machine_sha256']:
        lines += [f'  machine_sha256 of this host and user: {record["machine_sha256"]}',
                  '  A version 2 activation names this value. Showing it activates nothing.']
    lines.append('  Status does not check a model. Use check for that.')
    return '\n'.join(lines)


def build_scope(raw) -> dict:
    """Validated digests only. Anything else from the router is reported as unknown."""
    unknown = {'schema': SCOPE_SCHEMA, 'state': 'unknown', 'scope_sha256': None, 'components': None,
               'executed': False, 'limitations': [
                   'These digests describe local files and this host. They prove no account, billing or model.']}
    components = raw.get('components') if type(raw) is dict and raw.get('state') == 'ok' else None
    if type(components) is not dict:
        return unknown
    try:
        return dict(unknown, state='ok', scope_sha256=_digest(raw.get('scope_sha256')), components={
            inputs._match(name, COMPONENT, 'component'): _digest(value) for name, value in components.items()})
    except InputError:
        return unknown


def render_scope(record: dict) -> str:
    if record['state'] != 'ok':
        return ('Model scope: unknown (the client was not run)\n'
                '  A digest could not be computed. Check that --cwd is a folder and that the client and '
                'settings files are readable.')
    lines = ['Model scope: ok (the client was not run)', f'  scope_sha256: {record["scope_sha256"]}',
             *(f'  {name}: {value}' for name, value in record['components'].items()),
             '  Next, check the profile yourself and copy scope_sha256 and executable_sha256 into its version '
             '2 evidence file. A changed client, setting, profile or host needs new ones.',
             '  machine_sha256 is the value a version 2 policy activation names for this host and user.',
             *(f'  {text}' for text in record['limitations'])]
    return '\n'.join(lines)


def _candidate_reasons(selection: dict) -> list[str]:
    """Distinct reason codes of the candidates that were passed over, without owner labels."""
    return sorted({reason for item in selection.get('considered') or [] for reason in item['reasons']})


def build_preview(selection: dict, current: dict) -> dict:
    selected = selection.get('selected')
    decision = selection.get('decision')
    if decision not in ('PLAN_READY', 'INHERIT') or (decision == 'PLAN_READY' and type(selected) is not dict):
        decision = 'INCOMPLETE'
    summary = summarize_status(current)
    return {'schema': PREVIEW_SCHEMA, 'decision': decision, 'reasons': list(selection.get('reasons') or []),
            'candidate_reasons': _candidate_reasons(selection),
            'selected': {key: selected.get(key) for key in ('provider', 'model', 'effort', 'fallback')}
            if decision == 'PLAN_READY' else None,
            'policy_state': summary['state'], 'policy_version': summary['version'],
            'handled_by': summary['handled_by'], 'executed': False}


REASON_HELP = {
    'evidence-scope-mismatch': 'The client, settings, profile or host changed. Use {invocation} scope, then renew '
                               'the evidence file.',
    'client-executable-changed': 'The client file changed after the evidence was recorded. Use {invocation} '
                                 'scope, then renew the evidence file.',
    'policy-host-mismatch': 'The policy was activated for another machine or user. Its owner must activate it '
                            'for this host. {invocation} status shows the machine_sha256 to name.',
    REVIEW_CONFLICT: 'This profile sets another review_model, which native Codex review uses first. Its owner '
                     'must remove or align that setting, then renew the evidence file.',
    REVIEW_UNVERIFIED: 'A named Codex profile sets review_model, and this check cannot compare it with the '
                       'plan. Native Codex review would use that setting first. Its owner must remove or '
                       'align it, then renew the evidence file.',
    REVIEW_INVALID: 'A model setting of this Codex profile or project is not a plain name, so the model that '
                    'native Codex review would use is unknown. Its owner must correct it, then renew the '
                    'evidence file.',
    REVIEW_UNRESOLVED: 'The model that native Codex review would use could not be settled. The project may not '
                       'be trusted yet, a setting may be unreadable or withheld, or the provider check did not '
                       'complete. Use {invocation} check --surface codex-review with the same --config-dir and '
                       '--cwd to see why. Correct the cause, then renew the evidence file.',
    REVIEW_SYSTEM: 'System Codex configuration exists on this host and was not read. It may set another '
                   'review_model, so this selection stays on hold while that file is present. Use {invocation} '
                   'check --surface codex-review --probe --cli with the absolute client path and the same '
                   '--config-dir and --cwd to see the effective review model. That check does not release the '
                   'hold. Take the result to the administrator of this host.',
}


def review_override(helper, record: dict, request_path) -> str | None:
    """The reason native Codex review cannot be bound to the selected model, or None. A nonempty
    review_model setting of the requested profile and project that differs is a conflict. One that
    cannot be compared, an unusable configured value or an incomplete inspection is unresolved.
    So is a system file, which is noticed but never read and can set review_model on its own.
    Only local settings are read and the client is never run, so a missing catalog is expected."""
    request, selected = record.get('request'), record.get('selected')
    is_native_review = (record.get('decision') == 'PLAN_READY' and type(request) is dict
                        and type(selected) is dict and request.get('surface') == 'codex-review')
    if not is_native_review:
        return None
    declared, _ = helper.legacy._read_private_json(request_path, 'request', helper.validate_request)
    options = dict.fromkeys(('catalog', 'cli', 'session_model', 'review_model', 'agent', 'agent_model',
                             'agent_effort'))
    options.update(provider='codex', surface='codex-review', role=declared['role'], home=str(Path.home()),
                   cwd=declared['scope']['cwd'], config_dir=declared['scope']['config_dir'], probe=False,
                   model=selected['model'], effort=selected['effort'])
    report, gaps = inspect_provider(options)
    if report['review_model'] not in (None, selected['model']):
        return REVIEW_CONFLICT
    if 'profile-review-model-unverified' in report['warnings']:
        return REVIEW_UNVERIFIED
    if 'config-value-invalid' in report['warnings']:
        return REVIEW_INVALID
    # The plan was passed as the main model, so any other answer is a review setting without a value.
    if gaps or report['model'] != selected['model']:
        return REVIEW_UNRESOLVED
    return REVIEW_SYSTEM if 'system-config-not-read' in report['warnings'] else None


def refuse_selection(record: dict, reason: str) -> dict:
    """The same record without a plan. Nothing in it can bind or verify a run."""
    refused = {key: value for key, value in record.items() if key != 'binding'}
    refused.update(decision='INCOMPLETE', reasons=[reason], selected=None, digests=None)
    return refused


def launch_guidance(record: dict, invocation: str) -> list[str]:
    """Plain instructions for an enforceable plan. They are text for a person, never a command."""
    binding, request = record.get('binding'), record.get('request')
    if record.get('decision') != 'PLAN_READY' or type(binding) is not dict or type(request) is not dict:
        return []
    try:
        model, effort = _safe_model(binding.get('model')), _optional(_token, binding.get('effort'))
        surface = inputs._enum(request.get('surface'), tuple(SURFACES), 'surface')
        provider = inputs._enum(request.get('provider'), tuple(inputs.DEFAULT_CONFIG), 'provider')
    except InputError:
        return []
    selector = inputs.DEFAULT_CONFIG[provider][0]
    profile = (f'The session that starts the agent must already run with {selector} set to'
               if surface in AGENT_SURFACES else f'For that run, set {selector} to')
    target = 'as the review model' if surface == 'codex-review' else 'as its model'
    claim = ('PASS needs the served model to be observed' if binding.get('proof') == 'served'
             else 'PASS claims the request only, never the served model')
    return [f'To apply this plan, start the run yourself through {surface} and request {model} {target}, '
            f'with {"effort " + effort if effort else "the native default effort"}.',
            f'{profile} the exact config_dir declared in the request. Another profile is not covered by this plan.',
            f'Afterwards use {invocation} verify with this record, the same request and the same evidence. '
            f'{claim}.']


def render_preview(record: dict, invocation: str) -> str:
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
    if record['candidate_reasons']:
        lines.append(f'  Candidates passed over because: {", ".join(record["candidate_reasons"])}')
    lines += [f'  {text.format(invocation=invocation)}' for code, text in REASON_HELP.items()
              if code in record['reasons']]
    if record['policy_version'] == 1:
        lines.append('  This is a version 1 policy, handled by model_policy.py.')
    return '\n'.join(lines)


# ---- CLI --------------------------------------------------------------------------

class Parser(argparse.ArgumentParser):
    def error(self, message):
        if message.startswith('unrecognized arguments'):  # the values could be private
            message = 'an option or value is not recognized here and is not repeated in this message'
        message = re.sub(r'invalid choice: .*?(?= \(choose from|$)', 'invalid choice', message, flags=re.DOTALL)
        message = re.sub(r'ignored explicit argument .*', 'this option takes no value', message, flags=re.DOTALL)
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
PROFILE_ARGUMENT = _argument(lambda value: inputs._match(value, inputs.SAFE_ID, 'profile'),
                             'a plain profile name')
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
    check.add_argument('--review-model', type=MODEL_ARGUMENT, help='explicit model for native Codex review only')
    check.add_argument('--agent', type=AGENT_ARGUMENT, help='agent name')
    check.add_argument('--agent-model', type=MODEL_ARGUMENT, help='explicit model for the agent')
    check.add_argument('--agent-effort', type=EFFORT_ARGUMENT, help='explicit effort for the agent')
    check.add_argument('--config-dir', type=PATH_ARGUMENT, help='one provider configuration folder to read')
    check.add_argument('--cwd', type=PATH_ARGUMENT, help='project folder of the run (default this folder)')
    check.add_argument('--catalog', type=PATH_ARGUMENT, metavar='FILE',
                       help='private JSON model catalog (mode 0600), optionally with observed_at')
    check.add_argument('--probe', action='store_true',
                       help='also ask the CLI named by --cli for metadata, without a model turn. Codex '
                            'returns its configuration and catalog, Claude only its version')
    check.add_argument('--cli', type=CLI_ARGUMENT, metavar='ABSOLUTE_PATH',
                       help='trusted provider CLI for --probe (PATH is never searched)')
    check.add_argument('--json', action='store_true', help='print stable JSON')


def _add_scope(commands) -> None:
    scope = commands.add_parser(
        'scope', allow_abbrev=False, help='show host digests for strict version 2 evidence',
        description='Show the digests that tie version 2 evidence to one client, profile, project and host. '
                    'The client is hashed and never run. Every input is required, so no profile is assumed '
                    'from the environment. No path or setting is printed.')
    scope.add_argument('--provider', required=True, choices=tuple(PROVIDER_MODULES))
    scope.add_argument('--profile-id', required=True, type=PROFILE_ARGUMENT, help='your plain name for the profile')
    scope.add_argument('--config-dir', required=True, type=PATH_ARGUMENT, help='configuration folder of the profile')
    scope.add_argument('--cli', required=True, type=CLI_ARGUMENT, metavar='ABSOLUTE_PATH',
                       help='provider client to hash')
    scope.add_argument('--cwd', required=True, type=PATH_ARGUMENT, help='project folder of the run')
    scope.add_argument('--json', action='store_true', help='print stable JSON')


def build_parser(invocation: str = 'model_check.py') -> argparse.ArgumentParser:
    parser = Parser(prog=invocation, description=__doc__, allow_abbrev=False,
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command')
    _add_check(commands)
    _add_scope(commands)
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
    if provider == 'codex' and args.probe and args.catalog:
        parser.error('choose one catalog source for Codex, either --probe or --catalog')
    role = args.role or ('review' if args.surface == 'codex-review' else DEFAULT_ROLE[provider])
    is_codex_review = provider == 'codex' and (role == 'review' or args.review_model is not None)
    surface = args.surface or ('codex-review' if is_codex_review else f'{provider}-cli')
    if args.review_model and provider != 'codex':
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


def _run_scope(args) -> int:
    record = build_scope(_routing().scope(provider=args.provider, profile_id=args.profile_id,
                                          config_dir=args.config_dir, executable=args.cli, cwd=args.cwd))
    _print_json(record) if args.json else print(render_scope(record))
    return 0 if record['state'] == 'ok' else EXIT['INCOMPLETE']


def _run_policy(args, invocation: str) -> int:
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
        override = None if current.get('version') == 1 else review_override(helper, record, args.request)
        if override is not None:
            record = refuse_selection(record, override)
        if args.command == 'preview':
            preview = build_preview(record, current)
            _print_json(preview) if args.json else print(render_preview(preview, invocation))
            return EXIT[preview['decision']]
        code = EXIT.get(record.get('decision'), EXIT['INCOMPLETE'])
        sys.stderr.write('This is a plan to keep. Nothing was run.\n')
        if record.get('mode') == 'preview':
            sys.stderr.write('The request is preview only, so this record cannot bind or verify a run.\n')
        sys.stderr.write(''.join(f'{REASON_HELP[code].format(invocation=invocation)}\n' for code in REVIEW_HOLDS
                                 if code in (record.get('reasons') or [])))
        sys.stderr.write(''.join(f'{line}\n' for line in launch_guidance(record, invocation)))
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
        return _run_scope(args) if args.command == 'scope' else _run_policy(args, invocation)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    except Exception as exc:  # the message may hold a private path, so only its type is shown
        sys.stderr.write(f'The models command could not complete ({type(exc).__name__}). '
                         'The result is INCOMPLETE and no model turn was run.\n')
        return EXIT['INCOMPLETE']


if __name__ == '__main__':
    raise SystemExit(main())
