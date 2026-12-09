# -*- coding: utf-8 -*-
"""Feature pipeline for the modelling-set comparison, built strictly to
docs/modelling-set-comparison-protocol.md (frozen 2026-11-26, commit 03756ab).

Nothing here chooses anything by looking at the target. Every rule that could be
tuned is written down in the protocol and only read here.

The data is not in this repository. It is read from the project folder and its
SHA-256 is checked against the protocol before anything runs.
"""
import hashlib
import json
import os
import re

import numpy as np
import pandas as pd

ROOT = r'A:/Claude/Liposome AI algorithm-圣草酚'
SET = os.path.join(ROOT, 'LipidLens_建模集_2026-12-09')
V4 = os.path.join(ROOT, 'LipidLens_数据库_第10版_2026-12-09')
PROV = os.path.join(ROOT, 'LipidLens_建模集_2026-11-25')   # Q24 行没有随第 5 版重切，仍在原处

# protocol 1.1, but pointed at database version 10 and the 2026-12-09 modelling set.
# This is a NEW round on NEW data. The earlier rounds' own locked files (database versions 4 and 5,
# the 2026-11-25 and 2026-12-02 sets) are untouched and still match, so rounds four and five
# stay reproducible.
LOCKED = {
    os.path.join(SET, 'modelling_set.csv'):
        '2bc372ae3cd1e063367660377be4657578597d7114769c1abaa0f11fd8800bed',
    os.path.join(V4, 'formulations.csv'):
        '59fa656af27b873ff3ba7407110ab57b197a69bbc7b8964e62684795098aa9c5',
    os.path.join(PROV, 'provisional_q24_mass_converted.csv'):
        '7456d8de7995ba994b92492d31f216d8a82f69aa26f29b988e3fd50cbe71bae6',
    os.path.join(V4, 'payload_structures.csv'):
        '6213635d38bab148d4b0ae79691dcee9c2b0206df1e076f1af95c470bfeab243',
    os.path.join(V4, 'lipid_structures.csv'):
        'faa31d32125afdfecb5f0755a1de1064fbbec61f46adf73802f96b836d724fd9',
}

ORIGINAL_SOURCES = ('LNP_Atlas', 'Luciani', 'PMC_IVR')      # protocol 1.2, arm A
SHIPPABLE = ('public_ok', 'model_ok')                        # protocol 1.2, arm C
SLOTS = ('ionizable', 'helper', 'sterol', 'peg')
SLOT_NAME_COL = {'ionizable': 'ionizable_lipid_name', 'helper': 'helper_lipid_name',
                 'sterol': 'sterol_name', 'peg': 'peg_lipid_name'}
SLOT_PCT_COL = {'ionizable': 'ionizable_lipid_pct', 'helper': 'helper_lipid_pct',
                'sterol': 'sterol_pct', 'peg': 'peg_lipid_pct'}
# frozen evaluation-protocol.md 7.1, the 12 descriptors
DESCRIPTORS = ('MolWt', 'MolLogP', 'TPSA', 'NumHDonors', 'NumHAcceptors', 'NumRotatableBonds',
               'RingCount', 'FractionCSP3', 'NumAromaticRings', 'HeavyAtomCount', 'MolMR', 'BalabanJ')

# protocol 5.1: the 54 raw values of `method` are merged by technique before one-hot.
# The rules look only at the text of the method, never at any target value.
METHOD_RULES = (
    (r'spray', 'spray_drying'),
    (r'dual centrifug', 'dual_centrifugation'),
    (r'3cr|ugi', 'ugi_reaction'),
    (r'direct dissolution|small volume loading', 'direct_dissolution'),
    (r'tff|high pressure|homogeni', 'high_pressure_or_tff'),
    (r'preformed vesicle', 'preformed_vesicle'),
    (r'snalp|two-step ws', 'snalp_like'),
    (r'film', 'film_hydration'),
    (r'high-throughput|hts', 'high_throughput_screen'),
    (r'microfluid|chip|herringbone|micromix', 'microfluidic'),
    (r't-junction|t-mixer|t junction', 't_junction'),
    (r'ethanol|nanoprecipit|precipitation', 'ethanol_injection'),
    (r'pipet|hand mixing|manual mixing|rapid mixing', 'manual_mixing'),
)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def check_locked_files():
    """Protocol 1.1. A changed file means the round is void, so this is a hard stop."""
    out = {}
    for path, want in LOCKED.items():
        got = sha256(path)
        out[os.path.basename(path)] = got
        if got != want:
            raise SystemExit('SHA-256 mismatch, the round is void per protocol 1.1:\n  %s\n  want %s\n  got  %s'
                             % (path, want, got))
    return out


def normalise_doi(s):
    return re.sub(r'^(https?://(dx\.)?doi\.org/|doi:)', '', (s or '').strip().lower())


def merge_method(raw):
    s = (raw or '').strip().lower()
    if not s:
        return 'missing'
    for pattern, label in METHOD_RULES:
        if re.search(pattern, s):
            return label
    return 'other'


def descriptor_table(smiles_list):
    """RDKit descriptors for a list of SMILES. Returns {smiles: {name: value}}."""
    from rdkit import Chem, RDLogger
    from rdkit.Chem import Descriptors, Crippen, Lipinski, GraphDescriptors, rdMolDescriptors
    RDLogger.DisableLog('rdApp.*')
    fn = {
        'MolWt': Descriptors.MolWt, 'MolLogP': Crippen.MolLogP, 'TPSA': rdMolDescriptors.CalcTPSA,
        'NumHDonors': Lipinski.NumHDonors, 'NumHAcceptors': Lipinski.NumHAcceptors,
        'NumRotatableBonds': Lipinski.NumRotatableBonds, 'RingCount': Lipinski.RingCount,
        'FractionCSP3': Lipinski.FractionCSP3, 'NumAromaticRings': Lipinski.NumAromaticRings,
        'HeavyAtomCount': Lipinski.HeavyAtomCount, 'MolMR': Crippen.MolMR,
        'BalabanJ': GraphDescriptors.BalabanJ,
    }
    out, failed = {}, []
    for smi in sorted({s for s in smiles_list if s}):
        mol = Chem.MolFromSmiles(smi)
        if mol is None:
            failed.append(smi)
            continue
        row = {}
        for name in DESCRIPTORS:
            try:
                v = float(fn[name](mol))
                row[name] = v if np.isfinite(v) else np.nan
            except Exception:
                row[name] = np.nan
        out[smi] = row
    return out, failed


# protocol 2.1 and 2.2. The filters are copied from the protocol word for word; nothing else
# is dropped. `log` says whether the target is modelled in log10 space.
TARGETS = {
    # size: non-empty and <= 1000 nm, modelled as log10
    'size': {'column': 'size_nm', 'low': None, 'high': 1000.0, 'log': True, 'unit': 'log10(nm)'},
    # pdi: the protocol excludes the 36 rows above 1 (all Luciani) and says nothing else
    'pdi': {'column': 'pdi', 'low': 0.0, 'high': 1.0, 'log': False, 'unit': 'PDI'},
    # ee: the protocol excludes only the row above 100. Nine rows report exactly 0, which is a
    # failed encapsulation and a real result, so they stay: the protocol does not exclude them.
    'ee': {'column': 'ee_pct', 'low': 0.0, 'high': 100.0, 'log': False, 'unit': '百分点'},
}


def build(verbose=True, target='size'):
    """Returns (frame, X, blocks, report). The frame carries target, group and arm masks."""
    if target not in TARGETS:
        raise SystemExit('unknown target %r, expected one of %s' % (target, sorted(TARGETS)))
    spec = TARGETS[target]
    hashes = check_locked_files()
    m = pd.read_csv(os.path.join(SET, 'modelling_set.csv'), dtype=str, keep_default_na=False)
    lip = pd.read_csv(os.path.join(V4, 'lipid_structures.csv'), dtype=str, keep_default_na=False)
    pay = pd.read_csv(os.path.join(V4, 'payload_structures.csv'), dtype=str, keep_default_na=False)

    # ---- target and row filter (protocol 2.1 for size, 2.2 for pdi and ee) ----
    raw = pd.to_numeric(m[spec['column']], errors='coerce')
    keep = raw.notna() & (raw <= spec['high'])
    if spec['low'] is not None:
        keep &= raw >= spec['low']
    report = {'target': target, 'target_column': spec['column'], 'target_unit': spec['unit'],
              'modelled_in_log10': spec['log'], 'filter_high': spec['high'], 'filter_low': spec['low'],
              'rows_in_set': int(len(m)), 'rows_with_target': int(raw.notna().sum()),
              'rows_dropped_by_filter': int((raw.notna() & ~keep).sum()),
              'rows_dropped_by_source': m[raw.notna() & ~keep].source_dataset.value_counts().to_dict(),
              'rows_in_size_task': int(keep.sum())}
    d = m[keep].reset_index(drop=True).copy()
    vals = pd.to_numeric(d[spec['column']], errors='coerce').values
    y = np.log10(vals) if spec['log'] else vals.astype(float)

    # ---- groups (protocol 3.2) ----
    doi = d.paper_doi.map(normalise_doi)
    group = [doi_i if doi_i else 'no_doi_%s' % key for doi_i, key in zip(doi, d.record_key)]
    report['groups'] = int(pd.Series(group).nunique())
    report['rows_without_doi'] = int((doi == '').sum())

    # ---- arm masks (protocol 1.2) ----
    arm = {'A': d.source_dataset.isin(ORIGINAL_SOURCES).values,
           'B': np.ones(len(d), dtype=bool),
           'C': d.use_class.isin(SHIPPABLE).values}
    report['arm_rows'] = {k: int(v.sum()) for k, v in arm.items()}

    # ---- structures ----
    lip_smiles = dict(zip(lip.name_standard, lip.smiles))
    # protocol 5.1: only payload names PubChem resolved to one compound with nothing to check
    pay_clean = pay[(pay.pubchem_status == 'single_cid') & (pay.check_note == '')]
    pay_smiles = dict(zip(pay_clean.payload_name_in_db, pay_clean.smiles))
    report['payload_names_used'] = int(len(pay_smiles))
    report['payload_names_held_back'] = int(len(pay) - len(pay_smiles))

    slot_smiles = {s: d[SLOT_NAME_COL[s]].map(lambda n: lip_smiles.get(n, '')) for s in SLOTS}
    own = d.payload_smiles.str.strip()
    mapped = d.payload_name.map(lambda n: pay_smiles.get(n, ''))
    payload_smiles = own.where(own != '', mapped)
    report['payload_structure_rows'] = int((payload_smiles != '').sum())
    report['payload_structure_from_own_smiles'] = int((own != '').sum())

    all_smiles = set()
    for s in SLOTS:
        all_smiles |= set(slot_smiles[s])
    all_smiles |= set(payload_smiles)
    desc, failed = descriptor_table(all_smiles)
    report['smiles_parsed'] = len(desc)
    report['smiles_rdkit_failed'] = len(failed)

    def desc_frame(smiles_series, prefix):
        rows = [desc.get(s, {}) for s in smiles_series]
        f = pd.DataFrame(rows, columns=list(DESCRIPTORS)).astype(float)
        f.columns = ['%s_%s' % (prefix, c) for c in f.columns]
        return f

    # ---- feature blocks ----
    comp = pd.DataFrame({
        **{'pct_%s' % s: pd.to_numeric(d[SLOT_PCT_COL[s]], errors='coerce') for s in SLOTS},
        'components_n': pd.to_numeric(d.components_n, errors='coerce'),
        'components_outside_slots': pd.to_numeric(d.components_outside_the_four_slots, errors='coerce'),
    })
    lipid_desc = pd.concat([desc_frame(slot_smiles[s], 'lipid_%s' % s) for s in SLOTS], axis=1)
    payload_desc = desc_frame(payload_smiles, 'payload')
    method = pd.get_dummies(d.method.map(merge_method).rename('method'), prefix='method').astype(float)
    process = pd.concat([
        pd.DataFrame({'tfr_ml_min': pd.to_numeric(d.tfr_ml_min, errors='coerce'),
                      'frr_aqueous_to_organic': pd.to_numeric(d.frr_aqueous_to_organic, errors='coerce'),
                      'process_temp_c': pd.to_numeric(d.process_temp_c, errors='coerce')}),
        method], axis=1)

    blocks = {'composition': list(comp.columns), 'lipid_structure': list(lipid_desc.columns),
              'payload_structure': list(payload_desc.columns), 'process': list(process.columns)}
    X = pd.concat([comp, lipid_desc, payload_desc, process], axis=1)
    report['n_features'] = int(X.shape[1])
    report['method_classes'] = sorted(set(d.method.map(merge_method)))
    report['method_raw_values'] = int(d.method.nunique())
    report['missing_share'] = {k: float(X[v].isna().mean().mean()) for k, v in blocks.items()}

    frame = pd.DataFrame({
        'record_key': d.record_key.values, 'source_dataset': d.source_dataset.values,
        'use_class': d.use_class.values, 'needs_review': d.needs_review.values,
        'group': group, 'y': y, 'target_raw': vals.astype(float),
    })
    for k, v in arm.items():
        frame['arm_' + k] = v
    frame['view_V1'] = frame.source_dataset.isin(ORIGINAL_SOURCES).values   # protocol 3.4
    frame['view_V2'] = ~frame.view_V1

    if verbose:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return frame, X, blocks, report, hashes


def grouped_folds(groups, n_splits=5, seed=0):
    """Grouped K-fold, folds balanced by row count, group order shuffled by the seed.

    sklearn 1.2's GroupKFold cannot shuffle, and the protocol asks for five seeds, so the
    splitter is written out here: shuffle the distinct groups with the seed, then put each
    group into whichever fold currently holds the fewest rows. Deterministic for a seed.
    """
    g = pd.Series(groups)
    counts = g.value_counts()
    names = list(counts.index)
    rng = np.random.default_rng(seed)
    rng.shuffle(names)
    load = np.zeros(n_splits, dtype=int)
    fold_of = {}
    for name in names:
        f = int(np.argmin(load))
        fold_of[name] = f
        load[f] += int(counts[name])
    assign = g.map(fold_of).values
    return [(np.where(assign != f)[0], np.where(assign == f)[0]) for f in range(n_splits)]


if __name__ == '__main__':
    build()
