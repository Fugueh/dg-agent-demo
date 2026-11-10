"""由 CLI 的 build-data 子命令调用；把 rough_ligands 的预计算结果整理成 Demo 前端读的 JSON。

    python -X utf8 -m ligand_demo build-data [--src <rough_ligands 目录>] [--check]

输出 web/data/：ligands.json、metals.json、selectivity.json、systems/<M>_L<id>.json。
需要 RDKit（只用于 SMILES 规范化），在 chem_env 里跑。只读源目录。

取数口径（同 orca_agents/demo/Eu_L19/04_dG/demo_dG.py）：
  能量与热校正取 thermochem/thermo_sp_summary.csv；ΔG 取 reaction_dG.csv。
  CSV 里的水仍是替代值（water_ref = fallback）时，这里改用本级别 H2O_free 的 .out 重算：
  ΔX_new = ΔX_old + n × (X_w,new − X_w,old)。--check 先用替代水复算 CSV，逐位一致才继续。
"""

import argparse
import csv
import json
import logging
import math
import re
import sys
from pathlib import Path
from typing import Any

from ligand_demo.config import PROJECT_ROOT as HERE
from ligand_demo.config import Settings

logger = logging.getLogger(__name__)
DEFAULT_SRC = HERE.parent.parent / "ORCA_calculations" / "rough_ligands"
# 常数与 rough_ligands thermochem/reaction_dG.py 完全相同，否则末位会差 0.01
HARTREE = 627.509474  # kcal/mol per Eh
RT = 1.987204259e-3 * 298.15  # kcal/mol
RT_1M = RT * math.log(24.465)  # 每个物种 1 atm -> 1 M（≈ 1.894）
RT_WATER = RT * math.log(55.34)  # 放出的水 1 M -> 纯水 55.34 M（≈ 2.378）
WATER_FALLBACK = dict(E_sp=-76.447047158, H_corr=0.02500521, G_corr=0.00357634)

METALS = [
    dict(
        key="Eu",
        label="Eu³⁺",
        element="Eu",
        charge=3,
        mult=7,
        config="4f⁶",
        group="Eu_complex",
        hydrate="Eu_H2O_8",
        n_hydrate=8,
        s2=12.0,
        family="镧系",
    ),
    dict(
        key="Am",
        label="Am³⁺",
        element="Am",
        charge=3,
        mult=7,
        config="5f⁶",
        group="Am_complex",
        hydrate="Am_H2O_8",
        n_hydrate=8,
        s2=12.0,
        family="锕系",
    ),
    dict(
        key="UO2",
        label="UO₂²⁺",
        element="U",
        charge=2,
        mult=1,
        config="5f⁰",
        group="UO2_complex",
        hydrate="UO2_H2O_5",
        n_hydrate=5,
        s2=0.0,
        family="锕酰",
    ),
    dict(
        key="NpO2",
        label="NpO₂⁺",
        element="Np",
        charge=1,
        mult=3,
        config="5f²",
        group="NpO2_complex",
        hydrate="NpO2_H2O_5",
        n_hydrate=5,
        s2=2.0,
        family="锕酰",
    ),
    dict(
        key="Pu",
        label="Pu⁴⁺",
        element="Pu",
        charge=4,
        mult=5,
        config="5f⁴",
        group="Pu_complex",
        hydrate="Pu_H2O_8",
        n_hydrate=8,
        s2=6.0,
        family="锕系",
    ),
]


def read_csv(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def last_float(text, pattern):
    hits = re.findall(pattern, text)
    return float(hits[-1]) if hits else None


LOG_PATTERNS = [
    r"GEOMETRY OPTIMIZATION CYCLE",
    r"^\s+\d+\s+-\d+\.\d{6,}\s+[-0-9.e+]+",
    r"SCF CONVERGED AFTER",
    r"Energy change\s+-?\d",
    r"RMS gradient\s+\d",
    r"MAX gradient\s+\d",
    r"RMS step\s+\d",
    r"MAX step\s+\d",
    r"OPTIMIZATION HAS CONVERGED",
    r"Expectation value of <S\*\*2>",
    r"FINAL SINGLE POINT ENERGY",
    r"VIBRATIONAL FREQUENCIES",
    r"^\s+\d+:\s+-?\d+\.\d+ cm\*\*-1",
    r"Total enthalpy\s+\.\.\.",
    r"Final Gibbs free energy",
    r"G-E\(el\)",
    r"MP2 CORRELATION ENERGY",
    r"Dispersion correction",
    r"TERMINATED NORMALLY",
    r"TOTAL RUN TIME",
]
LOG_RE = re.compile("|".join(f"(?:{p})" for p in LOG_PATTERNS))


def extract_log(path, limit):
    """按固定模式挑出 .out 里的关键行，作为第 5 步的回放日志（真实片段，不改字）。"""
    if not path.exists():
        return []
    lines = [l.rstrip() for l in path.read_text(errors="replace").splitlines() if LOG_RE.search(l)]
    lines = [l for l in lines if not re.match(r"^\s+\d+:\s+0\.00 cm", l)]
    if len(lines) > limit:  # 保留开头和结尾，中间截断
        head, tail = lines[: limit // 2], lines[-limit // 2 :]
        lines = head + [f"   ... （省略 {len(lines) - limit} 行） ..."] + tail
    return lines


def run_time(path):
    if not path.exists():
        return None
    m = re.findall(
        r"TOTAL RUN TIME: (\d+) days (\d+) hours (\d+) minutes (\d+) seconds", path.read_text(errors="replace")
    )
    if not m:
        return None
    d, h, mi, s = map(int, m[-1])
    return ((d * 24 + h) * 60 + mi) * 60 + s


def read_water(src):
    """本级别 H2O_free：opt+freq 的热校正 + revDSD 单点能。"""
    opt = (src / "orca_calculation/ligands/opt_freq/H2O_free/H2O_free.out").read_text(errors="replace")
    sp = (src / "orca_calculation/ligands/sp/H2O_free/H2O_free.out").read_text(errors="replace")
    blk = opt.rsplit("THERMOCHEMISTRY AT", 1)[-1]
    e_el = last_float(blk, r"Electronic energy\s+\.\.\.\s+(-?\d+\.\d+)")
    return dict(
        E_sp=last_float(sp, r"FINAL SINGLE POINT ENERGY\s+(-?\d+\.\d+)"),
        H_corr=last_float(blk, r"Total enthalpy\s+\.\.\.\s+(-?\d+\.\d+)") - e_el,
        G_corr=last_float(blk, r"Final Gibbs free energy\s+\.\.\.\s+(-?\d+\.\d+)") - e_el,
    )


def reaction(cplx, hyd, lig, water, n):
    def d(key):
        x = lambda s: s["E_sp"] + (s[key] if key else 0.0)
        return (x(cplx) + n * x(water) - x(hyd) - x(lig)) * HARTREE

    g = d("G_corr")
    g1m = g + (n - 1) * RT_1M
    return dict(dE=d(None), dH=d("H_corr"), dG_1atm=g, dG_1M=g1m, dG_aq=g1m + n * RT_WATER)


def xyz_text(path):
    return path.read_text(encoding="utf-8", errors="replace").strip() + "\n" if path.exists() else None


def xyz_atoms(text):
    rows = text.splitlines()[2:]
    return [(r.split()[0], *map(float, r.split()[1:4])) for r in rows if len(r.split()) >= 4]


def canon(smiles):
    from rdkit import Chem
    from rdkit.Chem import rdMolDescriptors

    mol = Chem.MolFromSmiles(smiles)
    for a in mol.GetAtoms():
        a.SetAtomMapNum(0)
    return Chem.MolToSmiles(mol), Chem.MolToInchiKey(mol), rdMolDescriptors.CalcMolFormula(Chem.AddHs(mol))


def species(row, src, group, log_limit):
    """thermo_sp_summary 的一行 + .out 里的日志片段、耗时。"""
    job = row["job"]
    base = src / "orca_calculation" / group
    opt_out = base / "opt_freq" / job / (row["opt_result_file"] or f"{job}.out")
    sp_out = base / "sp" / job / f"{job}.out"
    f = lambda k: float(row[k]) if row[k] not in ("", None) else None
    return dict(
        job=job,
        natoms=int(row["natoms"]),
        charge=int(row["charge"]),
        mult=int(row["mult"]),
        E_sp=f("E_sp"),
        ZPE=f("ZPE"),
        H_corr=f("H_corr"),
        TS=f("TS"),
        G_corr=f("G_corr"),
        G=f("G"),
        E_opt=f("E_opt"),
        S2_opt=f("S2_opt"),
        S2_sp=f("S2_sp"),
        n_imag=int(row["n_imag"] or 0),
        min_freq=f("min_freq"),
        opt_functional=row["opt_functional"],
        opt_solvent=row["opt_solvent"],
        freq_type=row["freq_type"],
        PCD=row["aux_trimmed_PCD"] == "Y",
        MORead=row["MORead"] == "Y",
        usable=row["usable"],
        flags=row["flags"],
        log_opt=extract_log(opt_out, log_limit),
        log_sp=extract_log(sp_out, log_limit // 2),
        time_opt_s=run_time(opt_out),
        time_sp_s=run_time(sp_out),
        opt_file=str(opt_out.relative_to(src)).replace("\\", "/"),
        sp_file=str(sp_out.relative_to(src)).replace("\\", "/"),
    )


def coordination(xyz, metal_el, n_lig_heavy, cutoff=3.1):
    atoms = xyz_atoms(xyz)
    im = next(i for i, a in enumerate(atoms) if a[0] == metal_el)
    mx, my, mz = atoms[im][1:]
    shell = []
    for i, (el, x, y, z) in enumerate(atoms):
        if i == im or el == "H":
            continue
        r = ((x - mx) ** 2 + (y - my) ** 2 + (z - mz) ** 2) ** 0.5
        if r < cutoff:
            kind = "ligand" if i < n_lig_heavy else ("yl" if el == "O" and r < 2.0 else "water")
            shell.append(dict(index=i, element=el, r=round(r, 3), kind=kind))
    return dict(metal_index=im, shell=sorted(shell, key=lambda s: s["r"]), cn=sum(s["kind"] != "yl" for s in shell))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--check", action="store_true", help="先用替代水逐行复算 reaction_dG.csv")
    ap.add_argument("--log-lines", type=int, default=160)
    a = ap.parse_args(argv)
    try:
        from rdkit import RDLogger
    except ImportError:
        ap.error("构建数据需要 RDKit；请在开发环境安装 .[rdkit] 可选依赖")
    RDLogger.DisableLog("rdApp.*")
    out = Settings().data_dir
    src = a.src.resolve()
    th = src / "data_and_figures" / "thermochem"
    thermo = {r["job"]: r for r in read_csv(th / "thermo_sp_summary.csv")}
    rx_rows = read_csv(th / "reaction_dG.csv")
    lig_defs = json.load(open(src / "coord_builder/ligands/ligands43_methyl.json", encoding="utf-8"))
    water_new = read_water(src)
    metal_by_key = {m["key"]: m for m in METALS}

    ligands = {}
    for d in lig_defs:
        lid = "L" + d["id"]
        job = f"{lid}_free"
        if job not in thermo:
            continue
        can, ikey, formula = canon(d["smiles"])
        ligands[lid] = dict(
            id=lid,
            name=d["name"],
            series=d["series"],
            client=d["client"],
            smiles=can,
            smiles_source=d["smiles"],
            inchikey=ikey,
            formula=formula,
            donor_idx=d["donor_idx"],
            donor_elem=d["donor_elem"],
            kappa=d["kappa"],
            denticity=d["denticity"],
            heavy_atoms=d["heavy_atoms"],
            note=d["note"],
            xyz=xyz_text(src / "orca_calculation/ligands/geometries" / f"{job}.xyz"),
        )

    (out / "systems").mkdir(parents=True, exist_ok=True)
    index: dict[Any, dict[Any, dict]] = {}
    mismatches, n_written = [], 0
    for r in rx_rows:
        m, lid, cjob, n = metal_by_key[r["metal"]], r["ligand"], r["complex_job"], int(r["n_water"])
        cplx = species(thermo[cjob], src, m["group"], a.log_lines)
        hyd = species(thermo[m["hydrate"]], src, "8_5_water", a.log_lines)
        lig = species(thermo[f"{lid}_free"], src, "ligands", a.log_lines)
        if a.check:
            old = reaction(cplx, hyd, lig, WATER_FALLBACK, n)
            for k, v in old.items():
                if f"{v:.2f}" != r[k]:
                    mismatches.append(f"{cjob} {k}: 复算 {v:.2f} ≠ CSV {r[k]}")
        new = reaction(cplx, hyd, lig, water_new, n)
        xyz = xyz_text(src / "orca_calculation" / m["group"] / "geometries" / f"{cjob}.xyz")
        sysd = dict(
            metal=m["key"],
            ligand=lid,
            complex_job=cjob,
            n_water=n,
            n_hydrate=m["n_hydrate"],
            usable=r["usable"],
            flags=r["flags"],
            rank_in_metal=int(r["rank_in_metal"]),
            reaction={k: round(v, 2) for k, v in new.items()},
            reaction_fallback_water={k: float(r[k]) for k in new},
            water_ref="H2O_free",
            complex=cplx,
            hydrate=hyd,
            ligand_species=lig,
            xyz=xyz,
            coordination=coordination(xyz, m["element"], ligands[lid]["heavy_atoms"]) if xyz else None,
        )
        (out / "systems" / f"{m['key']}_{lid}.json").write_text(json.dumps(sysd, ensure_ascii=False), encoding="utf-8")
        index.setdefault(lid, {})[m["key"]] = dict(
            dG_aq=sysd["reaction"]["dG_aq"], usable=r["usable"], n_water=n, job=cjob
        )
        n_written += 1

    if mismatches:
        logger.error("复算与 reaction_dG.csv 不一致：\n  " + "\n  ".join(mismatches[:20]))
        sys.exit(1)

    # 换水后各配体平移 n × ΔG_w，n 不同则名次可能变：按新 ΔG_aq 在每种金属内重排（同 reaction_dG.py，Y 与 CHECK 都参加）
    changed = 0
    for m in METALS:
        rows = sorted(
            ((lid, per[m["key"]]) for lid, per in index.items() if m["key"] in per), key=lambda x: x[1]["dG_aq"]
        )
        for rank, (lid, row) in enumerate(rows, 1):
            path = out / "systems" / f"{m['key']}_{lid}.json"
            sysd = json.loads(path.read_text(encoding="utf-8"))
            changed += sysd["rank_in_metal"] != rank
            sysd["rank_in_metal_fallback_water"], sysd["rank_in_metal"] = sysd["rank_in_metal"], rank
            sysd["n_ranked"] = len(rows)
            row["rank"] = rank
            path.write_text(json.dumps(sysd, ensure_ascii=False), encoding="utf-8")
    logger.info(f"按本级别水重排名次：{changed} 个体系的名次与 CSV 不同")

    for lid, per in index.items():
        ligands[lid]["systems"] = per
    water_sp = species(thermo["H2O_free"], src, "ligands", a.log_lines) if thermo["H2O_free"]["usable"] == "Y" else None
    (out / "ligands.json").write_text(
        json.dumps(list(ligands.values()), ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (out / "metals.json").write_text(json.dumps(METALS, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "water.json").write_text(
        json.dumps(
            dict(
                level=water_new,
                csv_row=water_sp,
                xyz=xyz_text(src / "orca_calculation/ligands/opt_freq/H2O_free/H2O_free.xyz"),
            ),
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    logger.info(f"配体 {len(ligands)}，体系 {n_written}" + ("，复算与 CSV 全部一致" if a.check else ""))
    logger.info(
        f"水：本级别 G = {water_new['E_sp'] + water_new['G_corr']:.9f} Eh；替代值 "
        f"{WATER_FALLBACK['E_sp'] + WATER_FALLBACK['G_corr']:.9f} Eh"
    )


if __name__ == "__main__":
    main()
