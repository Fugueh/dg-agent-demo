"""由 HTTP 服务调用的编号、名称和 SMILES 匹配；不执行 tool call，RDKit 可选。"""
import re

try:                                          # 有 RDKit（如 chem_env）就做真正的规范化比较
    from rdkit import Chem, RDLogger
    RDLogger.DisableLog("rdApp.*")
except ImportError:
    Chem = None


def norm_text(s):
    return re.sub(r"[\s\-_,()（）]", "", s).lower()


def match_ligand(query, catalog):
    q = (query or "").strip()
    if not q:
        return dict(matched=False, reason="empty")
    m = re.fullmatch(r"[Ll]\s*0*(\d{1,2})", q)              # L19 / l 19 / L019
    if m:
        lid = f"L{int(m.group(1)):02d}"
        hit = next((l for l in catalog.ligands if l["id"] == lid), None)
        if hit:
            return dict(matched=True, ligand_id=lid, how="编号")
    hit = next((l for l in catalog.ligands if norm_text(l["name"]) == norm_text(q)), None)
    if hit:
        return dict(matched=True, ligand_id=hit["id"], how="名称")
    if Chem is not None:
        mol = Chem.MolFromSmiles(q)
        if mol is None:
            return dict(matched=False, reason="invalid_smiles")
        for a in mol.GetAtoms():
            a.SetAtomMapNum(0)
        key = Chem.MolToInchiKey(mol)
        hit = next((l for l in catalog.ligands if l["inchikey"] == key), None)
        if hit:
            return dict(matched=True, ligand_id=hit["id"], how="InChIKey（RDKit 规范化）")
        return dict(matched=False, reason="not_precomputed", canonical=Chem.MolToSmiles(mol), inchikey=key)
    plain = re.sub(r":\d+\]", "]", q)
    hit = next((l for l in catalog.ligands if plain in (l["smiles"], l["smiles_source"])), None)
    if hit:
        return dict(matched=True, ligand_id=hit["id"], how="规范 SMILES 字符串")
    return dict(matched=False, reason="not_precomputed")

