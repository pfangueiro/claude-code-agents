#!/usr/bin/env python3
"""Owner opt-in model enforcement of the persistent delivery controller (stdlib only).

Glue between the engine and two trusted siblings. model_routing.py decides from the owner
policy and capability evidence, which it reads again on every call. controller_providers.py
binds the launch and reads the hash-verified native stream. Nothing here launches a process,
chooses a profile or writes the ledger, the owner policy or its evidence.

Contract
    select(request)         None when the pair inherits (policy missing, inactive, version 1 or
                            without a controller opt-in), else the PLAN_READY record. Every
                            other decision raises ModelRefused before an attempt is claimed.
    drift(request, record)  reasons the selection no longer holds, asked just before release.
                            It also covers an opt-in that appeared after an inherited selection.
    verify(launch)          None for an inherited launch, else the judgment of one finished run.
                            PASS needs the retained binding, a successful run and no contradiction.
                            Proof "served" also needs the observed served model. Proof
                            "request" claims "requested" only, never a served model or effort.
    needs_owner(row)        whether a closed strict attempt forbids another launch. A released
                            attempt that is lost, or whose identity is unproven, might have run
                            on another model, so it is never repeated blindly. An opted-in
                            pair therefore gives up the inherited retry: a STOP, timeout, quota
                            or authentication failure of a released attempt ends that task and
                            role in its plan. Reconcile plus readmit applies only when the
                            policy or identity really changed and left the plan stale. In an
                            unchanged context the owner resolves the open effects, resumes and
                            submits a new approved plan with new plan and task ids.

Evidence scope. The engine passes the stable repository checkout it is bound to (never a
value from a plan, a task or a worker). Evidence recorded for that checkout covers a managed
worktree only while its workspace model settings are the same bytes. Evidence recorded for one
exact worktree keeps working, and differing settings need it.

The binding is kept in the ledger launch record under LAUNCH_KEY, so a strict attempt stays
recognizable when its files are damaged. The two JSON files in the attempt directory are
diagnostics. Every decision is recomputed from the binding and the verified stream.
A policy or evidence change after release applies to the next attempt, not to a finished run.
"""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

import controller_process as process
import controller_providers as providers
from controller_engine_io import write_new

routing = providers._load_sibling('sdlc_delivery_model_routing',
                                  Path(__file__).resolve().with_name('model_routing.py'))

LAUNCH_KEY = 'model_binding'
SELECTION_FILE = 'model-selection.json'
VERIFICATION_FILE = 'model-verification.json'
VERIFICATION_SCHEMA = 'sdlc-controller/model-verification/v1'
REFUSED = 'model_selection_refused'
DRIFTED = 'model_selection_drift'
UNVERIFIED = 'model_identity_unverified'
UNRESOLVED = 'model_attempt_unresolved'


class ModelRefused(Exception):
    """No launch may follow the owner policy now. ``reasons`` are fixed routing codes."""

    def __init__(self, reasons):
        super().__init__(', '.join(reasons))
        self.reasons = reasons


def request_for(profile, role, view, repo=None) -> dict:
    """The controller_plan arguments of one dispatch on the profile the engine already chose.
    ``repo`` is the engine's own repository checkout once it confirmed the worktree, else None."""
    binding = view['binding']
    return {'provider': profile['provider'], 'role': role, 'profile_id': profile['id'],
            'config_dir': profile['config_dir'], 'executable': profile['executable'],
            'cwd': binding['workspace']['path'], 'repo': repo, 'task_id': view['id'],
            'source': view['result'] if role == 'review' else binding['execution_base']}


def _reasons(record) -> list:
    """Record reasons, then those of each considered candidate, without candidate names."""
    found = [*record['reasons'], *(reason for item in record['considered'] for reason in item['reasons'])]
    return list(dict.fromkeys(found))


def select(request) -> dict | None:
    record = routing.controller_plan(**request)
    if record['decision'] == 'INHERIT':
        return None
    if record['decision'] != 'PLAN_READY':
        raise ModelRefused(_reasons(record))
    return record


def drift(request, record) -> list:
    if record is not None:
        check = routing.controller_recheck(record['binding'], **request)
        return [] if check['outcome'] == 'PASS' else check['reasons']
    try:
        return [] if select(request) is None else ['controller-opted-in']
    except ModelRefused as err:
        return err.reasons


def retain(attempt, name, record) -> None:
    """Write one diagnostic once. A repeat after a restart keeps the first file."""
    with contextlib.suppress(FileExistsError):
        write_new(os.path.join(attempt, name), (json.dumps(record, sort_keys=True) + '\n').encode())


def _judge(binding, bound, seen) -> tuple[list, list]:
    """(contradictions, gaps) of one run against the binding its launch recorded."""
    model, effort = binding['model'], binding['effort']
    failures = [] if bound == binding else ['model-binding-mismatch']
    if any(name != model for name in seen['executed_models']):
        failures.append('observed-model-mismatch')
    if seen['configured_model'] not in (None, model):
        failures.append('configured-model-mismatch')
    if seen['observed_effort'] not in (None, effort):
        failures.append('observed-effort-mismatch')
    gaps = list(seen['reasons'])
    if binding['proof'] == 'served':
        gaps += [f'observed-{name}-unknown' for name, asked in (('model', model), ('effort', effort))
                 if asked is not None and seen[f'observed_{name}'] is None]
    return failures, gaps


def verify(launch) -> dict | None:
    binding = launch.get(LAUNCH_KEY)
    if binding is None:
        return None
    record = {'schema': VERIFICATION_SCHEMA, 'outcome': 'INCOMPLETE', 'claim': None,
              'reasons': ['model-evidence-unreadable'], 'requested_model': binding['model'],
              'requested_effort': binding['effort'], 'proof': binding['proof'],
              'selection_sha256': binding['selection_sha256'], 'observed_model': None,
              'configured_model': None, 'observed_effort': None}
    try:
        bound = providers.read_model_binding(launch['locator'])
        seen = providers.model_observation(launch['locator'])
    except (process.ProcessError, OSError):
        return record
    failures, gaps = _judge(binding, bound, seen)
    outcome = 'FAIL' if failures else 'INCOMPLETE' if gaps else 'PASS'
    claim = {'served': 'served', 'request': 'requested'}[binding['proof']] if outcome == 'PASS' else None
    return {**record, 'outcome': outcome, 'claim': claim, 'reasons': failures + gaps,
            **{key: seen[key] for key in ('observed_model', 'configured_model', 'observed_effort')}}


def needs_owner(row) -> bool:
    launch = row['launch']
    if (row['state'] != 'finished' or row['outcome'] == 'success' or row['released_at'] is None
            or not isinstance(launch, dict) or launch.get(LAUNCH_KEY) is None):
        return False
    return row['reason'] == 'lost' or verify(launch)['outcome'] != 'PASS'
