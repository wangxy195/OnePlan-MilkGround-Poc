"""Transactional three-way reconciliation, followed by native engine checks."""
from collections import Counter
from copy import deepcopy

from django.db import transaction, connection

from platform_core import models as m
from platform_core.services import plan_engine as plan, transfer_engine as cold
from .team_data import (TABLES, MASTER, FIELDS, PRESETS, digest, empty, encode,
                        index, require, scope, snapshot)


def project(rows, fields):
    return digest(sorted(encode([r[f] for f in fields.split()]) for r in rows))


def calculate(dv, rebuild):
    summary = {'unit': 'BOX'}
    if dv.scenario.chain == 'A':
        runs = []
        for kind in ('S&OP', 'MPS', '日计划'):
            if rebuild:
                run, _ = plan.run_plan(kind, data_version=dv,
                                       source_run=runs[1] if kind == '日计划' else None)
                require(run == plan.latest_run(dv, kind), f'{dv.code} 当前批次不匹配')
            else:
                run = plan.latest_run(dv, kind)
            require(run and not plan.is_stale(run), f'{dv.code} {kind} 无有效结果')
            runs.append(run)
        sop, mps, daily = runs
        require(daily.source_run_id == mps.pk and sop.selected_demand_version_id ==
                mps.selected_demand_version_id, '上下游结果不一致')
        summary.update(sop=sop.result['raw'], mps=mps.result['raw'],
                       daily=daily.result['reconciliation']['demand_scope'],
                       detail=project(daily.result['gross_fulfillment'],
                                      'sku_code node_code due_time demand_qty on_time_qty delayed_qty unmet_qty'))
    else:
        if rebuild:
            run, _ = cold.run_transfer(data_version=dv)
            require(run == cold.latest_transfer_run(dv), f'{dv.code} 当前调拨批次不匹配')
        else:
            run = cold.latest_transfer_run(dv)
        require(run and not cold.is_transfer_stale(run), f'{dv.code} 无有效调拨结果')
        summary.update(transfer=run.result['reconciliation'], weight='KG', volume='M3',
                       detail=project(run.result['suggestions'],
                                      'zone_code sku_code batch_no source_code trip_code second_trip_code '
                                      'due_time arrival_time qty weight_kg volume_m3'))
    return summary


def changes(old, local, incoming):
    for n in TABLES:
        for k in sorted(old[n].keys() | incoming[n].keys()):
            base, here, there = (d[n].get(k) for d in (old, local, incoming))
            if here == there:
                continue
            if here != base:
                op = 'local' if there == base else 'conflict'
            else:
                op = 'delete' if there is None else ('update' if here else 'add')
            yield n, k, op


def order(k):
    code = k.split('/')[0]
    return (PRESETS.index(code) if code in PRESETS else len(PRESETS), k)


def apply_rows(data, objects, actions):
    touched = set()
    for n in TABLES:
        pending = sorted([k for (name, k), op in actions.items() if name == n and op != 'delete'], key=order)
        while pending:
            remaining = []
            for k in pending:
                row = data[n][k]
                obj = objects[n].get(k) or TABLES[n]()
                for f in FIELDS[n]:
                    val = row[f.name]
                    if f.is_relation and val is not None:
                        val = objects[f.related_model.__name__].get(val)
                        if val is None:
                            break
                    setattr(obj, f.name, val)
                else:
                    obj.full_clean(validate_unique=False, validate_constraints=False)
                    obj.save()
                    objects[n][k] = obj
                    touched.add(scope(n, k))
                    continue
                remaining.append(k)
            require(len(remaining) < len(pending), f'{n} 缺依赖或循环引用')
            pending = remaining
    for n in reversed(TABLES):
        for (name, k), op in actions.items():
            if n == name and op == 'delete':
                obj = objects[n][k]
                require(n not in MASTER + ['DataVersion', 'Scenario'] and
                        not any(r.related_model.objects.filter(**{r.field.name: obj}).exists()
                                for r in obj._meta.related_objects), f'{n} 禁止级联删除或删除主数据')
                obj.delete()
                touched.add(scope(n, k))
    connection.check_constraints()
    return touched


def rebuild(data):
    objects = empty()
    apply_rows(data, objects, {(n, k): 'add' for n in TABLES for k in data[n]})
    require(snapshot(data['DataVersion'])[0] == data, '字段类型或精度不一致')
    return {k: calculate(v, True) for k, v in objects['DataVersion'].items()}


@transaction.atomic
def sync(data, meta, expected, mode, resolution=None, delete=False, backup=None):
    state = (m.SharedBaseline.objects.filter(pk=1).first()
             if m.SharedBaseline._meta.db_table in connection.introspection.table_names() else None)
    old = state.hashes if state else empty()
    incoming = index(data)
    version = meta['dataset']
    print('本地', state.version if state else '未接管', '共享', version, '输入', sum(meta['rows'].values()))
    if state:
        require(tuple(map(int, version.split('.'))) >= tuple(map(int, state.version.split('.'))),
                '拒绝回退共享版本')
        require(version != state.version or state.checksum == digest(meta), '同版本内容已改变，请升版')
    existing = set(old['DataVersion']) | set(data['DataVersion'])
    local, objects = snapshot(existing)
    here = index(local)
    delta = list(changes(old, here, incoming))
    # Extra local input rows are never implicitly deleted or claimed by Git.
    for n in TABLES:
        for k in sorted(here[n].keys() - incoming[n].keys() - old[n].keys()):
            delta.append((n, k, 'local'))
    print('变更', dict(Counter(op for _, _, op in delta)), '依赖', len(meta['rows']), '类，外键闭合')
    actions, unresolved, diverged = {}, [], set()
    baseline = deepcopy(incoming)
    for n, k, op in delta:
        if mode == 'preview' or op != 'add':
            deps = [f.name + '=' + str(data[n][k][f.name]) for f in FIELDS[n]
                    if f.is_relation and k in data[n] and data[n][k][f.name] is not None]
            print(op, n, k, *deps if mode == 'preview' else [])
        if op == 'delete' and resolution == 'local':
            op = 'local'
        if op == 'conflict' and resolution == 'shared':
            op = 'delete' if k not in data[n] else 'update' if k in local[n] else 'add'
        if op == 'local' or (op == 'conflict' and resolution == 'local'):
            diverged.add(scope(n, k))
        elif op == 'conflict' or (op == 'delete' and not delete):
            unresolved.append((n, k))
            diverged.add(scope(n, k))
            if k in old[n]:
                baseline[n][k] = old[n][k]
            else:
                baseline[n].pop(k, None)
        else:
            actions[n, k] = op
    if mode == 'preview':
        return
    if mode == 'check':
        require(not delta, '输入有差异，请预览')
    if mode == 'startup':
        require(not any(op in ('update', 'delete') for op in actions.values()),
                '有共享更新，请先 --preview，再显式 --sync')
    if actions and any(local.values()) and mode != 'check':
        backup()
    changed = apply_rows(data, objects, actions)
    actual = index(snapshot(existing)[0])
    for n, k in actions:
        require(actual[n].get(k) == incoming[n].get(k), f'{n} 保存后精度或字段不一致')
    for code in sorted(data['DataVersion'], key=order):
        if code in diverged or '*' in diverged:
            print('保留本地差异，不认证摘要', code)
            if code not in changed and '*' not in changed:
                continue
        dv = objects['DataVersion'].get(code)
        require(dv, '缺少本地场景')
        if code in here['DataVersion'] and code in changed:
            dv.revision += 1
            dv.save(update_fields=['revision'])
        result = calculate(dv, mode != 'check')
        if code not in diverged and '*' not in diverged:
            require(result == expected[code], f'{code} 真实结果与摘要不一致，已回滚')
    if mode != 'check' and (not state or state.hashes != baseline or state.checksum != digest(meta)):
        m.SharedBaseline.objects.update_or_create(pk=1, defaults=dict(
            version=version, checksum=digest(meta), hashes=baseline))
    print('待解决', len(unresolved), '已写入输入', len(actions))
    return len(unresolved)
